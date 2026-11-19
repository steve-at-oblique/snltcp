# First shared-host milestone

Implemented November 19, 2026. Eight shared-host tests pass, including the
binary file/socket/file sequence using temporary host files and a real TCP
loopback connection. The executable stdin/stdout harness is also tested.

New tracked code depends only on Python's standard library for tests and the
binary development harness. Serial mode adds pyserial. No runtime import or
path lookup accesses the ignored reference components or original projects.

Adapted source provenance:

- `host/files.py`: file/session methods extracted from SNL's `snl_serial`;
  excludes its legacy serial command parser and standalone daemon entry point.
- `host/sockets.py`: socket backend extracted from `qltcpip_serial.py`, with
  512-byte data bounds and pending handling for nonblocking I/O races.
- `host/wire.py`: new incremental v2 decoder and encoder, using the original
  TCP CRC/escaping convention with a service field and larger bounded payload.
- `host/dispatcher.py`, `host/__main__.py`: new shared service dispatcher and
  single-port daemon entry point.

The root LICENSE retains applicable copyright and redistribution notices.
SOURCE_MANIFEST.json identifies exact imported source snapshots.

This milestone does not provide a QL assembly driver, full SNL operation parity,
or hardware validation. The existing assembly reference guards remain intact.
The initial filesystem wire subset supports open/read/write/close, directory
snapshots, headers, flush, delete, and file-only reset. See WIRE.md for deferred
operations and timeout recovery limits. The next step is to implement the
combined resident QL installer and shared frame transaction routine.
