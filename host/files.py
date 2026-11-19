"""File/session backend adapted from SNL 2.39. See LICENSE and SOURCE_MANIFEST.json.

Legacy serial parsing is intentionally excluded; the shared protocol owns I/O.
"""
# Copyright 2026 Steve Jennen; BSD-2-Clause.
import datetime

import errno

import io

import json

import os

import shutil

import secrets

from pathlib import Path

import struct

import sys

import tempfile

import time

MAX_BLOCK = 512

MAX_FILE = 0x7FFFFFFF

EMULATOR_MAGIC = b"]!QDOS File Header"

def log_message(message, *, file=None, flush=True):
    """Prefix each console line with the host's local date/time to milliseconds."""
    timestamp = datetime.datetime.now().strftime("%m/%d/%Y %H:%M:%S.%f")[:-3]
    for line in str(message).splitlines() or [""]:
        try:
            print(f"{timestamp} {line}", file=file, flush=flush)
        except BrokenPipeError:
            # Ctrl-C can stop tee before our finally block prints its summary.
            # Logging must not interrupt file/session cleanup. Redirect the
            # broken descriptor so Python's final buffered flush is safe too.
            stream = sys.stdout if file is None else file
            try:
                with open(os.devnull, "w") as sink:
                    os.dup2(sink.fileno(), stream.fileno())
            except (AttributeError, OSError, ValueError):
                pass  # In-memory/custom output streams may have no descriptor.
            return

NF, EX, IU, EF, DF, BN, TE, BP, NI, RO = -7, -8, -9, -10, -11, -12, -13, -15, -19, -20

class QDOSError(Exception):
    def __init__(self, code):
        self.code = code


def status(code):
    return bytes((code & 255,))

def write_all(port, data):
    view = memoryview(data)
    while view:
        sent = port.write(view)
        if not sent:
            raise OSError("Serial write made no progress")
        view = view[sent:]

def error_code(exc):
    if isinstance(exc, QDOSError):
        return exc.code
    if isinstance(exc, FileNotFoundError):
        return NF
    if isinstance(exc, FileExistsError):
        return EX
    if isinstance(exc, PermissionError):
        return RO
    if isinstance(exc, (UnicodeError, ValueError, IsADirectoryError)):
        return BN
    if isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EDQUOT, errno.EFBIG):
        return DF
    return TE

def qdos_now():
    """Host local wall time as unsigned seconds since 1961 (no Linux mtime)."""
    return max(0, min(0xFFFFFFFE, int((datetime.datetime.now()
               - datetime.datetime(1961, 1, 1)).total_seconds())))

class Session:
    """One file per connection; translate emulator wrappers to QDOS metadata."""
    def __init__(self, drives):
        self.drives = {str(k): Path(v).resolve() for k, v in drives.items()}
        self.file = None
        self.path = None
        self.name = b""
        self.mode = 1
        self.header = bytearray(64)
        self.payload_base = 0
        self.drive = None
        self.modified = False
        self.date_fixed = False
        self.version_fixed = False

    def require_file(self, writing=False):
        if self.file is None:
            raise QDOSError(-6)
        if writing and self.mode in (1, 4):
            raise QDOSError(RO)

    def meta_path(self):
        return self.path.parent / ".snl_headers" / (self.path.name + ".json")

    def save_header(self):
        self.require_file()
        dest = self.meta_path()
        dest.parent.mkdir(exist_ok=True)
        # Keep metadata inside the drive even if an administrator placed a symlink.
        if dest.parent.resolve() != self.path.parent / ".snl_headers":
            raise QDOSError(BN)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", dir=dest.parent, delete=False) as out:
                tmp = out.name
                json.dump({"header": self.header.hex(), "wrapper_metadata": bool(self.payload_base)}, out)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, dest)
            tmp = None
        finally:
            if tmp is not None:
                os.unlink(tmp)

    @staticmethod
    def validate_name(name, empty=False):
        text = name.decode("ascii")
        if ((not name and not empty) or len(name) > 36 or text in (".", "..")
                or any(c in text for c in ("/", "\\", "\x00"))
                or text.lower().startswith(".snl_")):
            raise QDOSError(BN)
        return text

    def drive_root(self, drive):
        root = self.drives.get(str(drive))
        if root is None or not root.is_dir():
            raise QDOSError(NF)
        return root

    def match_entry(self, parent, text):
        matches = [p for p in parent.iterdir()
                   if p.name.isascii() and p.name.lower() == text.lower()]
        if len(matches) > 1:
            raise QDOSError(BN)
        if matches and matches[0].is_symlink():
            raise QDOSError(BN)
        return matches[0] if matches else None

    def resolve_name(self, drive, name):
        text = self.validate_name(name)
        parent = self.drive_root(drive)
        while True:
            self.validate_name(text.encode("ascii"))
            # Exact flat names win, preserving existing underscore filenames.
            exact = self.match_entry(parent, text)
            if exact is not None:
                return exact
            # A trailing underscore may name a directory rather than a file.
            if text.endswith("_"):
                exact = self.match_entry(parent, text[:-1])
                if exact is not None and exact.is_dir():
                    return exact
            # Longest existing directory prefix wins; never split every '_'.
            prefixes = [p for p in parent.iterdir()
                        if p.name.isascii() and not p.name.startswith(".")
                        and text.lower().startswith(p.name.lower() + "_")
                        and p.is_dir() and not p.is_symlink()]
            if not prefixes:
                return parent / text
            chosen = max(prefixes, key=lambda p: len(p.name))
            self.match_entry(parent, chosen.name)  # reject ambiguous case aliases
            text = text[len(chosen.name) + 1:]
            parent = chosen

    def qdos_name(self, drive, path):
        return "_".join(path.relative_to(self.drive_root(drive)).parts).encode("ascii")

    def directory_scope(self, drive, name):
        self.validate_name(name, empty=True)
        root = self.drive_root(drive)
        if not name:
            return root, ""
        path = self.resolve_name(drive, name)
        if path.is_dir():
            return path, ""
        return path.parent, path.name

    def directory_header(self, drive, path):
        header = bytearray(64)
        meta = path.parent / ".snl_headers" / (path.name + ".json")
        if meta.parent.is_symlink() or meta.is_symlink():
            raise QDOSError(BN)
        if meta.exists():
            raw = bytes.fromhex(json.loads(meta.read_text())["header"])
            if len(raw) != 64:
                raise QDOSError(BN)
            header[:] = raw
        header[5] = 255
        name = self.qdos_name(drive, path)
        header[14:52] = struct.pack(">H", len(name)) + name.ljust(36, b"\x00")
        return header

    def delete(self, drive, name):
        if self.file is not None:
            raise QDOSError(IU)
        path = self.resolve_name(drive, name)
        if path.is_symlink():
            raise QDOSError(BN)
        if not path.exists():
            raise QDOSError(NF)
        if not (path.is_file() or path.is_dir()):
            raise QDOSError(BN)
        directory = path.parent / ".snl_headers"
        meta = directory / (path.name + ".json")
        if directory.is_symlink() or meta.is_symlink() or (meta.exists() and not meta.is_file()):
            raise QDOSError(BN)
        if path.is_dir():
            children = list(path.iterdir())
            internal = path / ".snl_headers"
            # Only empty metadata storage may be removed implicitly.
            if any(child != internal for child in children) or (internal.exists() and
                    (internal.is_symlink() or not internal.is_dir() or any(internal.iterdir()))):
                raise QDOSError(IU)
            if internal.exists():
                internal.rmdir()
            path.rmdir()
        else:
            path.unlink()
        meta.unlink(missing_ok=True)

    def open(self, drive, mode, name):
        if mode == 4:
            return self.open_directory(drive, name)
        if mode not in (0, 1, 2, 3):
            raise QDOSError(NI)
        path = self.resolve_name(drive, name)
        root = path.parent
        if path.is_dir():
            if mode in (2, 3):
                raise QDOSError(EX)
            return self.open_directory(drive, name)
        if mode == 2 and path.exists():
            raise QDOSError(EX)
        # A new OPEN recovers a stale session after a QL-side port close/reopen.
        self.close()
        header = bytearray(64)
        meta = root / ".snl_headers" / (path.name + ".json")
        if (root / ".snl_headers").is_symlink():
            raise QDOSError(BN)
        f = path.open({0: "r+b", 1: "rb", 2: "x+b", 3: "w+b"}[mode], buffering=0)
        base = 0
        try:
            size = os.fstat(f.fileno()).st_size
            if mode in (0, 1):
                prefix = f.read(44)
                if prefix.startswith(EMULATOR_MAGIC):
                    # sQLux FillQemulator/QHSetHeader: length is BE words.
                    if len(prefix) < 20:
                        raise QDOSError(BN)
                    base = int.from_bytes(prefix[18:20], "big") * 2
                    if base not in (30, 44) or size < base:
                        raise QDOSError(BN)
                    header[4:14] = prefix[20:30]
                if meta.exists():
                    if meta.is_symlink():
                        raise QDOSError(BN)
                    try:
                        saved = json.loads(meta.read_text())
                    except (ValueError, UnicodeError):
                        if not base:
                            raise
                        saved = {}  # legacy stale sidecar cannot hide a wrapper
                    if not base or saved.get("wrapper_metadata") is True:
                        raw = bytes.fromhex(saved["header"])
                        if len(raw) != 64:
                            raise QDOSError(BN)
                        if base:
                            header[52:64] = raw[52:64]
                        else:
                            header[:] = raw
            size -= base
            if size > MAX_FILE:
                raise QDOSError(-4)
        except Exception:
            f.close()
            raise
        self.file, self.path, self.name, self.mode = f, path, self.qdos_name(drive, path), mode
        self.header = header
        self.payload_base = base
        self.drive = str(drive)
        self.modified = mode in (2, 3)
        self.date_fixed = self.version_fixed = False
        if self.modified:
            self.header[52:56] = struct.pack(">I", qdos_now())
        try:
            if mode in (2, 3):
                self.save_header()  # discard stale metadata after overwrite
        except Exception:
            f.close()
            self.file = None
            raise
        return size

    def open_directory(self, drive, name):
        folder, prefix = self.directory_scope(drive, name)
        self.close()
        records = bytearray()
        seen = set()
        reader = Session(self.drives)
        try:
            for path in sorted(folder.iterdir(), key=lambda p: (p.name.lower(), p.name)):
                text = path.name
                if (text.startswith(".") or not text.isascii()
                        or "\\" in text or not text.lower().startswith(prefix.lower())
                        or path.is_symlink() or not (path.is_file() or path.is_dir())):
                    continue
                logical = self.qdos_name(drive, path)
                if len(logical) > 36:
                    continue
                if text.lower() in seen:
                    raise QDOSError(BN)
                seen.add(text.lower())
                if path.is_dir():
                    header = self.directory_header(drive, path)
                    size = 0
                else:
                    if reader.resolve_name(drive, logical) != path:
                        raise QDOSError(BN)
                    reader.open(drive, 1, logical)
                    header = bytearray(reader.read_header())
                    size = reader.file_size()
                    reader.close()
                header[:4] = struct.pack(">I", size + 64)
                records.extend(header)
                if len(records) > MAX_FILE:
                    raise QDOSError(-4)
        finally:
            reader.close()
        self.file = io.BytesIO(records)
        self.path, self.name, self.mode = folder, name, 4
        self.drive = str(drive)
        self.header = self.directory_header(drive, folder) if folder != self.drive_root(drive) else bytearray(64)
        self.payload_base = 0
        self.modified = False
        self.header[5] = 255
        return len(records)

    def file_size(self):
        if self.mode == 4:
            return self.file.getbuffer().nbytes
        return os.fstat(self.file.fileno()).st_size - self.payload_base

    def medium_info(self):
        self.require_file()
        root = self.path if self.mode == 4 else self.path.parent
        usage = shutil.disk_usage(root)
        # Stock DIR prints these 16-bit counts as signed decimal words.
        # Cap rather than wrap/print negatives on modern Linux volumes.
        free = min(usage.free // 512, 32767)
        total = min(usage.total // 512, 32767)
        label = ("SNL" + self.drive).encode("ascii")[:10].ljust(10, b" ")
        return struct.pack(">HH", free, total) + label

    def read(self, offset, count):
        self.require_file()
        if not 0 <= offset <= MAX_FILE or not 0 <= count <= MAX_BLOCK:
            raise QDOSError(BP)
        self.file.seek(self.payload_base + offset)
        return self.file.read(count)

    def write(self, offset, data):
        self.require_file(writing=True)
        if offset < 0 or offset > MAX_FILE or offset + len(data) > MAX_FILE or len(data) > MAX_BLOCK:
            raise QDOSError(BP)
        self.file.seek(self.payload_base + offset)
        # Return an actual count; a short disk write must never be acknowledged as full.
        actual = self.file.write(data)
        if actual:
            self.modified = True
        return actual

    def read_header(self):
        self.require_file()
        header = self.header.copy()
        header[:4] = struct.pack(">I", self.file_size())
        header[14:52] = struct.pack(">H", len(self.name)) + self.name.ljust(36, b"\x00")
        return bytes(header)

    def set_header(self, data):
        self.require_file(writing=True)
        self.modified = True
        if self.payload_base:
            # Embedded type/data-space attributes remain authoritative.
            self.file.seek(20)
            write_all(self.file, data[4:14])
            self.flush()
            self.header[4:14] = data[4:14]
        else:
            self.header[4:14] = data[4:14]  # length is maintained from the payload
            self.save_header()

    def rename(self, full_name):
        self.require_file(writing=True)
        # IOF.RNAM supplies a device-qualified QDOS name; no cross-drive moves.
        if (len(full_name) < 6 or full_name[:3].lower() != b"snl"
                or full_name[4:5] != b"_"
                or full_name[3:4] != self.drive.encode("ascii")):
            raise QDOSError(BN)
        name = full_name[5:]
        matched = self.resolve_name(self.drive, name)
        old = self.path
        if old.is_symlink() or matched.is_symlink():
            raise QDOSError(BN)
        if matched != old and matched.exists():
            raise QDOSError(EX)
        # Resolve the destination parent using the same directory rules.
        dest = matched.parent / (name.decode("ascii") if matched.parent == self.drive_root(self.drive)
                                 else name.decode("ascii")[len(self.qdos_name(self.drive, matched.parent)) + 1:])
        if dest == old:
            return
        old_meta = self.meta_path()
        new_meta = dest.parent / ".snl_headers" / (dest.name + ".json")
        if (old_meta.parent.is_symlink() or old_meta.is_symlink()
                or (old_meta.exists() and not old_meta.is_file())):
            raise QDOSError(BN)
        # Orphan metadata must not be overwritten either. Allow a case-only
        # rename of the same entry on a case-insensitive host filesystem.
        if new_meta.parent.is_symlink():
            raise QDOSError(BN)
        for entry in new_meta.parent.iterdir() if new_meta.parent.exists() else ():
            if entry.name.lower() == new_meta.name.lower() and entry != old_meta:
                raise QDOSError(EX)
        if old_meta.exists():
            new_meta.parent.mkdir(exist_ok=True)
        old.rename(dest)
        try:
            if old_meta.exists():
                old_meta.rename(new_meta)
        except OSError:
            try:
                dest.rename(old)
            except OSError:
                # Keep subsequent operations pointed at the actual payload.
                self.path, self.name = dest, self.qdos_name(self.drive, dest)
                raise
            raise
        self.path, self.name = dest, self.qdos_name(self.drive, dest)

    def make_directory(self, key):
        self.require_file(writing=True)
        if key != 0 or self.file_size() != 0 or self.payload_base:
            raise QDOSError(BP)
        old = self.path
        dest = old.with_name(old.name[:-1] if old.name.endswith("_") else old.name)
        if not dest.name or dest.name.startswith("."):
            raise QDOSError(BN)
        other = self.match_entry(dest.parent, dest.name)
        if other is not None and other != old:
            raise QDOSError(EX)
        old_meta = self.meta_path()
        new_meta = dest.parent / ".snl_headers" / (dest.name + ".json")
        if old_meta.parent.is_symlink() or old_meta.is_symlink() or new_meta.is_symlink():
            raise QDOSError(BN)
        if new_meta != old_meta and new_meta.exists():
            raise QDOSError(EX)
        prefix = dest.name + "_"
        candidates = []
        seen = set()
        for entry in old.parent.iterdir():
            if entry == old or not entry.name.lower().startswith(prefix.lower()):
                continue
            suffix = entry.name[len(prefix):]
            if (not suffix or suffix.startswith(".") or not suffix.isascii()
                    or entry.is_symlink() or not (entry.is_file() or entry.is_dir())):
                raise QDOSError(BN)
            if suffix.lower() in seen:
                raise QDOSError(BN)
            seen.add(suffix.lower())
            meta = entry.parent / ".snl_headers" / (entry.name + ".json")
            if meta.is_symlink() or (meta.exists() and not meta.is_file()):
                raise QDOSError(BN)
            candidates.append((entry, suffix, meta))
        self.flush()
        original_header = self.header[:]
        original_name = self.name
        original_mode = self.mode
        moved = []
        created = removed = False
        self.file.close()
        self.file = None
        try:
            old.unlink()
            removed = True
            dest.mkdir()
            created = True
            for entry, suffix, meta in candidates:
                target = dest / suffix
                entry.rename(target)
                moved.append((entry, target))
                if meta.exists():
                    target_meta = dest / ".snl_headers" / (suffix + ".json")
                    target_meta.parent.mkdir(exist_ok=True)
                    meta.rename(target_meta)
                    moved.append((meta, target_meta))
            if old_meta != new_meta and old_meta.exists():
                old_meta.rename(new_meta)
                moved.append((old_meta, new_meta))
            # Reopen as the directory channel required by IOF.MKDR.
            return self.open_directory(self.drive, self.qdos_name(self.drive, dest))
        except Exception:
            if self.file is not None:
                self.file.close()
                self.file = None
            for before, after in reversed(moved):
                after.rename(before)
            if created:
                internal = dest / ".snl_headers"
                if internal.exists():
                    internal.rmdir()
                dest.rmdir()
            if removed:
                old.touch(exist_ok=False)
            self.path, self.name, self.mode = old, original_name, original_mode
            self.header = original_header
            self.file = old.open("r+b", buffering=0)
            raise

    def truncate(self, offset):
        self.require_file(writing=True)
        size = self.file_size()
        if not 0 <= offset <= size:
            raise QDOSError(BP)
        if offset != size:
            self.file.truncate(self.payload_base + offset)
            self.modified = True

    def file_date(self, value, selector):
        self.require_file()
        if self.mode == 4:
            raise QDOSError(BP)
        if selector not in (0, 2):
            raise QDOSError(BP)
        offset = 52 if selector == 0 else 60
        if value != 0xFFFFFFFF:
            if selector == 0:
                self.require_file(writing=True)
            value = qdos_now() if value == 0 else value
            old = self.header[:]
            self.header[offset:offset + 4] = struct.pack(">I", value)
            try:
                self.save_header()
            except Exception:
                self.header[:] = old
                raise
            if selector == 0:
                self.date_fixed = True
        return struct.unpack(">I", self.header[offset:offset + 4])[0]

    def file_version(self, value):
        self.require_file()
        if self.mode == 4:
            raise QDOSError(BP)
        if value != 0xFFFFFFFF:
            if value > 65535:
                raise QDOSError(BP)
            # Zero preserves the current version, including on read-only COPY sources.
            if value:
                self.require_file(writing=True)
                old = self.header[:]
                self.header[56:58] = struct.pack(">H", value)
                try:
                    self.save_header()
                except Exception:
                    self.header[:] = old
                    raise
            self.version_fixed = True
        return struct.unpack(">H", self.header[56:58])[0]

    def extended_info(self, key):
        self.require_file()
        if key != 0:
            raise QDOSError(BP)
        usage = shutil.disk_usage(self.path if self.mode == 4 else self.path.parent)
        info = bytearray(64)
        label = ("SNL" + self.drive).encode("ascii")[:20]
        info[:2] = struct.pack(">H", len(label))
        info[2:2 + len(label)] = label
        info[22:27] = b"\x00\x03SNL"
        info[28] = int(self.drive)
        # A shared file channel does not make the medium read-only.
        info[29] = 0 if os.access(self.drives[self.drive], os.W_OK) else 1
        struct.pack_into(">HIII", info, 30, 512,
                         min(usage.total // 512, 0xFFFFFFFF),
                         min(usage.free // 512, 0xFFFFFFFF), 64)
        info[44] = 1  # QDOS logical file/header format
        info[47] = 2  # host disk
        info[49:64] = b"\xff" * 15
        return bytes(info)

    def flush(self):
        self.require_file()
        if self.mode not in (1, 4):
            if self.modified:
                old = self.header[:]
                if not self.date_fixed:
                    self.header[52:56] = struct.pack(">I", qdos_now())
                if not self.version_fixed:
                    version = struct.unpack(">H", self.header[56:58])[0]
                    self.header[56:58] = struct.pack(">H", (version + 1) & 65535)
                try:
                    self.save_header()
                except Exception:
                    self.header[:] = old
                    raise
                self.modified = False
            self.file.flush()
            os.fsync(self.file.fileno())

    def close(self):
        if self.file is not None:
            try:
                self.flush()
            finally:
                self.file.close()
                self.file = None

class SessionPool:
    """Independent open files on one serialized serial connection."""
    def __init__(self, drives, statistics=True):
        self.drives = drives
        self.sessions = {}
        self.legacy = Session(drives)
        self.epoch = None
        self.ready_counter = None
        self.next_handle = secrets.randbelow(0x7FFFFFFE) + 1
        self.statistics = statistics
        self.peak = self.opens = self.closes = self.rejected = 0

    def event(self, action, **fields):
        if self.statistics:
            detail = " ".join(f"{k}={v!r}" for k, v in fields.items())
            log_message(f"SNL {action} {detail} active={len(self.sessions)} peak={self.peak}", flush=True)

    def open(self, drive, mode, name):
        session = Session(self.drives)
        path = session.resolve_name(drive, name) if name else session.drive_root(drive)
        # Directory snapshots coexist with file operations; ordinary files
        # permit multiple shared readers but no conflicting exclusive opens.
        if not path.is_dir() and mode != 4:
            for opened in self.sessions.values():
                if opened.path == path and not (opened.mode == 1 and mode == 1):
                    raise QDOSError(IU)
        if self.next_handle > 0xFFFFFFFF:
            raise QDOSError(-3)
        size = session.open(drive, mode, name)
        handle = self.next_handle
        self.next_handle += 1  # never reuse handles during this daemon run
        self.sessions[handle] = session
        self.opens += 1
        self.peak = max(self.peak, len(self.sessions))
        self.event("OPEN", handle=handle, drive=drive, mode=mode, file=session.name.decode("ascii"))
        return handle, size

    def close_handle(self, handle):
        session = self.sessions.pop(handle, None)
        if session is None:
            raise QDOSError(-6)
        try:
            session.close()
        finally:
            self.closes += 1
            self.event("CLOSE", handle=handle, file=session.name.decode("ascii"))

    def close_all(self, reason="shutdown"):
        # One failed flush must not prevent cleanup of the other sessions.
        for handle in list(self.sessions):
            try:
                self.close_handle(handle)
            except (OSError, ValueError, KeyError, QDOSError) as exc:
                self.event("CLOSE ERROR", handle=handle, error=str(exc))
        try:
            self.legacy.close()
        except (OSError, ValueError, KeyError, QDOSError) as exc:
            self.event("CLOSE ERROR", handle="legacy", error=str(exc))
        self.event("SUMMARY", reason=reason, opens=self.opens, closes=self.closes,
                   rejected=self.rejected)

    def ready(self, token):
        epoch = token[:8]
        counter = token[8:]
        if self.sessions and (epoch != self.epoch or (self.ready_counter is not None
                                                    and counter <= self.ready_counter)):
            self.close_all("QL reset")
        self.epoch = epoch
        self.ready_counter = counter
        self.legacy.close()

    def delete(self, drive, name):
        scratch = Session(self.drives)
        path = scratch.resolve_name(drive, name)
        if any(opened.path == path for opened in self.sessions.values()):
            raise QDOSError(IU)
        scratch.delete(drive, name)

    def check_directory_conversion(self, session):
        leaf = session.path.name
        prefix = (leaf[:-1] if leaf.endswith("_") else leaf).lower() + "_"
        for opened in self.sessions.values():
            if (opened is not session and opened.path.parent == session.path.parent
                    and opened.path.name.lower().startswith(prefix)):
                raise QDOSError(IU)
