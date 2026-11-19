"""Serialized file and socket dispatch with separate reset scopes."""
import base64
import secrets
import struct

from . import files
from .sockets import Backend
from .wire import Decoder, Frame, LIMIT, encode, write_all

OK, PENDING, EOF, BAD_REQUEST, IO_ERROR, QDOS_ERROR = range(6)


class Dispatcher:
    def __init__(self, drives):
        self.files = files.SessionPool(drives, statistics=False)
        self.sockets = Backend()
        self.epoch = secrets.token_bytes(8)

    def close(self):
        try:
            self.files.close_all()
        finally:
            self.sockets.close()

    def dispatch(self, request):
        if request.status or request.operation & 0x80:
            raise ValueError('expected request')
        service, op, data = request.service, request.operation, request.payload
        try:
            if len(data) > LIMIT:
                raise ValueError('oversized request')
            if service == 0:
                if data or op not in (0, 1):
                    raise ValueError('invalid link operation')
                if op == 1:
                    self.close()
                    self.epoch = secrets.token_bytes(8)
                status, body = OK, self.epoch + struct.pack('>H', LIMIT)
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
        return Frame(service, op | 0x80, request.sequence, status, body)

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
        expected = {2: 10, 4: 4, 5: 4, 6: 18, 7: 4}
        if op == 3:
            if not 8 <= len(data) <= 520:
                raise ValueError('invalid write size')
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
        return OK, b''

    def socket_request(self, op, data):
        if op == 0 and not data:
            self.sockets.close()
            return OK, b''
        if op == 1 and 3 <= len(data) <= 257:
            host = data[2:].decode('ascii')
            if '\x00' in host:
                raise ValueError('invalid hostname')
            result = self.sockets.handle(dict(op='open', host=host,
                                              port=int.from_bytes(data[:2], 'big')))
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


def serve(port, dispatcher):
    """Read blocking stream until EOF; caller owns the physical port."""
    decoder = Decoder()
    try:
        while chunk := port.read(1):
            for request in decoder.feed(chunk):
                if request.status or request.operation & 0x80:
                    continue
                write_all(port, encode(dispatcher.dispatch(request)))
    finally:
        dispatcher.close()
