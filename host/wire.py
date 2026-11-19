"""SNLTCP v2 framing. CRC and escaping follow the original TCP transport."""
from binascii import crc_hqx
from dataclasses import dataclass
import struct

VERSION = 2
LIMIT = 520
HEADER = struct.Struct('>BBBHBH')


@dataclass(frozen=True)
class Frame:
    service: int
    operation: int
    sequence: int
    status: int = 0
    payload: bytes = b''


def encode(frame):
    if len(frame.payload) > LIMIT:
        raise ValueError('payload exceeds 520 bytes')
    data = HEADER.pack(VERSION, frame.service, frame.operation,
                       frame.sequence, frame.status, len(frame.payload)) + frame.payload
    data += struct.pack('>H', crc_hqx(data, 0xffff))
    return b'~' + data.replace(b'}', b'}]').replace(b'~', b'}^') + b'~'


class Decoder:
    """Incremental bounded decoder; serial timeout gaps preserve partial frames."""
    def __init__(self, on_error=None):
        self.active = self.escaped = False
        self.data = bytearray()
        self.on_error = on_error

    def error(self, reason):
        if self.on_error:
            self.on_error(f'DROP {reason}')

    def feed(self, chunk):
        frames = []
        for byte in chunk:
            if byte == 0x7e:
                if self.active and not self.escaped and len(self.data) >= HEADER.size + 2:
                    version, service, op, seq, status, size = HEADER.unpack_from(self.data)
                    if (version == VERSION and size <= LIMIT
                            and len(self.data) == HEADER.size + size + 2
                            and crc_hqx(self.data, 0xffff) == 0):
                        frames.append(Frame(service, op, seq, status,
                                            bytes(self.data[HEADER.size:-2])))
                    else:
                        self.error('version, length or CRC mismatch')
                elif self.active and (self.data or self.escaped):
                    self.error('short frame or unfinished escape')
                self.data.clear()
                self.active, self.escaped = True, False
            elif self.active:
                if self.escaped:
                    self.escaped = False
                    if byte not in (0x5d, 0x5e):
                        self.error('invalid escape')
                        self.active = False
                        continue
                    self.data.append(byte ^ 0x20)
                elif byte == 0x7d:
                    self.escaped = True
                else:
                    self.data.append(byte)
                if len(self.data) > HEADER.size + LIMIT + 2:
                    self.error('oversize frame')
                    self.active = False
                    self.data.clear()
        return frames


def write_all(port, data):
    view = memoryview(data)
    while view:
        count = port.write(view)
        if count is None or not 0 < count <= len(view):
            raise OSError('serial write made no valid progress')
        view = view[count:]
