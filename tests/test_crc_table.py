"""Validate the emitted assembly table against an independent CRC implementation."""
from binascii import crc_hqx
from pathlib import Path
import random
import re
import unittest


class TableTests(unittest.TestCase):
    def test_assembly_table_and_update(self):
        source = (Path(__file__).resolve().parents[1] / 'tools/crcbench_asm').read_text()
        table = [int(word, 16) for word in re.findall(r'\$([0-9A-F]{4})',
                                                     source.split('\ncrctab   dc.w')[1])]
        self.assertEqual(len(table), 256)
        self.assertEqual(table, [crc_hqx(bytes([i]), 0) for i in range(256)])

        def update(data, crc=65535):
            for byte in data:
                crc = ((crc << 8) & 65535) ^ table[((crc >> 8) ^ byte) & 255]
            return crc

        body = bytes.fromhex('0201820001000200') + bytes(range(256)) * 2
        self.assertEqual(update(body), 12442)
        rng = random.Random(341)
        for _ in range(1000):
            data = rng.randbytes(rng.randrange(521))
            initial = rng.randrange(65536)
            self.assertEqual(update(data, initial), crc_hqx(data, initial))
