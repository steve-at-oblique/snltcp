"""Execute a resident driver binary with simulated SMSQ/E traps and direct serial I/O.

Requires tools/requirements-audit.txt. This checks real 68000 instructions,
not real QIMSI interrupts or the actual SMSQ/E trap implementation.
"""
import argparse
import socket
from contextlib import ExitStack
from collections import deque
import hashlib
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from host.dispatcher import Dispatcher
from host.wire import Decoder, Frame, encode
from unicorn import Uc, UC_ARCH_M68K, UC_MODE_BIG_ENDIAN, UC_HOOK_CODE, UC_HOOK_INTR
from unicorn import m68k_const as reg


class Audit:
    def __init__(self, binary, directory, stock_qdos=False):
        self.raw_storage = b'SNLTCP Driver 1.1.5 ' in binary
        self.storage_without_crc = self.raw_storage or b'SNLTCP Driver 1.1.4 ' in binary
        self.short_headers_and_root_opens = self.storage_without_crc or b'SNLTCP Driver 1.1.3 ' in binary
        self.multi_socket = self.short_headers_and_root_opens or any(b'SNLTCP Driver ' + version + b' ' in binary
                                for version in (b'1.1.0', b'1.1.1', b'1.1.2'))
        self.stock_qdos = stock_qdos
        self.stock_fixed_header = stock_qdos and (
            self.short_headers_and_root_opens or b'SNLTCP Driver 1.1.2 ' in binary)
        self.rom_kicks = 0
        self.lazy_start = self.multi_socket or any(b'SNLTCP Driver ' + version + b' ' in binary
                              for version in (b'0.1.12', b'1.0.0', b'1.0.1'))
        self.bounded_wait = self.multi_socket or b'SNLTCP Driver 1.0.1 ' in binary
        self.metadata_supported = self.lazy_start or b'SNLTCP Driver 0.1.11 ' in binary
        self.block_supported = self.metadata_supported or b'SNLTCP Driver 0.1.10 ' in binary
        self.cache_supported = self.block_supported or b'SNLTCP Driver 0.1.9 ' in binary
        self.line_supported = self.cache_supported or b'SNLTCP Driver 0.1.8 ' in binary
        self.mutation_supported = self.line_supported or b'SNLTCP Driver 0.1.7 ' in binary
        self.overwrite_supported = self.mutation_supported or b'SNLTCP Driver 0.1.6 ' in binary
        self.write_supported = self.overwrite_supported or b'SNLTCP Driver 0.1.5 ' in binary
        self.directory_supported = self.write_supported or b'SNLTCP Driver 0.1.4 ' in binary
        self.files_supported = self.directory_supported or b'SNLTCP Driver 0.1.3 ' in binary
        assert self.files_supported or b'SNLTCP Driver 0.1.2 ' in binary
        self.base, self.stop = 0x100000, 0xa0000
        self.user_sp, self.super_sp = 0x90000, 0x70000
        self.sysvars, self.table, self.cdb, self.driver = 0x28000, 0x32000, 0x34000, 0x35000
        self.u = Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)
        self.u.ctl_set_cpu_model(reg.UC_CPU_M68K_M68000)
        self.u.mem_map(0, 0x400000)
        self.u.mem_write(self.base, binary)
        self.write('sr', 0)
        if stock_qdos:
            self.store(self.sysvars + 0x40, 0x37000)
            self.store(0x37004, 0x2d14)
            self.u.mem_write(0x2d14, bytes.fromhex('40e7007c070051c4'))
        else:
            self.store(self.sysvars, int.from_bytes(b'SMSQ', 'big'))
        self.u.mem_write(self.sysvars + 0xa7, b'\x15')
        self.store(self.sysvars + 0x78, self.table)
        self.store(self.table + 12, self.cdb)
        self.store(self.cdb + 4, self.driver)
        self.store(self.driver + 4, 0x36000)
        self.u.mem_write(0xd0, b'\x60\x00')
        self.directory = Path(directory)
        self.backend = Dispatcher({'1': directory}, require_reset=self.lazy_start)
        self.decoder, self.queue = Decoder(), deque()
        self.frames, self.direct_calls, self.trap3_calls = [], 0, 0
        self.clock, self.offline, self.super_return = 0, False, None
        self.clock_frozen = False
        self.serial_reads = 0
        self.receive_targets = []
        self.truncate_reply = None
        self.tcp_cdbs = set()
        self.u.hook_add(UC_HOOK_CODE, self.code)
        self.u.hook_add(UC_HOOK_INTR, self.trap)

    def read(self, name):
        return self.u.reg_read(getattr(reg, 'UC_M68K_REG_' + name.upper()))

    def write(self, name, value):
        self.u.reg_write(getattr(reg, 'UC_M68K_REG_' + name.upper()), value & 0xffffffff)

    def load(self, address):
        return int.from_bytes(self.u.mem_read(address, 4), 'big')

    def store(self, address, value):
        self.u.mem_write(address, value.to_bytes(4, 'big'))

    def rts(self):
        sp = self.read('a7')
        self.write('pc', self.load(sp))
        self.write('a7', sp + 4)

    def serial(self, direct):
        operation = self.read('d0')
        if direct:
            self.direct_calls += 1
            if self.stock_qdos:
                assert self.rom_kicks == self.direct_calls
            assert self.read('a0') == self.cdb
            assert self.read('a3') == self.driver - 24
            assert self.read('a6') == self.sysvars
            assert self.read('d1') == self.read('d3') == self.read('d7') == 0
        else:
            self.trap3_calls += 1
        if operation == 7:
            wanted = self.read('d2') & 65535
            count = min(3, wanted)
            chunk = bytes(self.u.mem_read(self.read('a1'), count))
            for frame in self.decoder.feed(chunk):
                assert frame.crc == (frame.service != 1 or not self.storage_without_crc), frame
                assert frame.raw == (frame.service == 1 and self.raw_storage), frame
                self.frames.append(frame)
                if not self.offline:
                    wire = encode(self.backend.dispatch(frame))
                    self.queue.extend(wire[:self.truncate_reply])
                    self.truncate_reply = None
            result, value = (0 if count == wanted else -1), count
        elif operation == 3:
            self.serial_reads += 1
            wanted = self.read('d2') & 65535
            assert 1 <= wanted <= 128 if self.raw_storage else wanted == 128
            count = min(wanted, len(self.queue), 37)
            if count:
                self.receive_targets.append(self.read('a1'))
                self.u.mem_write(self.read('a1'), bytes(self.queue.popleft() for _ in range(count)))
            result, value = (0 if count == wanted else -1), count
        elif operation == 1:
            result, value = (0, self.queue.popleft()) if self.queue else (-1, 0)
        else:
            raise AssertionError(('unexpected serial operation', operation))
        if direct:
            for name in [*(f'd{i}' for i in range(2, 8)), *(f'a{i}' for i in range(7))]:
                self.write(name, 0xdead00)
        self.write('d0', result)
        self.write('d1', value)

    def trap(self, cpu, number, data):
        pc, operation = self.read('pc'), self.read('d0')
        if number == 33:
            if operation == 0:
                self.write('a0', self.sysvars)
            elif operation == 19:
                self.write('d1', self.clock // 100)
                if not self.clock_frozen:
                    self.clock += 1
            elif operation == 0x25:
                # Model qd_xtop: consume the user BSR return, run continuation
                # on SSP, then RTS to sms_rte and back to the user continuation.
                assert self.read('sr') & 0x2000 == 0
                sp = self.read('a7')
                self.super_return = (self.load(sp), sp + 4, self.read('sr'))
                self.write('sr', 0x2000)
                self.write('a7', self.super_sp - 4)
                self.store(self.super_sp - 4, 0x61000)
                self.write('a6', self.sysvars)
                self.write('pc', pc + 2)
                return
            elif operation in (0x20, 0x22):
                slot = self.sysvars + (0x44 if operation == 0x20 else 0x48)
                self.store(self.read('a0'), self.load(slot))
                self.store(slot, self.read('a0'))
            elif operation in (0x21, 0x23):
                slot = self.sysvars + (0x44 if operation == 0x21 else 0x48)
                target = self.read('a0')
                while self.load(slot) != target:
                    slot = self.load(slot)
                    assert slot, 'unlinking unknown driver'
                self.store(slot, self.load(target))
            else:
                raise AssertionError(('unexpected trap 1', operation))
            self.write('d0', 0)
        elif number == 34:
            if operation == 1:
                assert self.read('d1') == 0
                address = self.read('a0')
                size = int.from_bytes(self.u.mem_read(address, 2), 'big')
                expected = b'SER2H' if self.stock_qdos else b'SER2IDR'
                assert bytes(self.u.mem_read(address + 2, size)) == expected
                self.write('a0', 655363)
            else:
                assert operation == 2
            self.write('d0', 0)
        elif number == 35:
            self.serial(direct=False)
        else:
            raise AssertionError(('CPU exception', number, hex(pc)))
        self.write('pc', pc + 2)

    def code(self, cpu, pc, size, data):
        if pc == 0x2d14 and self.stock_qdos:
            assert self.read('sr') & 0x2000
            assert self.read('a6') == self.sysvars
            assert self.read('d3') in (0, 1)
            self.rom_kicks += 1
            self.u.mem_write(self.sysvars + 0x30, (self.rom_kicks // 20).to_bytes(2, 'big'))
            self.write('d0', 0xdead00)
            self.write('d3', 0xdead00)
            self.write('a2', 0xdead00)
            self.rts()
        elif pc == 0x6000:
            self.write('d0', 0)
            self.rts()
        elif pc == 0x6400:
            size = 0x10c if self.multi_socket else 0x8c
            assert self.read('d1') == size
            cdb = next(address for address in range(0x39100, 0x39b00, 0x200)
                       if address not in self.tcp_cdbs)
            self.tcp_cdbs.add(cdb)
            self.u.mem_write(cdb, bytes(size))
            self.write('a0', cdb)
            self.write('d0', 0)
            self.rts()
        elif pc == 0x6300:
            self.tcp_cdbs.discard(self.read('a0'))  # SNL CDBs are supplied by the caller
            self.rts()
        elif pc == 0x6200:
            self.rts()  # simulated filesystem unlink
        elif pc == 0x36000:
            self.serial(direct=True)
            self.rts()
        elif pc == 0x61000:
            assert self.read('a7') == self.super_sp, 'supervisor SP not restored'
            destination, sp, sr = self.super_return
            self.write('sr', sr)
            self.write('a7', sp)
            self.write('pc', destination)
            self.super_return = None

    def run(self, offset, expected, outputs=(), supervisor=False):
        self.write('sr', 0x2000 if supervisor else 0)
        self.write('a7', self.user_sp)
        self.store(self.user_sp, self.stop)
        before = {name: self.read(name) for name in
                  [*(f'd{i}' for i in range(1, 8)), *(f'a{i}' for i in range(7))]}
        self.u.emu_start(self.base + offset, self.stop, count=15000000)
        assert self.read('pc') == self.stop, 'instruction budget exhausted'
        assert self.read('a7') == self.user_sp + 4
        assert bool(self.read('sr') & 0x2000) == supervisor
        assert self.read('d0') == expected & 0xffffffff
        assert all(self.read(name) == value for name, value in before.items() if name not in outputs), 'register corruption'
        assert bytes(self.u.mem_read(self.base + 21, 1)) == b'\x00'

    def check_file(self):
        frames_before = len(self.frames)
        payload = bytes(range(256)) * 2 + b'end'
        (self.directory / 'sample_bin').write_bytes(payload)
        # ROM vectors are signed words. Use an even address in low memory.
        self.u.mem_write(0xd4, bytes.fromhex('6200'))
        self.u.mem_write(0xc2, bytes.fromhex('6300'))
        link = self.load(self.sysvars + 0x48)
        io, op, close = (self.load(link + index) - self.base for index in (4, 8, 12))
        cdb, pdb = 0x38000, 0x39000
        self.write('a0', cdb)
        self.write('a1', pdb)
        self.write('a6', self.sysvars)
        self.u.mem_write(pdb + 0x14, b'\x01')
        self.u.mem_write(pdb + 0x22, b'\x01')
        self.u.mem_write(cdb + 0x1c, b'\x01')
        self.u.mem_write(cdb + 0x32, b'\x00\x07missing')
        self.run(op, -7, supervisor=True)
        self.u.mem_write(cdb + 0x32, b'\x00\x0asample_bin')
        self.run(op, 0, supervisor=True)
        self.run(40, -9)
        if self.storage_without_crc:
            sequence = (self.frames[-1].sequence + 1) & 0xffff
            legacy = encode(Frame(1, 0x82, sequence, 2, b'!'))
            storage = encode(Frame(1, 0x82, sequence, 2, b'!', crc=False))
            self.queue.extend(legacy + storage[:-1] + b'\0\0~')
            if self.raw_storage:
                self.queue.extend(encode(Frame(1, 0x82, sequence - 1, 2, b'~\x04\xa2}~',
                                               crc=False, raw=True)))
        self.write('a1', 0x3a000)
        self.write('d0', 3)
        self.write('d2', len(payload) + 1)
        self.run(io, -10, outputs=('a1', 'd1'), supervisor=True)
        assert self.read('d1') == len(payload)
        assert self.read('a1') == 0x3a000 + len(payload)
        assert bytes(self.u.mem_read(0x3a000, len(payload))) == payload
        if self.raw_storage:
            # A serial call lands in the published cache's payload area.
            assert any(bytes(self.u.mem_read(address - 8, 11)) ==
                       bytes.fromhex('00000200 0003 0200') + b'end'
                       for address in self.receive_targets)
        self.run(close, 0, supervisor=True)
        assert not self.backend.files.sessions
        assert [f.operation for f in self.frames[frames_before:] if f.service == 1] == [1, 1, 2, 2, 4]
        print('PASS: missing file, OPEN, multi-frame READ/EOF, removal guard, CLOSE')
        if self.raw_storage:
            self.write('a1', pdb)
            self.run(op, 0, supervisor=True)
            self.truncate_reply = 20
            destination = 0x3a001
            self.u.mem_write(destination - 1, b'Z' * 514)
            self.write('a1', destination)
            self.write('d0', 0x48)
            self.write('d2', 512)
            self.run(io, -13, outputs=('d1',), supervisor=True)
            assert self.read('d1') == 0
            assert bytes(self.u.mem_read(destination - 1, 514)) == b'Z' * 514
            self.run(close, -13, supervisor=True)
            self.write('a1', pdb)
            self.run(op, 0, supervisor=True)
            self.write('a1', destination)
            self.write('d0', 0x48)
            self.write('d2', 512)
            self.run(io, 0, outputs=('a1', 'd1'), supervisor=True)
            assert bytes(self.u.mem_read(destination - 1, 514)) == b'Z' + payload[:512] + b'Z'
            self.run(close, 0, supervisor=True)
            print('PASS: truncated raw READ leaves caller untouched; fresh OPEN and odd-address LOAD recover')

    def check_directory(self):
        link = self.load(self.sysvars + 0x48)
        io, op, close = (self.load(link + index) - self.base for index in (4, 8, 12))
        cdb, pdb, buffer = 0x38000, 0x39000, 0x3a000
        self.write('a0', cdb)
        self.write('a1', pdb)
        self.u.mem_write(cdb + 0x1c, b'\x04')
        self.u.mem_write(cdb + 0x32, b'\x00\x00')
        self.u.mem_write(pdb + 0x22, b'\x01')
        self.run(op, 0, supervisor=True)
        self.write('a1', buffer)
        self.write('d0', 0x45)
        self.run(io, 0, outputs=('a1', 'd1'), supervisor=True)
        assert bytes(self.u.mem_read(buffer, 10)) == b'SNL1      '
        self.write('a1', buffer)
        self.write('d0', 0x48)
        self.write('d2', 64)
        self.run(io, 0, outputs=('a1', 'd1'), supervisor=True)
        assert bytes(self.u.mem_read(buffer + 16, 10)) == b'sample_bin'
        self.run(close, 0, supervisor=True)

        if self.short_headers_and_root_opens:
            self.check_root_opens(io, op, close, cdb, pdb, buffer)

        payload = bytes(range(256)) * 257
        (self.directory / 'sample_bin').write_bytes(payload)
        self.write('a1', pdb)
        self.u.mem_write(cdb + 0x1c, b'\x01')
        self.u.mem_write(cdb + 0x32, b'\x00\x0asample_bin')
        self.u.mem_write(pdb + 0x22, b'\x01')
        self.run(op, 0, supervisor=True)
        counts = (0, 1, 4, 13, 14, 63, 64, 65, 65535) if self.short_headers_and_root_opens else (14,)
        for count in counts:
            self.u.mem_write(buffer, b'Z' * 65)
            self.write('a1', buffer)
            self.write('d0', 0x47)
            self.write('d2', count)
            self.run(io, 0, outputs=('a1', 'd1'), supervisor=True)
            copied = min(count, 64)
            assert self.read('d1') == copied
            assert self.read('a1') == buffer + copied
            assert self.frames[-1].operation == 5
            session = next(iter(self.backend.files.sessions.values()))
            assert bytes(self.u.mem_read(buffer, 65)) == session.read_header()[:copied] + b'Z' * (65 - copied)
        self.write('a1', buffer)
        self.write('d0', 0x48)
        self.write('d2', len(payload))
        self.run(io, 0, outputs=('a1', 'd1'), supervisor=True)
        assert self.read('d1') == len(payload)
        assert bytes(self.u.mem_read(buffer, len(payload))) == payload
        self.run(close, 0, supervisor=True)
        assert not self.backend.files.sessions
        print('PASS: directory listing, medium info, file header, and >64 KiB LOAD')

    def check_root_opens(self, io, op, close, cdb, pdb, buffer):
        def open_root(mode, expected):
            self.write('a1', pdb)
            self.u.mem_write(cdb + 0x1c, bytes([mode]))
            self.u.mem_write(cdb + 0x32, b'\x00\x00')
            self.run(op, expected, supervisor=True)

        names = set()
        for mode in (0, 1):
            open_root(mode, 0)
            frame = self.frames[-1]
            assert (frame.service, frame.operation, frame.payload) == (1, 1, b'\x01\x04\x00')
            assert bytes(self.u.mem_read(cdb + 0x1c, 1)) == b'\x04'
            assert bytes(self.u.mem_read(cdb + 0x78, 1)) == b'\x04'
            name = bytes(self.u.mem_read(cdb + 0x32, 14))
            assert name.startswith(b'\x00\x0c.SNL') and name not in names
            names.add(name)
            self.write('a1', buffer)
            self.write('d0', 0x48)
            self.write('d2', 64)
            self.run(io, 0, outputs=('a1', 'd1'), supervisor=True)
            assert bytes(self.u.mem_read(buffer + 16, 10)) == b'sample_bin'
            self.write('d0', 5)
            self.write('d1', ord('x'))
            self.run(io, -20, supervisor=True)
            self.run(close, 0, supervisor=True)

        before = len(self.frames)
        for mode, error in ((2, -19), (3, -19), (255, -12)):
            open_root(mode, error)
        assert len(self.frames) == before
        assert not self.backend.files.sessions
        print('PASS: ordinary/shared root directory opens and root mutation rejection')

    def check_copy_destination(self):
        link = self.load(self.sysvars + 0x48)
        io, op, close = (self.load(link + index) - self.base for index in (4, 8, 12))
        cdb, pdb, buffer = 0x38000, 0x39000, 0x3a000
        self.write('a0', cdb)
        self.write('a1', pdb)
        self.u.mem_write(pdb + 0x22, b'\x01')
        self.u.mem_write(cdb + 0x1c, b'\x02')
        self.u.mem_write(cdb + 0x32, b'\x00\x09error_txt')
        self.run(op, 0, supervisor=True)

        payload = bytes(range(256)) * 257 + b'end'
        header = len(payload).to_bytes(4, 'big') + b'\x00\x01' + (2048).to_bytes(4, 'big') + bytes(4)
        self.u.mem_write(buffer, header)
        self.write('a1', buffer)
        # Stock SBYTES passes a fixed header without setting D2.
        self.write('d2', 0 if self.stock_fixed_header else len(header))
        self.write('d0', 0x46)
        self.run(io, 0, outputs=('a1', 'd1'), supervisor=True)
        assert self.read('d1') == 14
        self.u.mem_write(buffer, payload)
        self.write('a1', buffer)
        self.write('d2', len(payload))
        self.write('d0', 0x49)
        self.run(io, 0, outputs=('a1', 'd1'), supervisor=True)
        assert self.read('d1') == len(payload)
        assert self.read('a1') == buffer + len(payload)
        self.write('d0', 0x41)
        self.run(io, 0, outputs=('d1',), supervisor=True)
        self.run(close, 0, supervisor=True)
        assert not self.backend.files.sessions
        assert (self.directory / 'error_txt').read_bytes() == payload

        self.write('a1', pdb)
        self.run(op, -8, supervisor=True)
        self.u.mem_write(cdb + 0x1c, b'\x01')
        self.run(op, 0, supervisor=True)
        self.write('d0', 7)
        self.run(io, -20, outputs=('d1',), supervisor=True)
        self.write('a1', buffer)
        self.write('d2', 14)
        self.write('d0', 0x47)
        self.run(io, 0, outputs=('a1', 'd1'), supervisor=True)
        assert bytes(self.u.mem_read(buffer, 14)) == header
        self.run(close, 0, supervisor=True)
        print('PASS: COPY destination creation, >64 KiB SAVE, header round trip, duplicate and read-only rejection')

    def check_overwrite(self):
        link = self.load(self.sysvars + 0x48)
        io, op, close = (self.load(link + index) - self.base for index in (4, 8, 12))
        cdb, pdb, buffer = 0x38000, 0x39000, 0x3a000
        path = self.directory / 'error_txt'
        assert path.stat().st_size > 512
        self.write('a0', cdb)
        self.write('a1', pdb)
        self.u.mem_write(pdb + 0x22, b'\x01')
        self.u.mem_write(cdb + 0x1c, b'\x03')
        self.u.mem_write(cdb + 0x32, b'\x00\x09ERROR_TXT')
        self.run(op, 0, supervisor=True)
        payload = b'new contents'
        self.u.mem_write(buffer, payload)
        self.write('a1', buffer)
        self.write('d2', len(payload))
        self.write('d0', 7)
        self.run(io, 0, outputs=('a1', 'd1'), supervisor=True)
        assert self.read('d1') == len(payload)
        self.run(close, 0, supervisor=True)
        assert path.read_bytes() == payload
        assert not self.backend.files.sessions

        self.write('a1', pdb)
        self.u.mem_write(pdb + 0x22, b'\x01')
        self.u.mem_write(cdb + 0x1c, b'\x01')
        self.run(op, 0, supervisor=True)
        self.write('a1', buffer)
        self.write('d2', 14)
        self.write('d0', 0x47)
        self.run(io, 0, outputs=('a1', 'd1'), supervisor=True)
        assert self.load(buffer) == len(payload)
        assert bytes(self.u.mem_read(buffer + 4, 10)) == bytes(10)
        self.run(close, 0, supervisor=True)
        print('PASS: overwrite truncates old contents, matches case-insensitively, and clears stale header attributes')

    def check_rename_delete(self):
        link = self.load(self.sysvars + 0x48)
        io, op, close = (self.load(link + index) - self.base for index in (4, 8, 12))
        cdb, pdb, buffer = 0x38000, 0x39000, 0x3a000
        old = self.directory / 'error_txt'
        new = self.directory / 'renamed_txt'
        self.write('a0', cdb)
        self.write('a1', pdb)
        self.u.mem_write(pdb + 0x22, b'\x01')
        self.u.mem_write(cdb + 0x1c, b'\x00')
        self.u.mem_write(cdb + 0x32, b'\x00\x09error_txt')
        self.run(op, 0, supervisor=True)
        for target, status in [(b'SNL2_renamed_txt', -12), (b'SNL1_sample_bin', -8),
                               (b'SNL1_renamed_txt', 0)]:
            self.u.mem_write(buffer, len(target).to_bytes(2, 'big') + target)
            self.write('a1', buffer)
            self.write('d0', 0x4a)
            self.run(io, status, outputs=('d1',), supervisor=True)
            assert old.exists() == bool(status)
        assert bytes(self.u.mem_read(cdb + 0x34, 11)) == b'renamed_txt'
        self.run(close, 0, supervisor=True)
        assert new.read_bytes() == b'new contents'

        self.write('a1', pdb)
        self.u.mem_write(cdb + 0x1c, b'\xff')
        self.run(op, 0, supervisor=True)
        assert not new.exists()
        assert not self.backend.files.sessions
        self.run(op, -7, supervisor=True)
        print('PASS: rename, cross-drive and collision rejection, delete, missing-file error')

    def check_lines(self):
        link = self.load(self.sysvars + 0x48)
        io, op, close = (self.load(link + index) - self.base for index in (4, 8, 12))
        cdb, pdb, buffer = 0x38000, 0x39000, 0x3a000
        long_line = b'x' * 130 + b'\n'
        (self.directory / 'boot').write_bytes(b'10 PRINT 1\n' + long_line + b'tail')
        self.write('a0', cdb)
        self.write('a1', pdb)
        self.u.mem_write(pdb + 0x22, b'\x01')
        self.u.mem_write(cdb + 0x1c, b'\x01')
        self.u.mem_write(cdb + 0x32, b'\x00\x04boot')
        self.run(op, 0, supervisor=True)
        reads_start = len(self.frames)
        for count, status, data in [(256, 0, b'10 PRINT 1\n'), (128, -5, b'x' * 128),
                                    (256, 0, b'xx\n')]:
            self.write('a1', buffer)
            self.write('d2', count)
            self.write('d0', 2)
            self.run(io, status, outputs=('a1', 'd1'), supervisor=True)
            assert self.read('d1') == len(data)
            assert bytes(self.u.mem_read(buffer, len(data))) == data
            assert self.read('a1') == buffer + len(data)
        self.write('d0', 1)
        self.run(io, 0, outputs=('d1',), supervisor=True)
        assert self.read('d1') == ord('t')
        self.write('a1', buffer)
        self.write('d2', 256)
        self.write('d0', 2)
        self.run(io, -10, outputs=('a1', 'd1'), supervisor=True)
        assert self.read('d1') == 3
        assert bytes(self.u.mem_read(buffer, 3)) == b'ail'
        if self.cache_supported:
            reads = [frame for frame in self.frames[reads_start:] if frame.service == 1 and frame.operation == 2]
            assert len(reads) == 1, reads
        self.run(close, 0, supervisor=True)
        print('PASS: BASIC line input, buffer full, subsequent byte input and partial EOF')

    def check_cache_slots(self):
        link = self.load(self.sysvars + 0x48)
        io, op, close = (self.load(link + offset) - self.base for offset in (4, 8, 12))
        pdb = 0x39000
        channels = [0x38000 + index * 0x100 for index in range(4)]

        def read_byte(channel, value):
            self.write('a0', channel)
            self.write('d0', 1)
            self.run(io, 0, outputs=('d1',), supervisor=True)
            assert self.read('d1') == value

        for index, channel in enumerate(channels[:3]):
            name = f'cache{index}'
            (self.directory / name).write_bytes(bytes([index]) * 4)
            self.write('a0', channel)
            self.write('a1', pdb)
            self.u.mem_write(channel + 0x1c, b'\x01')
            self.u.mem_write(channel + 0x32, b'\x00\x06' + name.encode())
            self.run(op, 0, supervisor=True)
            read_byte(channel, index)

        frames_before = len(self.frames)
        for index, channel in enumerate(channels[:3]):
            read_byte(channel, index)
        assert len(self.frames) == frames_before

        fourth = channels[3]
        (self.directory / 'cache3').write_bytes(b'data')
        self.write('a0', fourth)
        self.write('a1', pdb)
        self.u.mem_write(fourth + 0x1c, b'\x01')
        self.u.mem_write(fourth + 0x32, b'\x00\x06cache3')
        self.run(op, 0, supervisor=True)
        read_byte(fourth, ord('d'))
        read_byte(channels[2], 2)  # Fresh install fills the last free slot first.
        assert len(self.frames) == frames_before + 3
        self.u.mem_write(pdb + 0x22, b'\x04')
        for channel in channels:
            self.write('a0', channel)
            self.run(close, 0, supervisor=True)
        assert not self.backend.files.sessions
        print('PASS: three interleaved cache hits and transparent fourth-channel eviction')

    def check_directory_metadata(self):
        link = self.load(self.sysvars + 0x48)
        io, op, close = (self.load(link + offset) - self.base for offset in (4, 8, 12))
        cdb, pdb, buffer = 0x38000, 0x39000, 0x3a000

        def open_file(name, mode):
            self.write('a0', cdb)
            self.write('a1', pdb)
            self.u.mem_write(pdb + 0x22, b'\x01')
            self.u.mem_write(cdb + 0x1c, bytes([mode]))
            self.u.mem_write(cdb + 0x32, len(name).to_bytes(2, 'big') + name)
            self.run(op, 0, supervisor=True)

        open_file(b'folder_', 2)
        self.write('d0', 0x4d)
        self.run(io, 0, supervisor=True)
        assert (self.directory / 'folder').is_dir()
        assert bytes(self.u.mem_read(cdb + 0x1c, 1)) == b'\x04'
        self.write('a1', buffer)
        self.write('d0', 0x4f)
        self.write('d1', 0)
        self.run(io, 0, supervisor=True)
        assert bytes(self.u.mem_read(buffer, 6)) == b'\x00\x04SNL1'
        assert bytes(self.u.mem_read(buffer + 30, 2)) == b'\x02\x00'
        self.run(close, 0, supervisor=True)

        path = self.directory / 'folder' / 'sample'
        path.write_bytes(b'first\n')
        open_file(b'folder_sample', 0)
        self.write('a1', buffer)
        self.write('d2', 128)
        self.write('d0', 2)
        self.run(io, 0, outputs=('a1', 'd1'), supervisor=True)
        assert bytes(self.u.mem_read(buffer, 6)) == b'first\n'
        self.u.mem_write(buffer, b'second\n')
        self.write('a1', buffer)
        self.write('d2', 7)
        self.write('d0', 7)
        self.run(io, 0, outputs=('a1', 'd1'), supervisor=True)
        for operation, value in ((0x4e, 42), (0x4c, 1700000000)):
            self.write('d0', operation)
            self.write('d1', value)
            self.write('d2', 0)
            self.run(io, 0, outputs=('d1',), supervisor=True)
            assert self.read('d1') == value
        self.run(close, 0, supervisor=True)
        assert path.read_bytes() == b'first\nsecond\n'
        open_file(b'folder_sample', 1)
        for operation, value in ((0x4e, 42), (0x4c, 1700000000)):
            self.write('d0', operation)
            self.write('d1', -1)
            self.write('d2', 0)
            self.run(io, 0, outputs=('d1',), supervisor=True)
            assert self.read('d1') == value
        self.run(close, 0, supervisor=True)
        assert not self.backend.files.sessions
        print('PASS: MAKE_DIR, extended info, existing-file OPEN and line input, date and version persistence')

    def check_milestone(self):
        file_link = self.load(self.sysvars + 0x48)
        tcp_link = self.load(self.sysvars + 0x44)
        fio, fopen, fclose = (self.load(file_link + offset) - self.base for offset in (4, 8, 12))
        tio, topen, tclose = (self.load(tcp_link + offset) - self.base for offset in (4, 8, 12))
        self.u.mem_write(0xc0, bytes.fromhex('6400'))
        old, fresh, pdb, buffer = 0x38000, 0x38200, 0x39000, 0x3a000
        path = self.directory / 'seek'
        path.write_bytes(b'abcdef')

        def open_file(cdb):
            self.write('a0', cdb)
            self.write('a1', pdb)
            self.u.mem_write(pdb + 0x22, b'\x01')
            self.u.mem_write(cdb + 0x1c, b'\x00')
            self.u.mem_write(cdb + 0x32, b'\x00\x04seek')
            self.run(fopen, 0, supervisor=True)

        open_file(old)
        for op, offset, status, expected in [(0x42, 99, -10, 6), (0x43, -2, 0, 4),
                                             (0x43, -9, -10, 0), (0x42, 3, 0, 3)]:
            self.write('d0', op)
            self.write('d1', offset)
            self.run(fio, status, outputs=('d1',), supervisor=True)
            assert self.read('d1') == expected
        self.write('d0', 0x4b)
        self.run(fio, 0, outputs=('d1',), supervisor=True)
        assert path.read_bytes() == b'abc'
        self.run(fclose, 0, supervisor=True)

        open_file(old)
        self.backend.close()
        self.backend = Dispatcher({'1': str(self.directory)}, require_reset=True)
        before = len(self.frames)
        open_file(fresh)
        assert [(f.service, f.operation) for f in self.frames[before:]] == [
            (1, 1), (0, 1), (0, 0), (1, 1)]
        self.write('a0', old)
        self.write('d0', 1)
        before = len(self.frames)
        self.run(fio, -13, supervisor=True)
        assert len(self.frames) == before
        self.run(fclose, -13, supervisor=True)

        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            listener.settimeout(2)
            name = f'TCP_127.0.0.1:{listener.getsockname()[1]}'.encode()
            self.u.mem_write(buffer, len(name).to_bytes(2, 'big') + name)
            self.write('a0', buffer)
            self.write('d3', 0)
            before = len(self.frames)
            self.run(topen, 0, outputs=('a0',), supervisor=True)
            tcp = self.read('a0')
            assert tcp == 0x39100
            peer, _ = listener.accept()
            with peer:
                peer.settimeout(2)
                if not self.multi_socket:
                    self.write('a0', buffer)
                    self.run(topen, -9, supervisor=True)
                self.write('a0', tcp)
                self.run(40, -9)
                self.write('d0', 0)
                self.run(tio, -1, supervisor=True)
                self.write('d0', 7)
                self.write('d1', 0)
                self.write('d2', 3)
                self.write('a1', buffer)
                self.u.mem_write(buffer, b'hey')
                self.run(tio, 0, outputs=('a1', 'd1'), supervisor=True)
                assert peer.recv(3) == b'hey'
                peer.sendall(b'yes')
                self.write('d0', 3)
                self.write('d1', 0)
                self.write('d2', 3)
                self.write('a1', buffer)
                self.run(tio, 0, outputs=('a1', 'd1'), supervisor=True)
                assert self.read('d1') == 3
                assert bytes(self.u.mem_read(buffer, 3)) == b'yes'
            self.run(tclose, 0, supervisor=True)
            assert all(f.service == 2 for f in self.frames[before:])
        self.write('a0', fresh)
        self.write('d0', 1)
        self.run(fio, 0, outputs=('d1',), supervisor=True)
        assert self.read('d1') == ord('a')
        self.run(fclose, 0, supervisor=True)
        print('PASS: seek, truncate, daemon restart, stale epoch, TCP loopback, and SNL continuity')

    def check_multiplexing(self):
        file_link = self.load(self.sysvars + 0x48)
        tcp_link = self.load(self.sysvars + 0x44)
        fio, fopen, fclose = (self.load(file_link + n) - self.base for n in (4, 8, 12))
        tio, topen, tclose = (self.load(tcp_link + n) - self.base for n in (4, 8, 12))
        cdb, pdb, buffer = 0x38000, 0x39000, 0x3a000
        self.write('a0', cdb)
        self.write('a1', pdb)
        self.u.mem_write(pdb + 0x22, b'\x01')
        self.u.mem_write(cdb + 0x1c, b'\x03')
        self.u.mem_write(cdb + 0x32, b'\x00\x08download')
        self.run(fopen, 0, supervisor=True)

        def read_byte(channel, status=0):
            self.write('a0', channel)
            self.write('d0', 1)
            self.run(tio, status, outputs=('d1',), supervisor=True)
            return self.read('d1')

        with ExitStack() as stack:
            listener = stack.enter_context(socket.socket())
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            listener.settimeout(2)
            name = f'TCP_127.0.0.1:{listener.getsockname()[1]}'.encode()
            self.u.mem_write(buffer, len(name).to_bytes(2, 'big') + name)

            def open_socket(status=0):
                self.write('a0', buffer)
                self.write('d3', 0)
                self.run(topen, status, outputs=('a0',), supervisor=True)
                return self.read('a0')

            channels = []
            for data in (b'ab', b'XY', b'', b''):
                channels.append(open_socket())
                peer, _ = listener.accept()
                stack.enter_context(peer)
                peer.sendall(data)
            assert len(set(channels)) == len(self.tcp_cdbs) == 4
            open_socket(-3)
            assert len(self.tcp_cdbs) == len(self.backend.sockets.channels) == 4

            # A wrong-service reply with the right sequence and a TCP reply
            # with the wrong sequence precede the actual reply in the stream.
            seq = (self.frames[-1].sequence + 1) & 0xffff
            for service, sequence in ((1, seq), (2, (seq - 1) & 0xffff)):
                self.queue.extend(encode(Frame(service, 0x82, sequence, 0, b'!')))
            if self.storage_without_crc:
                self.queue.extend(encode(Frame(1, 0x82, seq, 0, b'!', crc=False)))
            if self.raw_storage:
                self.queue.extend(encode(Frame(1, 0x82, seq, 0, b'~\x7d~',
                                               crc=False, raw=True)))
            bad_crc = encode(Frame(2, 0x82, seq, 0, b'invalid')).replace(b'invalid', b'Invalid')
            self.queue.extend(bad_crc)
            assert read_byte(channels[0]) == ord('a')

            self.write('a0', cdb)
            self.write('d0', 5)  # IO.SBYTE, with the byte just read from TCP in D1
            self.run(fio, 0, outputs=('d1',), supervisor=True)

            # Simulate two replies arriving in one serial batch. The second
            # must stay available to the next receive, without another refill.
            seq = (self.frames[-1].sequence + 1) & 0xffff
            self.queue.extend(encode(Frame(2, 0x82, seq, 0, b'XY')))
            self.queue.extend(encode(Frame(2, 0x82, (seq + 1) & 0xffff, 0, b'z')))
            assert read_byte(channels[1]) == ord('X')
            reads = self.serial_reads
            assert read_byte(channels[2]) == ord('z')
            assert self.serial_reads == reads

            peer.shutdown(socket.SHUT_WR)
            read_byte(channels[3], -10)
            assert read_byte(channels[0]) == ord('b')
            assert read_byte(channels[1]) == ord('Y')
            self.write('a0', channels[0])
            self.run(tclose, 0, supervisor=True)
            channels[0] = open_socket()
            peer, _ = listener.accept()
            stack.enter_context(peer)
            self.write('a0', cdb)
            self.run(fclose, 0, supervisor=True)
            assert (self.directory / 'download').read_bytes() == b'a'
            self.run(40, -9)  # remaining TCP channels hold the driver installed
            for channel in channels[:3]:
                self.write('a0', channel)
                self.run(tclose, 0, supervisor=True)

            self.backend.close()
            self.backend = Dispatcher({'1': str(self.directory)}, require_reset=True)
            new = open_socket()
            peer, _ = listener.accept()
            stack.enter_context(peer)
            before = len(self.frames)
            read_byte(channels[3], -13)
            self.run(tclose, 0, supervisor=True)
            assert len(self.frames) == before
            peer.sendall(b'new')
            assert read_byte(new) == ord('n')
            self.run(tclose, 0, supervisor=True)
            assert not self.tcp_cdbs and not self.backend.sockets.channels
        self.run(40, 0)
        print('PASS: four TCP CDBs, private caches, interleaved SNL write, reply matching and retained serial bytes')

    def check_late_start(self):
        self.u.mem_write(0xd4, bytes.fromhex('6200'))
        self.u.mem_write(0xc2, bytes.fromhex('6300'))
        assert not self.frames and not self.trap3_calls
        link = self.load(self.sysvars + 0x48)
        op, close = (self.load(link + offset) - self.base for offset in (8, 12))
        cdb, pdb = 0x38000, 0x39000
        (self.directory / 'late').write_bytes(b'late start')
        self.write('a0', cdb)
        self.write('a1', pdb)
        self.write('a6', self.sysvars)
        self.u.mem_write(pdb + 0x14, b'\x01')
        self.u.mem_write(pdb + 0x22, b'\x01')
        self.u.mem_write(cdb + 0x1c, b'\x01')
        self.u.mem_write(cdb + 0x32, b'\x00\x04late')
        self.run(op, -13, supervisor=True)
        assert [(f.service, f.operation) for f in self.frames] == [(0, 1)]
        assert bytes(self.u.mem_read(self.base + 55, 1)) == b'\x00'
        # A delayed reply from the first RESET cannot satisfy the new request.
        self.queue.extend(encode(self.backend.dispatch(self.frames[0])))
        self.offline = False
        self.run(op, 0, supervisor=True)
        assert self.frames[0].sequence != self.frames[1].sequence
        assert [(f.service, f.operation) for f in self.frames[1:]] == [(0, 1), (0, 0), (1, 1)]
        self.run(close, 0, supervisor=True)
        (self.directory / 'late').unlink()
        print('PASS: offline install, failed OPEN, late daemon startup, retry and close')

    def check_offline_directory(self):
        link = self.load(self.sysvars + 0x48)
        op, close = (self.load(link + index) - self.base for index in (8, 12))
        cdb, pdb = 0x38000, 0x39000

        def open_directory(status):
            self.write('a0', cdb)
            self.write('a1', pdb)
            self.u.mem_write(pdb + 0x22, b'\x01')
            self.u.mem_write(cdb + 0x1c, b'\x04')
            self.u.mem_write(cdb + 0x32, b'\x00\x00')
            self.run(op, status, supervisor=True)

        for frozen in (False, True):
            open_directory(0)
            self.run(close, 0, supervisor=True)
            self.offline = True
            self.clock_frozen = frozen
            before, start, calls = len(self.frames), self.clock, self.direct_calls
            open_directory(-13)
            assert [(f.service, f.operation) for f in self.frames[before:]] == [(1, 1)]
            assert self.u.mem_read(self.base + 23, 1) == b'\x00'
            if frozen:
                assert self.direct_calls - calls < 33000
            else:
                assert self.clock - start <= 310

            self.backend.close()
            self.backend = Dispatcher({'1': str(self.directory)}, require_reset=True)
            self.offline = self.clock_frozen = False
            before = len(self.frames)
            open_directory(0)
            assert [(f.service, f.operation) for f in self.frames[before:]] == [
                (0, 1), (0, 0), (1, 1)]
            self.run(close, 0, supervisor=True)
        print('PASS: DIR returns transmit error with daemon stopped, even with frozen RTC, and recovers')

    def check(self):
        self.offline = self.lazy_start
        self.run(0, 0)
        assert bytes(self.u.mem_read(self.base + 20, 1)) == b'\x0f'
        if self.lazy_start:
            self.check_late_start()
        if self.stock_qdos:
            self.run(44, -19)
            self.run(40, 0)
            self.run(0, 0)
            print('PASS: stock SER2H install, remove and reinstall')
        else:
            self.check_hello()
        print(f'Direct serial calls: {self.direct_calls}; managed install serial calls: {self.trap3_calls}')
        if self.files_supported:
            self.check_file()
        if self.bounded_wait:
            self.check_offline_directory()
        if self.directory_supported:
            self.check_directory()
        if self.write_supported:
            self.check_copy_destination()
        if self.overwrite_supported:
            self.check_overwrite()
        if self.mutation_supported:
            self.check_rename_delete()
        if self.line_supported:
            self.check_lines()
        if self.block_supported:
            self.run(40, 0)
            self.run(0, 0)
            self.check_cache_slots()
        if self.metadata_supported:
            self.check_directory_metadata()
        if self.lazy_start:
            self.check_milestone()
        if self.multi_socket:
            self.check_multiplexing()
        self.backend.close()

    def check_hello(self):
        frames_before = len(self.frames)
        traps_before = self.trap3_calls
        for count in (1, 2):
            self.run(44, 0)
            assert self.load(self.base + 56) == count
        assert self.trap3_calls == traps_before, 'resident HELLO used TRAP #3'
        assert [(f.service, f.operation) for f in self.frames[frames_before:]] == [(0, 0), (0, 0)]
        self.offline = True
        self.run(44, -13)
        if self.lazy_start:
            assert bytes(self.u.mem_read(self.base + 23, 1)) == b'\x00'
            self.offline = False
            self.run(44, 0)
            assert self.load(self.base + 56) == 3
        else:
            assert bytes(self.u.mem_read(self.base + 55, 1)) == b'\x01'
            calls = self.direct_calls
            self.run(44, -13)
            assert self.direct_calls == calls, 'poisoned link replayed a request'
        self.run(40, 0)
        assert self.load(self.base + 12) == self.load(self.base + 16) == 0
        self.offline = False
        self.run(0, 0)
        self.run(44, 0)
        assert self.load(self.base + 56) == (4 if self.lazy_start else 3)
        print('PASS: install, resident HELLO twice, timeout, recovery policy, remove, reinstall, HELLO')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary')
    parser.add_argument('--stock-qdos', action='store_true',
                        help='model the stock SER2H port and ROM serial scheduler task')
    args = parser.parse_args()
    binary = Path(args.binary).read_bytes()
    print('SHA-256:', hashlib.sha256(binary).hexdigest())
    with tempfile.TemporaryDirectory() as directory:
        Audit(binary, directory, stock_qdos=args.stock_qdos).check()


if __name__ == '__main__':
    main()
