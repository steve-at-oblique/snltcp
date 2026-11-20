"""Execute the new resident body, actual framing and direct serial adapter source.

The supervisor body is entered directly: SMS.XTOP exception frames are not
emulated here. Hardware checks of entry+44 remain required.
"""
import tempfile
import unittest

from asm_cpu import InstallerCPU
from host.dispatcher import Dispatcher
from host.wire import Decoder, encode


class ResidentHelloTests(unittest.TestCase):
    def cpu(self, response=True, corrupt=False, epoch_mismatch=False):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        backend = Dispatcher({'1': temporary.name})
        self.addCleanup(backend.close)
        backend.epoch = b'~}ABCDEF'
        cpu = InstallerCPU()
        self.assertEqual(cpu.run('init'), 0)
        cpu.mem[cpu.symbols['state'] + 19] = 1  # active session for HELLO tests
        epoch = b'wrong123' if epoch_mismatch else backend.epoch
        address = cpu.symbols['state'] + cpu.symbols['st_epoch']
        cpu.mem[address:address + 8] = epoch
        wire = Decoder()
        queue = bytearray()
        requests = []
        clock = [0]

        def get_clock(machine):
            clock[0] += 0.02 if response else 1
            machine.reg['d0'] = int(clock[0])

        def serial(machine):
            operation = machine.reg['d0']
            self.assertEqual(machine.reg['a0'], 0x3000)
            self.assertEqual(machine.reg['a3'], 0x4000 - 24)
            self.assertEqual(machine.reg['d1'], 0)
            self.assertEqual(machine.reg['d3'], 0)
            self.assertEqual(machine.reg['d7'], 0)
            if operation == 7:
                count = min(3, machine.reg['d2'])
                start = machine.reg['a1']
                frames = wire.feed(bytes(machine.mem[start:start + count]))
                for frame in frames:
                    requests.append(frame)
                    if response:
                        reply = bytearray(encode(backend.dispatch(frame)))
                        if corrupt:
                            reply[2] ^= 1
                        queue.extend(reply)
                # Partial writes with ERR.NC still acknowledge real progress.
                machine.reg['d0'] = 0xffffffff if count < machine.reg['d2'] else 0
                machine.reg['d1'] = count
            else:
                self.assertEqual(operation, 3)
                self.assertEqual(machine.reg['d2'], 128)
                start = machine.reg['a1']
                count = min(3, len(queue))
                machine.mem[start:start + count] = queue[:count]
                del queue[:count]
                machine.reg['d0'] = 0xffffffff
                machine.reg['d1'] = count
            # Protect caller state against a destructive serial access routine.
            for register in [*(f'd{i}' for i in range(2, 8)), *(f'a{i}' for i in range(7))]:
                machine.reg[register] = 0xdead00

        cpu.hooks['clock'] = get_clock
        cpu.jsr_hooks[0x5000] = serial
        cpu.calls.clear()
        return cpu, requests

    def control(self, cpu, name, width=4):
        return cpu.load(cpu.symbols['control'] + cpu.symbols[name], width)

    def test_real_hello_frame_partial_writes_and_repeat(self):
        cpu, requests = self.cpu()
        before = dict(cpu.reg)
        self.assertEqual(cpu.run('resbody'), 0)
        self.assertEqual(self.control(cpu, 'ct_count'), 1)
        self.assertEqual(self.control(cpu, 'ct_mode', 1), 0)
        self.assertEqual(cpu.mem[cpu.symbols['state'] + 19], 1)
        self.assertEqual(cpu.mem[cpu.symbols['state'] + 17], 0)
        for register, value in before.items():
            if register not in ('d0', 'a1'):
                self.assertEqual(cpu.reg[register], value, register)
        self.assertEqual([(r.service, r.operation) for r in requests], [(0, 0)])
        self.assertEqual(cpu.calls, [], 'resident transaction must not nest TRAP #3')
        self.assertEqual(cpu.run('resbody'), 0)
        self.assertEqual(self.control(cpu, 'ct_count'), 2)
        self.assertNotEqual(requests[0].sequence, requests[1].sequence)

    def test_timeout_leaves_handshake_retryable(self):
        cpu, requests = self.cpu(response=False)
        self.assertEqual(cpu.run('resbody'), -13)
        self.assertEqual(cpu.mem[cpu.symbols['state'] + 19], 0)
        self.assertEqual(self.control(cpu, 'ct_mode', 1), 0)
        self.assertEqual(self.control(cpu, 'ct_count'), 0)
        cpu.handshake_error = -13
        self.assertEqual(cpu.run('resbody'), -13)
        self.assertEqual(cpu.calls, [('handshake',)])
        self.assertEqual(len(requests), 1, 'unfinished handshake must not send application traffic')
        self.assertEqual(cpu.reg['a7'], 0xf0000)

    def test_epoch_change_is_rejected(self):
        cpu, requests = self.cpu(epoch_mismatch=True)
        self.assertEqual(cpu.run('resbody'), -13)
        self.assertEqual(cpu.mem[cpu.symbols['state'] + 19], 0)
        self.assertEqual(self.control(cpu, 'ct_count'), 0)

    def test_busy_or_removed_driver_sends_nothing(self):
        for busy in (False, True):
            cpu, requests = self.cpu()
            if busy:
                cpu.mem[cpu.symbols['state'] + 17] = 128
            else:
                self.assertEqual(cpu.run('remove'), 0)
            self.assertEqual(cpu.run('resbody'), -9 if busy else -19)
            self.assertEqual(requests, [])
            self.assertEqual(cpu.mem[cpu.symbols['state'] + 17], 128 if busy else 0)
            self.assertEqual(cpu.reg['a7'], 0xf0000)
