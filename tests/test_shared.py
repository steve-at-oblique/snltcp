import io
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, call

from host.dispatcher import Dispatcher, OK, PENDING, EOF, BAD_REQUEST, QDOS_ERROR, serve
from host.wire import Decoder, Frame, encode, read_serial_chunk


class FragmentedPort:
    def __init__(self, data):
        self.input = io.BytesIO(data)
        self.output = bytearray()

    def read(self, count):
        return self.input.read(min(count, 3))

    def write(self, data):
        count = min(3, len(data))
        self.output.extend(data[:count])
        return count


class SharedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.backend = Dispatcher({'1': self.tmp.name})
        self.addCleanup(self.backend.close)
        self.sequence = 0

    def call(self, service, op, data=b'', expected=OK):
        self.sequence = (self.sequence + 1) & 65535
        request = Frame(service, op, self.sequence, payload=data)
        # Both directions pass through framing, including escaped file/socket bytes.
        decoded = Decoder().feed(encode(request))[0]
        reply = Decoder().feed(encode(self.backend.dispatch(decoded)))[0]
        self.assertEqual((reply.service, reply.operation, reply.sequence),
                         (service, op | 128, self.sequence))
        self.assertEqual(reply.status, expected)
        return reply.payload

    def open_file(self, name=b'first_bin', mode=2):
        result = self.call(1, 1, bytes((1, mode, len(name))) + name)
        return result[:4]

    def test_file_socket_file_and_reset_isolation(self):
        payload = bytes(range(256)) * 2
        handle = self.open_file()
        self.assertEqual(self.call(1, 3, handle + bytes(4) + payload), b'\x02\x00')
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        listener.settimeout(2)
        channel = self.call(2, 1, struct.pack('>H', listener.getsockname()[1]) + b'127.0.0.1')
        peer, _ = listener.accept()
        self.addCleanup(peer.close)
        peer.settimeout(2)
        self.call(2, 2, channel + b'\x02\x00', expected=PENDING)
        count = self.call(2, 3, channel + payload)
        sent = int.from_bytes(count, 'big')
        self.assertGreater(sent, 0)
        received = bytearray()
        while len(received) < sent:
            received.extend(peer.recv(sent - len(received)))
        self.assertEqual(received, payload[:sent])
        peer.sendall(payload)
        result = bytearray()
        deadline = time.monotonic() + 2
        while len(result) < len(payload) and time.monotonic() < deadline:
            reply = self.backend.dispatch(Frame(2, 2, 999, payload=channel + b'\x02\x00'))
            self.assertIn(reply.status, (OK, PENDING))
            result.extend(reply.payload)
        self.assertEqual(result, payload)
        peer.shutdown(socket.SHUT_WR)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            reply = self.backend.dispatch(Frame(2, 2, 1000, payload=channel + b'\x00\x01'))
            if reply.status != PENDING:
                break
        self.assertEqual((reply.status, reply.payload), (EOF, b''))
        self.call(2, 0)  # TCP reset leaves the file open and usable.
        self.assertEqual(self.call(1, 2, handle + struct.pack('>IH', 0, 512)), payload)
        self.call(1, 4, handle)
        second = self.open_file(b'second_bin')
        self.call(1, 3, second + bytes(4) + payload)
        self.call(1, 4, second)
        for name in ('first_bin', 'second_bin'):
            self.assertEqual((Path(self.tmp.name) / name).read_bytes(), payload)

    def test_metadata_eof_and_file_reset(self):
        handle = self.open_file()
        header = struct.pack('>I', 0) + b'\x00\x01' + struct.pack('>II', 4096, 0)
        self.call(1, 6, handle + header)
        self.call(1, 3, handle + bytes(4) + b'abc')
        self.call(1, 7, handle)
        result = self.call(1, 5, handle)
        self.assertEqual(len(result), 64)
        self.assertEqual(result[:14], struct.pack('>I', 3) + header[4:])
        self.assertEqual(self.call(1, 2, handle + struct.pack('>IH', 0, 8), EOF), b'abc')
        # Socket backend state is preserved by a file-only reset.
        left, right = socket.socketpair()
        self.addCleanup(right.close)
        self.backend.sockets.channels[99] = left
        self.call(1, 0)
        self.assertIn(99, self.backend.sockets.channels)
        self.call(1, 5, handle, QDOS_ERROR)
        before = self.call(0, 0)
        after = self.call(0, 1)
        self.assertNotEqual(before[:8], after[:8])
        self.assertEqual(self.backend.sockets.channels, {})

    def test_bad_requests_do_not_change_file(self):
        handle = self.open_file()
        for service, op, data in [(9, 0, b''), (1, 3, handle + b'\0'),
                                  (1, 2, handle + bytes(6)), (2, 4, bytes(5)),
                                  (1, 1, b'\x01\x03\x08x')]:
            self.call(service, op, data, BAD_REQUEST)
        self.assertEqual(self.call(1, 2, handle + struct.pack('>IH', 0, 1), EOF), b'')
        self.assertEqual(self.call(1, 1, b'\x01\x02\x04../x', QDOS_ERROR), b'\xf4')

    def test_stream_short_writes_cleanup_and_corruption(self):
        valid = encode(Frame(0, 0, 7))
        corrupted = bytearray(valid)
        corrupted[2] ^= 1
        port = FragmentedPort(b'noise' + bytes(corrupted) + b'~\x02\x7d\x00~' + valid)
        handle = self.open_file()
        serve(port, self.backend)
        replies = Decoder().feed(port.output)
        self.assertEqual(len(replies), 1)
        self.assertEqual((replies[0].sequence, replies[0].status), (7, OK))
        self.assertEqual(self.backend.files.sessions, {})

    def test_stdio_entry_point(self):
        result = subprocess.run([sys.executable, '-m', 'host', '--stdio',
                                 '--drive', '1=' + self.tmp.name],
                                input=encode(Frame(0, 0, 42)), capture_output=True,
                                timeout=5, check=True)
        replies = Decoder().feed(result.stdout)
        self.assertEqual(len(replies), 1)
        self.assertEqual((replies[0].sequence, replies[0].status), (42, OK))
        self.assertEqual(result.stderr,
                         b'SNLTCP daemon 1.0.0  BSD 2-clause\nCopyright 2026 Steve Jennen\n')

    def test_failed_output_closes_sessions(self):
        self.open_file()
        port = FragmentedPort(encode(Frame(0, 0, 1)))
        port.write = lambda data: 0
        with self.assertRaises(OSError):
            serve(port, self.backend)
        self.assertEqual(self.backend.files.sessions, {})

    def test_serial_reads_batch_queued_bytes_without_waiting_for_a_full_batch(self):
        request = encode(Frame(0, 0, 7))
        # The first byte wakes an idle read. A later read contains both the
        # rest of that frame and the whole next frame.
        queued = request[1:] + encode(Frame(0, 0, 8))
        port = Mock()
        port.read.side_effect = [request[:1], queued, b'']
        with unittest.mock.patch.object(type(port), 'in_waiting',
                                        new_callable=unittest.mock.PropertyMock, create=True) as waiting:
            waiting.side_effect = [0, len(queued), 0]
            port.write.side_effect = len
            serve(port, self.backend, read_chunk=read_serial_chunk)
        self.assertEqual(port.read.call_args_list, [call(1), call(len(queued)), call(1)])
        decoder = Decoder()
        replies = [frame for write in port.write.call_args_list
                   for frame in decoder.feed(write.args[0])]
        self.assertEqual([(reply.sequence, reply.status) for reply in replies],
                         [(7, OK), (8, OK)])


class FramingTests(unittest.TestCase):
    def test_raw_storage_uses_counted_bytes_across_chunks_and_services(self):
        hello = Frame(0, 0, 1)
        close = Frame(1, 0x84, 0x7e7d, crc=False, raw=True)
        raw_payload = encode(hello) + bytes(range(256)) + b'~}'
        read = Frame(1, 0x82, 0x7d7e, payload=raw_payload, crc=False, raw=True)
        packet = encode(read)
        self.assertEqual(packet[:packet.index(b'~', 1) + 1],
                         b'~\x04\xa2\x82}]}^\0' + len(raw_payload).to_bytes(2, 'big') + b'~')
        self.assertTrue(packet.endswith(raw_payload))
        wire = encode(hello) + packet + encode(close) + encode(hello)
        for chunk_size in (1, 3, 128, len(wire)):
            decoder = Decoder()
            frames = [frame for offset in range(0, len(wire), chunk_size)
                      for frame in decoder.feed(wire[offset:offset + chunk_size])]
            self.assertEqual(frames, [hello, read, close, hello])

    def test_raw_idle_discards_incomplete_payload_and_leaves_framed_traffic(self):
        raw = Frame(1, 3, 7, payload=b'~}XYZ', crc=False, raw=True)
        reset = Frame(0, 1, 8)
        decoder = Decoder()
        self.assertEqual(decoder.feed(encode(raw)[:-1]), [])
        decoder.expire_raw()
        packet = encode(reset)
        self.assertEqual(decoder.feed(packet[:4]), [])
        decoder.expire_raw()
        self.assertEqual(decoder.feed(packet[4:]), [reset])

    def test_storage_has_no_crc_and_legacy_frames_still_require_it(self):
        storage = Frame(1, 3, 1, payload=b'\x7d\x7e', crc=False)
        packet = bytes.fromhex('7e 03 a1 03 0001 00 0002 7d5d 7d5e 7e')
        self.assertEqual(encode(storage), packet)
        decoder = Decoder()
        self.assertEqual(decoder.feed(packet[:10]), [])
        self.assertEqual(decoder.feed(packet[10:]), [storage])
        self.assertEqual(decoder.feed(packet[:-1] + b'\0\0~'), [])

        for service in (0, 1, 2):
            with self.subTest(service=service):
                protected = Frame(service, 3, 1, payload=b'data')
                wire = encode(protected)
                self.assertEqual(decoder.feed(wire), [protected])
                self.assertEqual(decoder.feed(wire.replace(b'data', b'Data')), [])
                self.assertEqual(decoder.feed(wire.replace(b'\x02' + bytes([service]),
                                                          b'\x03' + bytes([service]), 1)), [])
        for service in (0, 2):
            with self.assertRaises(ValueError):
                encode(Frame(service, 0, 1, crc=False))

    def test_bytewise_maximum_frame_and_recovery(self):
        frame = Frame(1, 3, 65535, payload=(bytes(range(256)) * 3)[:520])
        decoder = Decoder()
        output = []
        for byte in encode(frame):
            output.extend(decoder.feed(bytes((byte,))))
        self.assertEqual(output, [frame])
        self.assertEqual(decoder.feed(b'~' + b'x' * 2000 + encode(frame)), [frame])
        self.assertLessEqual(len(decoder.data), 530)
        with self.assertRaises(ValueError):
            encode(Frame(1, 3, 0, payload=b'x' * 521))

    def test_truncation_and_escape_do_not_dispatch(self):
        decoder = Decoder()
        frame = Frame(0, 0, 1)
        self.assertEqual(decoder.feed(encode(frame)[:-3]), [])
        self.assertEqual(decoder.feed(b'~\x7d~'), [])
        self.assertEqual(decoder.feed(encode(frame)), [frame])


if __name__ == '__main__':
    unittest.main()
