"""Serialized file and socket dispatch with separate reset scopes."""
import base64
import secrets
import struct

from . import files
from .sockets import Backend, MAX_CHANNELS
from .wire import Decoder, Frame, LIMIT, encode, write_all

OK, PENDING, EOF, BAD_REQUEST, IO_ERROR, QDOS_ERROR, SESSION_REQUIRED = range(7)


class Dispatcher:
    def __init__(self, drives, channel_stats=None, *, require_reset=False):
        self.files = files.SessionPool(drives, statistics=False)
        self.sockets = Backend()
        self.epoch = secrets.token_bytes(8)
        self.session_ready = not require_reset
        self.channel_stats = channel_stats
        self.statistics = {name: dict(opens=0, closes=0, peak=0, rejected=0)
                           for name in ('files', 'sockets')}
        self.summary_reported = False

    def close(self):
        before = self.snapshot() if self.channel_stats else None
        try:
            self.close_backends()
        finally:
            self.report_channels(before, 'shutdown')
            if self.channel_stats and not self.summary_reported:
                self.summary_reported = True
                for name, stats in self.statistics.items():
                    self.channel_stats(f'CHANNEL {name} SUMMARY ' +
                                       ' '.join(f'{key}={value}' for key, value in stats.items()) +
                                       f' active={len(self.snapshot()[name])}')

    def close_backends(self):
        try:
            self.files.close_all()
        finally:
            self.sockets.close()

    def snapshot(self):
        return dict(files=set(self.files.sessions), sockets=set(self.sockets.channels))

    def report_channels(self, before, reason):
        if before is None:
            return
        after = self.snapshot()
        for name in before:
            stats = self.statistics[name]
            stats['peak'] = max(stats['peak'], len(after[name]))
            for action, handles in [('OPEN', after[name] - before[name]),
                                     ('CLOSE', before[name] - after[name])]:
                stats['opens' if action == 'OPEN' else 'closes'] += len(handles)
                for handle in sorted(handles):
                    self.channel_stats(f'CHANNEL {name} {action} handle={handle} '
                                       f'active={len(after[name])} peak={stats["peak"]} reason={reason}')

    def dispatch(self, request):
        if request.status or request.operation & 0x80:
            raise ValueError('expected request')
        service, op, data = request.service, request.operation, request.payload
        before = self.snapshot() if self.channel_stats else None
        try:
            if len(data) > LIMIT:
                raise ValueError('oversized request')
            if service == 0:
                if data or op not in (0, 1):
                    raise ValueError('invalid link operation')
                if op == 1:
                    self.close_backends()
                    self.epoch = secrets.token_bytes(8)
                    self.session_ready = True
                status, body = OK, self.epoch + struct.pack('>H', LIMIT)
            elif service in (1, 2) and not self.session_ready:
                status, body = SESSION_REQUIRED, b''
            elif service == 1:
                status, body = self.file_request(op, data)
            elif service == 2:
                status, body = self.socket_request(op, data)
            else:
                raise ValueError('unknown service')
        except files.QDOSError as error:
            status, body = QDOS_ERROR, files.status(error.code)
        except (ValueError, KeyError, UnicodeError, struct.error):
            status, body = BAD_REQUEST, b''
        except OSError as error:
            status, body = ((QDOS_ERROR, files.status(files.error_code(error)))
                            if service == 1 else (IO_ERROR, b''))
        self.report_channels(before, f'service={service} op={op:02X}')
        if self.channel_stats and op == 1 and service in (1, 2) and status != OK:
            name = 'files' if service == 1 else 'sockets'
            self.statistics[name]['rejected'] += 1
            self.channel_stats(f'CHANNEL {name} REJECTED status={status}')
        return Frame(service, op | 0x80, request.sequence, status, body,
                     crc=request.crc, raw=request.raw)

    def file_request(self, op, data):
        if op == 0 and not data:
            self.files.close_all('file reset')
            return OK, b''
        if op in (1, 8):
            # OPEN: drive, mode, name length, name. DELETE: drive, length, name.
            prefix = 3 if op == 1 else 2
            if len(data) < prefix or len(data) != prefix + data[prefix - 1]:
                raise ValueError('invalid name length')
            if op == 8:
                self.files.delete(data[0], data[2:])
                return OK, b''
            if len(self.files.sessions) >= 16:
                raise files.QDOSError(-3)
            handle, size = self.files.open(data[0], data[1], data[3:])
            return OK, struct.pack('>II', handle, size)
        if len(data) < 4:
            raise ValueError('missing file handle')
        handle = int.from_bytes(data[:4], 'big')
        expected = {2: 10, 4: 4, 5: 4, 6: 18, 7: 4, 9: 4, 11: 8, 12: 9, 13: 8, 14: 8, 15: 8}
        if op == 3:
            if not 8 <= len(data) <= 520:
                raise ValueError('invalid write size')
        elif op == 10:
            if not 10 <= len(data) <= 45:
                raise ValueError('invalid rename name length')
        elif op not in expected or len(data) != expected[op]:
            raise ValueError('invalid file operation or length')
        if handle not in self.files.sessions:
            raise files.QDOSError(-6)
        session = self.files.sessions[handle]
        if op == 2:
            offset, count = struct.unpack('>IH', data[4:])
            if not 1 <= count <= 512:
                raise ValueError('invalid read count')
            body = session.read(offset, count)
            return (EOF if len(body) < count else OK), body
        if op == 3:
            offset = int.from_bytes(data[4:8], 'big')
            return OK, struct.pack('>H', session.write(offset, data[8:]))
        if op == 4:
            self.files.close_handle(handle)
        elif op == 5:
            return OK, session.read_header()
        elif op == 6:
            session.set_header(data[4:])
        elif op == 7:
            session.flush()
        elif op == 9:
            return OK, session.medium_info()
        elif op == 10:
            session.rename(data[4:])
        elif op == 11:
            self.files.check_directory_conversion(session)
            size = session.make_directory(int.from_bytes(data[4:], 'big'))
            return OK, struct.pack('>I', size)
        elif op == 12:
            return OK, struct.pack('>I', session.file_date(int.from_bytes(data[4:8], 'big'), data[8]))
        elif op == 13:
            return OK, struct.pack('>I', session.file_version(int.from_bytes(data[4:], 'big')))
        elif op == 14:
            return OK, session.extended_info(int.from_bytes(data[4:], 'big'))
        elif op == 15:
            session.truncate(int.from_bytes(data[4:], 'big'))
        return OK, b''

    def socket_request(self, op, data):
        if op == 0 and not data:
            self.sockets.close()
            return OK, b''
        if op == 1 and 3 <= len(data) <= 257:
            host = data[2:].decode('ascii')
            if '\x00' in host:
                raise ValueError('invalid hostname')
            port = int.from_bytes(data[:2], 'big')
            if not port:
                raise ValueError('invalid port')
            if len(self.sockets.channels) >= MAX_CHANNELS:
                raise files.QDOSError(-3)
            result = self.sockets.handle(dict(op='open', host=host, port=port))
            return OK, struct.pack('>I', result['channel'])
        if len(data) < 4:
            raise ValueError('missing socket handle')
        channel = int.from_bytes(data[:4], 'big')
        if op == 2 and len(data) == 6:
            count = int.from_bytes(data[4:], 'big')
            result = self.sockets.handle(dict(op='read', channel=channel, count=count))
            return {'ok': OK, 'pending': PENDING, 'eof': EOF}[result['status']], base64.b64decode(result['data'])
        if op == 3 and 4 <= len(data) <= 516:
            result = self.sockets.handle(dict(op='write', channel=channel, timeout=0,
                                              data=base64.b64encode(data[4:])))
            return (PENDING if result['status'] == 'pending' else OK), struct.pack('>H', result['count'])
        if op == 4 and len(data) == 4:
            self.sockets.handle(dict(op='close', channel=channel))
            return OK, b''
        raise ValueError('invalid socket operation or length')


def serve(port, dispatcher, trace=None, *, read_chunk=None, serial_idle=False):
    """Serve a stream until EOF or serial disconnect; caller owns the port."""
    decoder = Decoder(on_error=trace)
    if read_chunk is None:
        read_chunk = lambda port: port.read(1)
    try:
        while True:
            chunk = read_chunk(port)
            if not chunk:
                if not serial_idle:
                    break
                decoder.expire_raw()
                continue
            for request in decoder.feed(chunk):
                if request.status or request.operation & 0x80:
                    if trace:
                        trace('DROP expected request with zero status')
                    continue
                if trace:
                    trace(f'RX service={request.service} op={request.operation:02X} '
                          f'seq={request.sequence:04X} bytes={len(request.payload)}')
                if trace and request.service == 1 and request.operation == 10:
                    trace(f'RENAME destination={request.payload[4:]!r}')
                reply = dispatcher.dispatch(request)
                write_all(port, encode(reply))
                if trace:
                    if reply.service == 1 and reply.operation == 0x8a and reply.status == QDOS_ERROR:
                        code = int.from_bytes(reply.payload, 'big', signed=True)
                        trace(f'RENAME QDOS error={code}')
                    trace(f'TX service={reply.service} op={reply.operation:02X} '
                          f'seq={reply.sequence:04X} status={reply.status} bytes={len(reply.payload)}')
    finally:
        dispatcher.close()
