# Integration sequence

## Agreed scope

One installer, two device registrations, one serial channel, one daemon,
one complete request/reply at a time. Preserve SNL entry guards. Initial target:
QIMSI Gold with SMSQ/E and SER2IDR. Keep the imported portability routines for
later work, without claiming other platforms have been validated.

## Implementation steps

Steps 1 and 2 now have an initial implementation in `docs/WIRE.md` and `host/`.
The shared tests pass for the initial file/socket operation subset. Additional
filesystem wire operations are listed as deferred in the protocol contract.
The next development step is the combined resident assembly installer and
transport. Host tests alone do not establish QL hardware compatibility.
`driver/linkprobe_asm` now provides a diagnostic v2 frame encoder/decoder with
the table CRC, plus RESET/HELLO validation. See `LINK_PROBE.md` for the hardware
test before adapting its I/O wrapper to resident driver context. The user has
now reported PASS for that probe on QIMSI Gold USB / SMSQ/E 3.43, with the
40 MHz FPGA 68000. The next step remains resident installation and direct
serial dispatch; file/socket operations are not yet hardware validated.

The next source milestone is now implemented in `driver/snltcp_asm`: resident
installation, job-zero serial ownership, separate SNL/TCP registrations, the
shared TAS guard and private stack, diagnostics, rollback and removal. It reuses
the proven probe framing for the installation handshake. See
`RESIDENT_INSTALLER.md` for the hardware test. Device OPEN operations currently
return not implemented. Direct serial dispatch from resident driver context and
actual file/socket request adaptation are the next implementation work.

Version 0.1.1 subsequently passed its installer lifecycle checks on QIMSI.
Version 0.1.2 now adds a guarded resident HELLO control entry at offset 44,
with nonblocking direct serial dispatch, table CRC, bounded polling and failed
link blocking. Source tests and cross-assembled 68000 instruction emulation
pass. The user subsequently reported the first resident HELLO hardware pass:
result 0 and successes 1, following installation 0/15/8. A repeated call also
passed (successes 2, link blocked 0, flags 15, unchanged serial ID/CDB). See
`RESIDENT_HELLO.md`. Application file
and socket operations remain unimplemented on the QL side.

1. Define the shared wire contract before editing the two driver transports.
   Use TCP framing as the starting point. Reserve separate file and socket
   operation spaces, define maximum payloads and sequence/error semantics,
   and accommodate SNL's larger existing transfers through bounded chunks.
   Do not assume the existing 512-byte TCP payload limit can hold every SNL
   operation unchanged.
2. Build the combined host dispatcher using the copied SNL file backend and
   TCP socket backend. Own the serial port once. Keep backend state separate:
   TCP Reset closes sockets only; link/session recovery explicitly invalidates
   affected handles. Do not guess service identity from arbitrary raw data bytes.
3. Build a resident assembly installer with both MT.LDD and MT.LIOD linkage
   blocks. Open SER2IDR once as job zero before registering the services.
   Both services reference shared transport state. Preserve the SNL guards
   and review stack ownership and all install-failure cleanup paths.
4. Adapt SNL requests and TCP requests to the common transaction routine.
   Retain file metadata/directory behavior, raw binary socket behavior,
   and prompt empty socket polling. Service switches must neither close the
   physical serial channel nor silently reset the other service.
5. Extend the existing host dispatch tests with real temporary files and loopback sockets, including
   the file/socket/file sequence, partial serial I/O, malformed frames, and
   reset isolation. Re-run inherited regression tests as components change.
6. Assemble with Talent/Quanta 2.02 and validate on the QL: install once,
   copy a binary file and compare it, open/use/close TCP, then copy and compare
   another file without restarting either side. Check directory and metadata
   behavior as well. Record memory use and hardware observations.

## Baseline references

- `../components/snldriver/SNLdriver_asm`: filesystem registration, guarded
  entry points, stack handling, serial setup and bulk I/O.
- `../components/snldriver/snl_serial`: file operations and session state.
- `../components/qltcpip/driver/tcpdev_asm`: TCP registration and serial framing.
- `../components/qltcpip/host/wire.py`: existing TCP framing and dispatch.
- `../components/qltcpip/qltcpip_serial.py`: socket backend and daemon entry point.

These are starting points; simply linking the two original drivers would open
the same serial device twice and leave incompatible wire protocols in place.
