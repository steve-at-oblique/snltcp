from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from host.dispatcher import Dispatcher, serve
from host.wire import Decoder, Frame, encode
from test_shared import FragmentedPort


class DiagnosticsTests(unittest.TestCase):
    def test_trace_reports_crc_drops_and_keeps_wire_output_binary(self):
        with tempfile.TemporaryDirectory() as directory:
            log = []
            bad = bytearray(encode(Frame(0, 0, 41)))
            bad[2] ^= 1
            port = FragmentedPort(bytes(bad) + encode(Frame(0, 0, 42)))
            serve(port, Dispatcher({'1': directory}), trace=log.append)
        self.assertTrue(any('DROP' in line and 'CRC' in line for line in log))
        self.assertIn('RX service=0 op=00 seq=002A bytes=0', log)
        self.assertIn('TX service=0 op=80 seq=002A status=0 bytes=10', log)
        replies = Decoder().feed(port.output)
        self.assertEqual([reply.sequence for reply in replies], [42])

    def test_channel_stats_cover_both_services_resets_and_shutdown(self):
        with tempfile.TemporaryDirectory() as directory:
            log = []
            backend = Dispatcher({'1': directory}, channel_stats=log.append)
            self.addCleanup(backend.close)
            reply = backend.dispatch(Frame(1, 1, 1, payload=b'\x01\x02\x04test'))
            self.assertEqual(reply.status, 0)
            rejected = backend.dispatch(Frame(1, 1, 2, payload=b'\x01\x00\x04test'))
            self.assertNotEqual(rejected.status, 0)
            closed = []
            def socket_open(request):
                backend.sockets.channels[5] = SimpleNamespace(close=lambda: closed.append(5))
                return {'status': 'ok', 'channel': 5}
            with patch.object(backend.sockets, 'handle', side_effect=socket_open):
                self.assertEqual(backend.dispatch(Frame(2, 1, 2, payload=b'\x00\x50localhost')).status, 0)
            backend.dispatch(Frame(2, 0, 3))
            self.assertEqual(len(backend.files.sessions), 1)
            backend.dispatch(Frame(0, 1, 4))
            self.assertEqual(closed, [5])
            self.assertEqual(backend.files.sessions, {})
            self.assertEqual(backend.statistics['files'], dict(opens=1, closes=1, peak=1, rejected=1))
            self.assertEqual(backend.statistics['sockets'], dict(opens=1, closes=1, peak=1, rejected=0))
            backend.close()
            length = len(log)
            backend.close()
            self.assertEqual(len(log), length, 'no duplicate shutdown summary')
            self.assertTrue(any('CHANNEL files OPEN' in line for line in log))
            self.assertTrue(any('CHANNEL sockets CLOSE' in line for line in log))
            self.assertEqual(sum('SUMMARY' in line for line in log), 2)

    def test_disabled_statistics_do_not_snapshot_channels(self):
        with tempfile.TemporaryDirectory() as directory:
            backend = Dispatcher({'1': directory})
            with patch.object(backend, 'snapshot', side_effect=AssertionError('unnecessary snapshot')):
                self.assertEqual(backend.dispatch(Frame(0, 0, 0)).status, 0)
                backend.close()
