"""Execute installer source with injected OS/handshake failures.

This checks control flow, resident data, guard and stack behavior. It does not
assemble opcodes or replace Talent/Quanta and QIMSI hardware checks.
"""
import unittest

from asm_cpu import InstallerCPU


class InstallerTests(unittest.TestCase):
    def state(self, cpu, offset, width=4):
        return cpu.load(cpu.symbols['state'] + offset, width)

    def assert_clean(self, cpu):
        self.assertEqual(self.state(cpu, 16, 1), 0)
        self.assertEqual(self.state(cpu, 17, 1), 0)
        self.assertEqual(self.state(cpu, 8), 0)
        self.assertEqual(self.state(cpu, 12), 0)
        self.assertEqual(cpu.load(cpu.sysvars + 0x44, 4), 0)
        self.assertEqual(cpu.load(cpu.sysvars + 0x48, 4), 0)
        self.assertFalse(cpu.serial)
        self.assertEqual(cpu.reg['a7'], 0xf0000)

    def test_install_two_registrations_with_one_job_zero_port(self):
        cpu = InstallerCPU()
        self.assertEqual(cpu.run('init'), 0)
        self.assertEqual(cpu.calls, [(1, 0), (2, 1), (1, 0),
                                    ('handshake',), (1, 0x22), (1, 0x20)])
        self.assertEqual(self.state(cpu, 16, 1), 15)
        self.assertEqual(self.state(cpu, 17, 1), 0)
        self.assertEqual(self.state(cpu, 18, 1), 8)
        self.assertEqual(self.state(cpu, 8), 0x12340001)
        self.assertEqual(self.state(cpu, 12), 0x3000)
        for base, slot, open_name, pointer in [('snlbase', 0x48, 'snlopen', 0x48),
                                               ('tcpbase', 0x44, 'tcpopen', 0x28)]:
            address = cpu.symbols[base]
            self.assertEqual(cpu.load(cpu.sysvars + slot, 4), address + 24)
            self.assertEqual(cpu.load(address + 0x20, 4), cpu.symbols[open_name])
            self.assertEqual(cpu.load(address + pointer, 4), cpu.symbols['state'])
        self.assertEqual(cpu.load(cpu.symbols['snlbase'] + 0x38, 4), 0x28)
        self.assertEqual(cpu.reg['a7'], 0xf0000)
        prior = list(cpu.calls)
        self.assertEqual(cpu.run('init'), 0)
        self.assertEqual(cpu.calls, prior, 'repeated CALL must neither reopen nor RESET')

    def test_failure_unwinds_only_completed_steps(self):
        for failure, stage, cleanup in [((2, 1), 3, []),
                                         ((1, 0x22), 6, [(2, 2)]),
                                         ((1, 0x20), 7, [(1, 0x23), (2, 2)])]:
            with self.subTest(failure=failure):
                cpu = InstallerCPU()
                cpu.fail[failure] = -3
                self.assertEqual(cpu.run('init'), -3)
                self.assertEqual(self.state(cpu, 4), 0xfffffffd)
                self.assertEqual(self.state(cpu, 18, 1), stage)
                if cleanup:
                    self.assertEqual(cpu.calls[-len(cleanup):], cleanup)
                self.assert_clean(cpu)

    def test_bad_cdb_and_handshake_failure_close_port(self):
        for invalid in (0, 0x3001):
            cpu = InstallerCPU()
            cpu.store(0x2004, invalid, 4)
            self.assertEqual(cpu.run('init'), -13)
            self.assertNotIn(('handshake',), cpu.calls)
            self.assert_clean(cpu)
        cpu = InstallerCPU()
        cpu.handshake_error = -13
        self.assertEqual(cpu.run('init'), -13)
        self.assertNotIn((1, 0x22), cpu.calls)
        self.assert_clean(cpu)

    def test_unsupported_platform_or_existing_snl_do_not_open_port(self):
        for signature, machine in [(b'QDOS', 21), (b'SMSQ', 20)]:
            cpu = InstallerCPU()
            cpu.store(cpu.sysvars, int.from_bytes(signature, 'big'), 4)
            cpu.mem[cpu.sysvars + 0xa7] = machine
            self.assertEqual(cpu.run('init'), -19)
            self.assertEqual(cpu.calls, [(1, 0)])
            self.assert_clean(cpu)
        cpu = InstallerCPU()
        cpu.store(cpu.sysvars + 0x48, 0x7000, 4)
        cpu.store(0x7024, 3, 2)
        cpu.mem[0x7026:0x702a] = b'snl\0'
        self.assertEqual(cpu.run('init'), -9)
        self.assertEqual(cpu.calls, [(1, 0)])
        self.assertEqual(self.state(cpu, 16, 1), 0)
        self.assertEqual(cpu.load(cpu.sysvars + 0x48, 4), 0x7000)

    def test_cleanup_failure_keeps_resources_for_retry(self):
        cpu = InstallerCPU()
        cpu.fail[(1, 0x20)] = -3
        cpu.fail[(1, 0x23)] = -13
        self.assertEqual(cpu.run('init'), -3)
        self.assertEqual(self.state(cpu, 16, 1), 3)
        self.assertTrue(cpu.serial)
        self.assertEqual(cpu.load(cpu.symbols['cleanerr'], 4), 0xfffffff3)
        before = list(cpu.calls)
        self.assertEqual(cpu.run('init'), -9)
        self.assertEqual(cpu.calls, before)
        del cpu.fail[(1, 0x23)]
        self.assertEqual(cpu.run('remove'), 0)
        self.assert_clean(cpu)

    def test_remove_unlinks_tcp_then_snl_then_closes_port(self):
        cpu = InstallerCPU()
        self.assertEqual(cpu.run('init'), 0)
        self.assertEqual(cpu.run('remove'), 0)
        self.assertEqual(cpu.calls[-3:], [(1, 0x21), (1, 0x23), (2, 2)])
        self.assert_clean(cpu)
        before = list(cpu.calls)
        self.assertEqual(cpu.run('remove'), 0)
        self.assertEqual(cpu.calls, before)
        self.assertEqual(cpu.run('init'), 0)

    def test_close_failure_is_retryable(self):
        cpu = InstallerCPU()
        self.assertEqual(cpu.run('init'), 0)
        cpu.fail[(2, 2)] = -13
        self.assertEqual(cpu.run('remove'), -13)
        self.assertEqual(self.state(cpu, 16, 1), 1)
        self.assertTrue(cpu.serial)
        del cpu.fail[(2, 2)]
        self.assertEqual(cpu.run('remove'), 0)
        self.assert_clean(cpu)

    def test_busy_installer_and_remover_leave_the_other_lock_alone(self):
        for entry in ('init', 'remove'):
            cpu = InstallerCPU()
            cpu.store(cpu.symbols['state'] + 17, 128, 1)
            self.assertEqual(cpu.run(entry), -9)
            self.assertEqual(self.state(cpu, 17, 1), 128)
            self.assertEqual(cpu.calls, [])
            self.assertEqual(cpu.reg['a7'], 0xf0000)

    def test_both_open_wrappers_preserve_stack_and_registers(self):
        for entry, name, count in [('snlopen', b'', 28),
                                    ('tcpopen', b'tcp_localhost:80', 32)]:
            for busy in (False, True):
                with self.subTest(entry=entry, busy=busy):
                    cpu = InstallerCPU()
                    cpu.reg.update({f'd{i}': 0xa000 + i for i in range(1, 8)})
                    cpu.reg.update({f'a{i}': 0xb000 + 2 * i for i in range(7)})
                    cpu.reg['a0'] = 0x8000
                    cpu.store(0x8000, len(name), 2)
                    cpu.mem[0x8002:0x8002 + len(name)] = name
                    before = dict(cpu.reg)
                    cpu.store(cpu.symbols['state'] + 17, 128 if busy else 0, 1)
                    self.assertEqual(cpu.run(entry), -1 if busy else -19)
                    for register, value in before.items():
                        if register != 'd0':
                            self.assertEqual(cpu.reg[register], value, register)
                    self.assertEqual(self.state(cpu, count), 0 if busy else 1)
                    self.assertEqual(self.state(cpu, 17, 1), 128 if busy else 0)
                    self.assertEqual(cpu.calls, [])

    def test_unrelated_names_are_not_claimed(self):
        for name in (b'', b'TCP', b'TCPXhost:80', b'SER2IDR'):
            cpu = InstallerCPU()
            cpu.reg['a0'] = 0x8000
            cpu.store(0x8000, len(name), 2)
            cpu.mem[0x8002:0x8002 + len(name)] = name
            self.assertEqual(cpu.run('tcpopen'), -7)
            self.assertEqual(self.state(cpu, 32), 0)

    def test_banner_and_public_result_offsets(self):
        cpu = InstallerCPU()
        self.assertEqual(cpu.symbols['state'] - 0x10000, 4)
        self.assertEqual(cpu.symbols['unentry'] - 0x10000, 40)
        banner = cpu.symbols['banner']
        size = cpu.load(banner, 2)
        self.assertEqual(bytes(cpu.mem[banner + 2:banner + 2 + size]),
                         b'SNLTCP Driver 0.1.10  BSD 2-clause\nCopyright 2026 Steve Jennen\n')
        before = dict(cpu.reg)
        self.assertEqual(cpu.run('boot'), 0)
        for register, value in before.items():
            if register != 'd0':
                self.assertEqual(cpu.reg[register], value, register)

    def test_tcp_diagnostic_stub_stays_within_supervisor_stack_allowance(self):
        cpu = InstallerCPU()
        cpu.reg['a0'] = 0x8000
        name = b'TCP_localhost:80'
        cpu.store(0x8000, len(name), 2)
        cpu.mem[0x8002:0x8002 + len(name)] = name
        initial_sp = cpu.reg['a7']
        self.assertEqual(cpu.run('tcpopen'), -19)
        self.assertGreaterEqual(min(cpu.stack_trace), initial_sp - 8)
        self.assertEqual(cpu.reg['a7'], initial_sp)
        self.assertEqual(self.state(cpu, 32), 1)
        self.assertEqual(self.state(cpu, 17, 1), 0)
