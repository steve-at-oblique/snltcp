"""Host-side contract for the assembly probe's RESET/HELLO exchange."""
from binascii import crc_hqx
from pathlib import Path
import re
import tempfile
import unittest

from host.dispatcher import Dispatcher, serve
from host.wire import Decoder, Frame, encode
from test_shared import FragmentedPort


class LinkProbeTests(unittest.TestCase):
    def test_probe_request_and_reply_contract(self):
        # Exact eight-byte body in driver/linkprobe_asm, followed by HELLO.
        root = Path(__file__).resolve().parents[1]
        source = (root / 'driver/linkprobe_asm').read_text()
        line = source.split('request  dc.b')[1].splitlines()[0]
        body = bytes(int(n, 16) for n in re.findall(r'\$([0-9A-F]{2})', line))
        self.assertEqual(body, bytes.fromhex('0200015301000000'))
        reset = Decoder().feed(b'~' + body + crc_hqx(body, 65535).to_bytes(2, 'big') + b'~')
        self.assertEqual(reset, [Frame(0, 1, 0x5301)])
        with tempfile.TemporaryDirectory() as directory:
            backend = Dispatcher({'1': directory})
            # Use a deterministic epoch containing escaped bytes in both replies.
            from unittest.mock import patch
            with patch('host.dispatcher.secrets.token_bytes', return_value=b'~}ABCDEF'):
                port = FragmentedPort(encode(reset[0]) + encode(Frame(0, 0, 0x5302)))
                serve(port, backend)
            replies = Decoder().feed(port.output)
        self.assertEqual(replies, [Frame(0, 0x81, 0x5301, payload=b'~}ABCDEF\x02\x08'),
                                   Frame(0, 0x80, 0x5302, payload=b'~}ABCDEF\x02\x08')])
        self.assertIn(b'}^}]', port.output)

    def test_probe_uses_benchmark_crc_table(self):
        root = Path(__file__).resolve().parents[1]
        def table(path):
            data = path.read_text().split('\ncrctab   dc.w')[1]
            return re.findall(r'\$([0-9A-F]{4})', data)
        self.assertEqual(table(root / 'driver/linkprobe_asm'),
                         table(root / 'tools/crcbench_asm'))
