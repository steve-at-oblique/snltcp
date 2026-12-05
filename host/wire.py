"""SNLTCP framing for storage, link and socket traffic."""
from binascii import crc_hqx
from dataclasses import dataclass
import struct

VERSION = 2
FILE_SERVICE = 1
STORAGE_HEADER = (3, 0xa1)
RAW_STORAGE_HEADER = (4, 0xa2)
RAW_IDLE_SECONDS = 0.5
LIMIT = 520
HEADER = struct.Struct('>BBBHBH')


@dataclass(frozen=True)
class Frame:
    service: int
    operation: int
    sequence: int
    status: int = 0
    payload: bytes = b''
    crc: bool = True
    raw: bool = False


def encode(frame):
    if len(frame.payload) > LIMIT:
        raise ValueError('payload exceeds 520 bytes')
    if frame.raw:
        if frame.crc or frame.service != FILE_SERVICE:
            raise ValueError('raw framing is only defined for CRC-free storage')
        version, service = RAW_STORAGE_HEADER
    elif frame.crc:
        version, service = VERSION, frame.service
    else:
        if frame.service != FILE_SERVICE:
            raise ValueError('CRC-free framing is only defined for storage')
        version, service = STORAGE_HEADER
    data = HEADER.pack(version, service, frame.operation, frame.sequence,
                       frame.status, len(frame.payload))
    if not frame.raw:
        data += frame.payload
    if frame.crc:
        data += struct.pack('>H', crc_hqx(data, 0xffff))
    packet = b'~' + data.replace(b'}', b'}]').replace(b'~', b'}^') + b'~'
    return packet + frame.payload if frame.raw else packet


class Decoder:
    """Incremental bounded decoder; serial timeout gaps preserve partial frames."""
    def __init__(self, on_error=None):
        self.active = self.escaped = False
        self.data = bytearray()
        self.raw_header = None
        self.on_error = on_error

    def error(self, reason):
        if self.on_error:
            self.on_error(f'DROP {reason}')

    def expire_raw(self):
        if self.raw_header is not None:
            self.raw_header = None
            self.data.clear()
            self.error('incomplete raw storage payload')

    def feed(self, chunk):
        frames = []
        offset = 0
        while offset < len(chunk):
            if self.raw_header is not None:
                op, seq, status, size = self.raw_header
                count = min(size - len(self.data), len(chunk) - offset)
                self.data.extend(chunk[offset:offset + count])
                offset += count
                if len(self.data) == size:
                    frames.append(Frame(FILE_SERVICE, op, seq, status, bytes(self.data),
                                        crc=False, raw=True))
                    self.raw_header = None
                    self.data.clear()
                continue
            byte = chunk[offset]
            offset += 1
            if byte == 0x7e:
                if self.active and not self.escaped and len(self.data) >= HEADER.size:
                    version, service, op, seq, status, size = HEADER.unpack_from(self.data)
                    storage = (version, service) == STORAGE_HEADER
                    end = HEADER.size + size
                    if (version, service) == RAW_STORAGE_HEADER:
                        if size > LIMIT or len(self.data) != HEADER.size:
                            self.error('invalid raw storage header length')
                        elif size:
                            self.raw_header = (op, seq, status, size)
                        else:
                            frames.append(Frame(FILE_SERVICE, op, seq, status, crc=False, raw=True))
                        self.data.clear()
                        self.active = False
                        continue
                    if (size <= LIMIT and len(self.data) == end + (0 if storage else 2)
                            and (storage or (version == VERSION and crc_hqx(self.data, 0xffff) == 0))):
                        if storage:
                            service = FILE_SERVICE
                        frames.append(Frame(service, op, seq, status,
                                            bytes(self.data[HEADER.size:end]), crc=not storage))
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


def read_serial_chunk(port):
    """Read queued bytes in bulk, or block for one byte when idle."""
    return port.read(min(port.in_waiting or 1, 4096))
