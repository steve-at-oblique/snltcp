"""Small source-level 68000 harness for installer control flow and stack tests.

This interprets source instructions, not opcodes. It does not validate Talent
syntax, instruction sizes, exception frames, interrupts, or hardware drivers.
Traps and the separately tested wire handshake are explicit test boundaries.
"""
import ast
from pathlib import Path
import re


def operands(text):
    return re.split(r',(?=(?:[^\(]*\([^\)]*\))*[^\)]*$)', text)


class InstallerCPU:
    def __init__(self):
        source = (Path(__file__).resolve().parents[1] / 'driver/snltcp_asm').read_text()
        self.reg = {f'{p}{n}': 0 for p in 'da' for n in range(8)}
        self.reg['a7'] = 0xf0000
        self.mem = bytearray(0x100000)
        self.symbols, self.code = {}, {}
        self.z = self.c = self.n = self.v = False
        self.calls, self.fail = [], {}
        self.handshake_error = 0
        self.stack_trace = []
        self.hooks = {}
        self.jsr_hooks = {}
        self.serial = False
        self.sysvars = 0x1000
        address = 0x10000
        for raw in source.splitlines():
            line = raw.split(';', 1)[0].rstrip()
            if not line:
                continue
            label = None
            if not line[0].isspace():
                label, line = line.split(None, 1)
                assert len(label) <= 8, label
                assert label not in self.symbols, label
                self.symbols[label] = address
            fields = line.strip().split(None, 1)
            instruction, args = fields[0].lower(), fields[1] if len(fields) > 1 else ''
            op, _, size = instruction.partition('.')
            width = {'b': 1, 'w': 2, 'l': 4}.get(size, 2)
            if op == 'equ':
                self.symbols[label] = address if args == '*' else self.number(args)
            elif op == 'dc':
                for value in re.findall(r"'[^']*'|[^,]+", args):
                    value = value.strip()
                    if value.startswith("'"):
                        data = ast.literal_eval(value).encode('ascii')
                    else:
                        data = self.number(value).to_bytes(width, 'big')
                    self.mem[address:address + len(data)] = data
                    address += len(data)
            elif op == 'ds':
                address += self.number(args) * width
            elif op != 'end':
                # Instruction sizes are placeholders except for the public header.
                length = 4 if op == 'jmp' else 2
                self.code[address] = (op, width, operands(args.lower()) if args else [], address + length)
                address += length
        self.store(self.sysvars, int.from_bytes(b'SMSQ', 'big'), 4)
        self.mem[self.sysvars + 0xa7] = 21
        self.store(self.sysvars + 0x78, 0x2000, 4)
        self.store(0x2004, 0x3000, 4)
        self.store(0x3004, 0x4000, 4)
        self.store(0x4004, 0x5000, 4)
        self.store(0xd0, 0x6000, 2)

    def number(self, text):
        text = text.strip()
        if text in self.symbols:
            return self.symbols[text]
        text = re.sub(r'\$([0-9a-fA-F]+)', r'0x\1', text)
        text = re.sub(r'\b[a-z_][a-z_0-9]*\b',
                      lambda m: str(self.symbols[m[0]]) if m[0] in self.symbols else m[0], text)
        return eval(text, {'__builtins__': {}}, {})

    def load(self, address, width):
        assert 0 <= address <= len(self.mem) - width
        assert width == 1 or address % 2 == 0, ('unaligned read', address)
        return int.from_bytes(self.mem[address:address + width], 'big')

    def store(self, address, value, width):
        assert 0 <= address <= len(self.mem) - width
        assert width == 1 or address % 2 == 0, ('unaligned write', address)
        self.mem[address:address + width] = (value & ((1 << (8 * width)) - 1)).to_bytes(width, 'big')

    def address(self, text, width):
        match = re.fullmatch(r'(-)?([^()]*)\((a[0-7]|pc)(?:,(d[0-7])\.(w|l))?\)(\+)?', text)
        if not match:
            return self.number(text)
        pre, displacement, register, index, index_size, post = match.groups()
        if pre and displacement:
            displacement, pre = '-' + displacement, None
        step = 2 if register == 'a7' and width == 1 else width
        if pre:
            self.reg[register] -= step
        result = (0 if register == 'pc' else self.reg[register]) + (self.number(displacement) if displacement else 0)
        if index:
            value = self.reg[index]
            if index_size == 'w':
                value = value & 65535
                value = value - 65536 if value & 32768 else value
            result += value
        if post:
            self.reg[register] += step
        return result

    def get(self, text, width):
        if text.startswith('#'):
            return self.number(text[1:]) & ((1 << (width * 8)) - 1)
        if text in self.reg:
            return self.reg[text] & ((1 << (width * 8)) - 1)
        return self.load(self.address(text, width), width)

    def put(self, text, value, width):
        mask = (1 << (width * 8)) - 1
        value &= mask
        if text in self.reg:
            if text.startswith('a'):
                self.reg[text] = value | (0xffff0000 if width == 2 and value & 32768 else 0)
            else:
                self.reg[text] = (self.reg[text] & ~mask) | value
        else:
            self.store(self.address(text, width), value, width)

    def flags(self, value, width):
        self.z = value & ((1 << (width * 8)) - 1) == 0
        self.n = bool(value & (1 << (width * 8 - 1)))
        self.c = self.v = False

    def push(self, value):
        self.reg['a7'] -= 4
        self.store(self.reg['a7'], value, 4)

    def pop(self):
        value = self.load(self.reg['a7'], 4)
        self.reg['a7'] += 4
        return value

    @staticmethod
    def registers(text):
        result = []
        for part in text.split('/'):
            if '-' in part:
                start, end = part.split('-')
                result.extend(start[0] + str(i) for i in range(int(start[1]), int(end[1]) + 1))
            else:
                result.append(part)
        return result

    def trap(self, vector):
        operation = self.reg['d0']
        self.calls.append((vector, operation))
        status = self.fail.get((vector, operation), 0)
        if not status:
            if (vector, operation) == (1, 0):
                self.reg['a0'] = self.sysvars
            elif (vector, operation) == (2, 1):
                assert self.reg['d1'] == 0, 'serial must belong to job zero'
                assert not self.serial, 'duplicate serial open'
                self.serial = True
                self.reg['a0'] = 0x12340001
            elif (vector, operation) == (2, 2):
                assert self.serial
                assert self.reg['a0'] == 0x12340001
                self.serial = False
            elif vector == 1 and operation in (0x20, 0x22):
                slot = self.sysvars + (0x44 if operation == 0x20 else 0x48)
                link = self.reg['a0']
                self.store(link, self.load(slot, 4), 4)
                self.store(slot, link, 4)
            elif vector == 1 and operation in (0x21, 0x23):
                slot = self.sysvars + (0x44 if operation == 0x21 else 0x48)
                link = self.reg['a0']
                while self.load(slot, 4) != link:
                    slot = self.load(slot, 4)
                    assert slot, 'removing absent driver'
                self.store(slot, self.load(link, 4), 4)
            else:
                raise AssertionError(('unexpected trap', vector, operation))
        self.reg['d0'] = status & 0xffffffff
        self.reg['a1'] = 0xdead  # documented scratch register at trap boundaries

    def run(self, entry):
        pc = self.symbols[entry]
        self.push(0)
        for _ in range(20000):
            self.stack_trace.append(self.reg['a7'])
            if not pc:
                result = self.reg['d0']
                return result - 0x100000000 if result & 0x80000000 else result
            hook = next((hook for name, hook in self.hooks.items() if pc == self.symbols[name]), None)
            if hook:
                hook(self)
                pc = self.pop()
                continue
            if pc == self.symbols['linkinit']:
                self.calls.append(('handshake',))
                self.reg['d0'] = self.handshake_error & 0xffffffff
                if not self.handshake_error:
                    self.store(self.symbols['state'] + 20, 0x12345678, 4)
                pc = self.pop()
                continue
            op, width, args, following = self.code[pc]
            pc = following
            if op == 'moveq':
                self.put(args[1], self.number(args[0][1:]), 4)
                self.flags(self.reg[args[1]], 4)
            elif op in ('move', 'movea'):
                value = self.get(args[0], width)
                self.put(args[1], value, width)
                if not args[1].startswith('a') or args[1] not in self.reg:
                    self.flags(value, width)
            elif op == 'lea':
                self.reg[args[1]] = self.address(args[0], 4)
            elif op == 'movem':
                saving = args[1] == '-(a7)'
                regs = self.registers(args[0] if saving else args[1])
                if saving:
                    for register in reversed(regs):
                        self.push(self.reg[register])
                else:
                    for register in regs:
                        self.reg[register] = self.pop()
            elif op in ('tst', 'clr'):
                value = self.get(args[0], width) if op == 'tst' else 0
                if op == 'clr':
                    self.put(args[0], 0, width)
                self.flags(value, width)
            elif op == 'tas':
                value = self.get(args[0], 1)
                self.flags(value, 1)
                self.put(args[0], value | 128, 1)
            elif op in ('btst', 'bset', 'bclr'):
                bit = self.get(args[0], 4)
                size = 4 if args[1] in self.reg else 1
                value = self.get(args[1], size)
                self.z = not bool(value & (1 << bit))
                if op != 'btst':
                    self.put(args[1], value | (1 << bit) if op == 'bset' else value & ~(1 << bit), size)
            elif op in ('andi', 'ori', 'eori', 'eor'):
                a, b = self.get(args[0], width), self.get(args[1], width)
                value = {'andi': a & b, 'ori': a | b, 'eori': a ^ b, 'eor': a ^ b}[op]
                self.put(args[1], value, width)
                self.flags(value, width)
            elif op in ('cmpi', 'cmp', 'cmpa', 'cmpm', 'add', 'addi', 'addq', 'adda', 'sub', 'subq', 'suba'):
                if op in ('adda', 'suba'):
                    amount = self.get(args[0], width)
                    if width == 2 and amount & 32768:
                        amount -= 65536
                    value = self.reg[args[1]] + (amount if op == 'adda' else -amount)
                    self.put(args[1], value, 4)
                    continue
                a, b = self.get(args[0], width), self.get(args[1], width)
                adding = op in ('add', 'addi', 'addq', 'adda')
                value = b + a if adding else b - a
                if op not in ('cmpi', 'cmp', 'cmpa', 'cmpm'):
                    self.put(args[1], value, width)
                if op not in ('suba', 'adda'):
                    self.flags(value, width)
                    self.c = value > (1 << (width * 8)) - 1 if adding else b < a
            elif op in ('lsl', 'lsr'):
                a, b = self.get(args[0], width), self.get(args[1], width)
                value = b << a if op == 'lsl' else b >> a
                self.put(args[1], value, width)
                self.flags(value, width)
            elif op in ('dbra', 'dbne'):
                if op == 'dbne' and not self.z:
                    continue
                value = (self.get(args[0], 2) - 1) & 65535
                self.put(args[0], value, 2)
                if value != 65535:
                    pc = self.symbols[args[1]]
            elif op == 'bsr':
                self.push(pc)
                pc = self.symbols[args[0]]
            elif op == 'rts':
                pc = self.pop()
            elif op == 'trap':
                self.trap(self.number(args[0][1:]))
            elif op == 'jsr':
                target = self.address(args[0], 4)
                if target in self.jsr_hooks:
                    self.jsr_hooks[target](self)
                else:
                    assert target == 0x6000, f'unexpected JSR target {target:#x}'
                    self.reg['d0'] = 0
            elif op == 'nop':
                pass
            elif op.startswith('b'):
                condition = {'bra': True, 'beq': self.z, 'bne': not self.z,
                             'bcs': self.c, 'blo': self.c, 'bhs': not self.c,
                             'bhi': not self.c and not self.z, 'bmi': self.n,
                             'blt': self.n != self.v}[op]
                if condition:
                    pc = self.symbols[args[0]]
            else:
                raise AssertionError(('unsupported executed instruction', op, args))
        raise AssertionError('source execution did not terminate')
