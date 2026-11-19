# Resident installer — version 0.1.1 diagnostic build

This page records the 0.1.1 lifecycle milestone. The current source is 0.1.2;
see `RESIDENT_HELLO.md` for its added control entry and hardware test.

**Version 0.1.0 is withdrawn from further OPEN testing:** SNL OPEN returned
not implemented, but `OPEN #3,"TCP_localhost:80"` crashed the QL on the first
installation, with no second CALL. The crash cause is not yet established.
The source-level harness did not reproduce it and cannot validate emitted
machine code or actual SMSQ/E exception/stack behavior. The supplied failing
binary has now been disassembled and executed with simulated QDOS traps;
see `TCP_OPEN_BINARY_AUDIT.md`. No cause was identified or freeze reproduced.

Version 0.1.1 is a crash-isolation change, not a confirmed fix. It keeps the
guard but simplifies the matched TCP stub to use only four bytes of additional
supervisor stack, with no private-stack switch or bulk register save. SNL's
working entry and the registration/handshake code are unchanged. The new banner
distinguishes this build. The user has now reported that its TCP OPEN returned
not implemented normally and incremented the TCP OPEN counter to 1. The original
crash cause remains unconfirmed; see `TCP_OPEN_BINARY_AUDIT.md`.

`driver/snltcp_asm` is the new self-contained combined driver source for
Talent/Quanta 2.02, QIMSI Gold USB, SMSQ/E. This milestone installs both
registrations and owns one shared serial channel. It does not yet perform
application file or socket operations. The initial installation has passed on QIMSI Gold USB / SMSQ/E 3.43,
40 MHz FPGA 68000. Device OPEN dispatch and removal still require hardware checks.

The banner is exactly two lines:

```text
SNLTCP Driver 0.1.1  BSD 2-clause
Copyright 2026 Steve Jennen
```

## Installation behavior

The binary, linkage blocks, shared state, buffers, CRC table, and 4096-byte
private stack live together in the RESPR allocation made by the BASIC loader.
Callback addresses and shared-state pointers are filled at run time, so the
flat binary can be loaded at any suitable even address. Both linkage blocks
use the conventional 24-byte task prefix. SNL uses MT.LDD and a 40-byte PDB
size; TCP uses MT.LIOD. These layouts and link/remove calls follow the
[QDOS/SMS Reference Manual, sections 6, 7 and 13](https://kilgus.net/smsqe/QDOS%20SMS%20Reference%20Manual.pdf).

Order of installation:

1. Acquire the shared TAS guard and verify SMSQ/E / QIMSI Gold machine identity.
2. Refuse an existing SNL directory registration, including another loaded
   SNLTCP image, before opening serial or resetting the host.
3. Open SER2IDR with owner job zero and resolve its CDB and serial I/O entry.
4. Run the same RESET/HELLO and epoch checks as the successful link probe.
5. Publish SNL1_ through SNL8_, then TCP_, and mark the image ready.

Repeating `CALL p` on the installed image prints the banner but does not open
another serial channel, relink the devices, or send another RESET. Loading a
second copy and CALLing it is refused while the first SNL registration exists.
All runtime device operations share one guard. SNL OPEN and I/O wrappers acquire
it before switching stacks, preserving SNL's entry protection. The diagnostic
TCP OPEN stub retains the guard and stays on the caller's stack. A busy callback
returns -1 before sending bytes; a busy installer/remover returns -9.

Matching SNL/TCP OPEN calls deliberately return -19 (not implemented) without
creating channels or sending backend requests. TCP names are matched without
case sensitivity at the `TCP_` prefix; unrelated names return -7 so other
drivers can handle them. Successful acquisitions increment separate diagnostic
OPEN counters. The I/O and FORMAT stubs return -19. CLOSE returns success;
no channel can be created by these stubs.

The installation-only handshake uses ordinary TRAP #3 serial calls from BASIC
before either device is published. Resident callbacks never nest that I/O
manager. The saved serial CDB is the foundation for direct serial dispatch
when actual file/socket operations are added.

## Hardware test

The steps below describe the intended checks. The binary audit is complete;
follow the TCP-only first check in `TCP_OPEN_BINARY_AUDIT.md` for 0.1.1 before
the broader sequence here. Version 0.1.1 is not hardware proven.

1. Assemble `driver/snltcp_asm` to a flat binary. Transfer that binary and
   `tools/install_bas` before disabling the old drivers. Keep the assembled
   driver separate from the standalone probe and benchmark binaries.
2. Boot with the original SNL and TCP drivers disabled; start the new host
   daemon as described in `LINK_PROBE.md`.
3. Load and RUN `tools/install_bas`, supplying the assembled driver filename.
   It reserves resident memory and CALLs the entry. Expect the banner, result
   0, flags 15, stage 8, and a resolved nonzero even serial CDB.
4. Run `CALL p` again. Expect the same banner and unchanged serial ID/CDB.
5. From the BASIC command line, run these separately:

```basic
OPEN_IN #3,SNL1_probe
OPEN #3,"TCP_localhost:80"
```

Each is expected to report **not implemented**. Then enter `GO TO 100` to
inspect the counters. SNL and TCP counts should each have increased by one,
flags should remain 15, and the serial ID should be unchanged. A not-found
error or an unchanged matching counter means registration/dispatch needs work.
No host file or TCP connection is created by these OPEN attempts.

To test removal with the same `p` still intact:

```basic
u=p+40
CALL u
PRINT PEEK(p+20),PEEK_L(p+12),PEEK_L(p+16)
```

Expected: all zero. `CALL p` can then reinstall, running a new RESET/HELLO.
The removal routine is suitable only for this no-successful-channels milestone;
channel accounting must be implemented before exposing real application handles.
RESERVED memory is not returned to BASIC on removal. Never LBYTES another image
over the registered allocation. Reuse CALL/removal entries or reboot.

## Failure handling and diagnostics

The loader may stop at CALL on an error; `GO TO 100` prints diagnostics afterward.
Installation rolls back completed registrations in reverse order, then closes
the job-zero serial channel. It preserves the original installation error.
If unlink or close fails, remaining resources and their flags are retained:
retry removal at entry+40 before installing again. The resident image must stay
allocated while any registration points at it. A failed handshake may have
already reset host state; restart the daemon before retrying that exchange.

The fixed result block is relative to the loaded entry address `p`:

| Offset | Size | Meaning |
| ---: | ---: | --- |
| 4 | long | Magic SNT1 |
| 8 | long | Last install/remove result, signed QDOS code |
| 12 | long | Job-zero serial channel ID |
| 16 | long | Permanent serial CDB pointer |
| 20 | byte | Resource flags: 1 port, 2 SNL linked, 4 TCP linked, 8 ready |
| 21 | byte | TAS guard (normally zero outside calls) |
| 22 | byte | Last install stage |
| 24 | 8 bytes | Host epoch |
| 32 | long | SNL OPEN attempts that acquired the guard |
| 36 | long | TCP OPEN attempts that acquired the guard |
| 40 | code | JMP to removal routine; CALL this address, not its contents |

Stages: 1 platform, 2 namespace scan, 3 serial open, 4 serial CDB resolution,
5 handshake, 6 SNL link, 7 TCP link, 8 ready. After removal, the stage retains
its prior value; flags are authoritative for current ownership. `cleanerr` in
the assembly listing records a separate cleanup error if any.

Source-level tests execute the actual installer and guarded callback wrappers
with simulated QDOS traps, a stubbed handshake, and injected failures. They
check rollback, retry, duplicate installation, resource ownership, register and
stack restoration, unrelated-name handling, banner text, and result offsets.
They do not validate machine instruction encoding, interrupt timing, or the
SMSQ/E implementation of registration/removal. QL assembly and the above hardware
test are required before calling the installer validated.

## Recorded hardware installation result

The user reported PASS for version 0.1.0: result 0, flags 15, stage 8,
serial ID 655363, and CDB displayed by BASIC as 1.054688E6. Both OPEN
counters were zero before device OPEN tests. The displayed CDB is rounded
scientific notation; no exact pointer value is inferred from it.

This confirms installation and the pre-registration RESET/HELLO handshake.
The subsequent SNL OPEN returned not implemented normally. TCP OPEN crashed;
neither TCP dispatch/return nor repeat installation/removal is validated.

## Version 0.1.1 removal hardware result

The user reported PASS after CALLing entry+40: flags, serial channel ID, and
serial CDB diagnostics were all zero. This is the expected result after both
registrations are removed and the serial channel is closed. The allocation
remains reserved in RESPR. Reinstallation of the same image also passed: after removal, CALL p followed
by GO TO 100 returned result 0, flags 15, stage 8, a nonzero displayed serial
CDB, SNL OPEN count 0, and TCP OPEN count 1. No exact CDB address was reported.
Diagnostic OPEN counters persist across removal/reinstallation of the same
image; the TCP count is from the earlier OPEN test, not a new connection.

## Version 0.1.1 redundant-install hardware result

The user reported PASS for another CALL p while the image was already
installed, followed by GO TO 100. This was the check for unchanged serial
ID/CDB and unchanged OPEN attempt counts. No new numeric values were supplied.

The planned installer lifecycle checks have now passed: initial installation,
the simplified guarded TCP OPEN returning not implemented, removal, same-image
reinstallation after removal, and redundant installation. The earlier SNL OPEN
returned not implemented on 0.1.0; rechecking SNL on 0.1.1 remains useful before
implementing file operations. Application I/O and resident direct serial
dispatch are not implemented or hardware validated. The original 0.1.0 TCP
freeze remains unexplained.
