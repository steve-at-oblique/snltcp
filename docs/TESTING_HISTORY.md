# SNLTCP testing and development history

## First milestone

On QIMSI Gold with SMSQ/E, install one resident binary exposing both
`SNLn_` and `TCP_`. One host daemon owns the host serial port. Copy a file
through SNL, use TCP from QLBrowse or QLTerm, and copy another file through
SNL without restarting the QL or swapping daemons.

Only one serial transaction is in flight at a time. Concurrent file copying
and browsing are outside this first milestone. Preserve SNL's existing guards.
TCP reset must leave SNL file handles intact.

## Starting sources

`components/snldriver/` and `components/qltcpip/` are local reference copies,
excluded from Git by `/components/` in `.gitignore`. The new combined driver
will have its own source outside `components/`; these references are not part
of the published source tree.
Make changes in this project and treat the original `snldriver` and
`qltcpip` checkouts as references.

The local reference copies came from macOS checkouts. The manifest
records their Git revisions and SHA-256 hashes of the actual copied files,
including any working-tree changes present at copy time. Each component retains
its license and notices. No user drive contents, private configurations, Git
metadata, caches, or prebuilt binaries were imported.

The component READMEs describe the original standalone projects. Their commands
must be run from the relevant copied component directory. Their serial daemons
still require exclusive port ownership and must not be run together.

## Current status

The new host dispatcher and daemon implement the [shared v2 protocol](WIRE.md)
with CRC framing, separate file/socket services and resets, and 512-byte data
chunks. Host integration tests cover file → TCP → file, reset isolation, binary
data, metadata, EOF, corrupt frames, short serial writes, and cleanup.

The combined QL driver implements SNL file operations and TCP networking.
Use the combined daemon. See [the integration sequence](INTEGRATION.md).

The first QL-side [shared link probe](LINK_PROBE.md) passed on QIMSI Gold
USB / SMSQ/E 3.43 with the 40 MHz FPGA 68000. It uses table CRC to verify
RESET/HELLO and the daemon epoch over SER2IDR; it does not install device
registrations.

The [resident installer](RESIDENT_INSTALLER.md) passed initial installation
on QIMSI: result 0, flags 15, stage 8. SNL OPEN returned not implemented as
intended, but TCP OPEN crashed version 0.1.0. Further OPEN testing of that build
is suspended. Version 0.1.1's simplified guarded TCP callback passed its hardware
OPEN test, returning not implemented and incrementing its counter. The original
crash cause remains unconfirmed. Removal also passed with flags, serial ID
and CDB all zero. Reinstallation
of the same image after removal passed with result 0, flags 15 and stage 8.
A redundant CALL while already installed also passed, leaving the serial
identity and OPEN counters unchanged. Version 0.1.2 passed repeated resident HELLO calls on
QIMSI Gold using direct serial dispatch over the same installed channel.

Version 0.1.3 adds read-only SNL file operations over the resident transport.
The assembled driver passed the local 68000 audit against the Python daemon.
For the QIMSI smoke test, put a file named `test_txt` containing an uppercase
`A` in drive 1. Assemble `driver/snltcp_asm` under a fresh filename, install it
with `tools/install_bas`, and confirm the 0.1.3 driver banner. Enter:

```basic
OPEN_IN #3,"SNL1_test_txt"
BGET #3,b
PRINT b
CLOSE #3
```

The QIMSI smoke test passed with the expected first byte, 65. This milestone supports pending, byte input,
string input and close. Version 0.1.4 adds read-only directory snapshots, medium information, file
header reads, and bulk LOAD. Its medium-info call requires the matching 0.1.4
daemon. On QIMSI, test with `DIR SNL1_`, then try
`COPY SNL1_test_txt TO RAM1_test_txt` using an unused RAM filename. Check
the copied contents and use a known executable to verify header preservation.
These paths passed the 68000 emulator audit. On QIMSI, `DIR` worked on multiple
drives, `qlls` worked, and Talent/Quanta loaded into memory from `SNL6_`.
Copying a file from `SNL6_` to `WIN1_` also passed on QIMSI.

Version 0.1.5 adds copying to a new SNL file, including block writes, QDOS
header attributes, and flush. The 0.1.4 daemon already supports these requests.
`COPY WIN1_error_txt TO SNL6_error_txt` passed on QIMSI.
The assembled driver passed emulator checks for binary data and header
round trips.

Version 0.1.6 adds SNL overwrite mode using the existing 0.1.4 daemon.
On QIMSI, try `COPY_O WIN1_error_txt TO SNL6_error_txt` with a disposable
existing destination. A shorter source should replace the entire old file.
On QIMSI, copying a smaller file over the first file succeeded and the
reported byte count matched the smaller file.

Version 0.1.7 adds `DELETE` and same-drive `RENAME`. Use the 0.1.7
daemon for rename. Rename uses an exclusive existing-file channel and rejects
cross-drive names and occupied destinations. The exclusive open is available
for reading and renaming. Writes still use new or overwrite mode.

After installing on QIMSI, try these commands with an existing disposable
source and an unused destination:

```basic
RENAME SNL6_test_old TO SNL6_test_new
DELETE SNL6_test_new
```

Version 0.1.8 adds line input for text BASIC programs, including
`LOAD SNL6_BOOT`. It uses the existing READ request. The driver includes
the line feed in a complete line, reports buffer full if the line needs
another buffer, and preserves the position for the next read.

On QIMSI, `LOAD` followed by `LIST`, `DELETE`, and same-drive `RENAME` all
passed.

Version 0.1.9 reuses the decoded reply buffer as a 512-byte read cache.
Byte, line, and block input consume the same cached data until another reply
reuses the buffer. The emulator verified that the mixed line and byte test
uses a single READ request. The QIMSI monitor-load and assembly workflow took
3.23 and 3.21 seconds with 0.1.9, compared with 11.08 seconds with 0.1.8 and
1.77 seconds with standalone SNL. This measures the full workflow.

Version 0.1.10 receives serial frames in batches of up to 128 bytes and
retains three fixed 512-byte file read caches. Each slot follows a file
handle across interleaved reads. A fourth file can reuse an occupied slot.
The 0.1.7 daemon works with this driver. On QIMSI, the same monitor-load and
assembly workflow passed in approximately 1.96 and 1.88 seconds, measured
with a handheld stopwatch. Program opens and assembly also felt faster in use.

Version 0.1.11 adds `MAKE_DIR`, reading and writing existing files through
exclusive `OPEN`, and QDOS file dates, versions, and extended medium
information. Run `tools/snl_directory_input_bas` and
`tools/snl_metadata_bas` on QIMSI with disposable names. These checks are
adapted from the standalone SNL test programs. Both passed on QIMSI. Use the matching 0.1.11
daemon for the new metadata and directory requests.

Version 1.0.0 implements Milestone 1. Install the driver before or after
starting the daemon. An SNL or TCP command negotiates a session when needed.
After a daemon restart, close old channels and open new ones. Once the driver
detects a lost session, old handles fail with transmit error (-13). File reads
already in the local cache may finish before a restart is detected on the wire.

Driver 1.0.1 shortens the SNL reply timeout to about three seconds. If the
daemon stops, a `DIR` that cannot get a reply returns transmit error (-13).
Restart the daemon and retry `DIR` to establish a fresh session. The 1.0.0
daemon also supports driver 1.0.1.

On QIMSI, install with the daemon stopped, try
`DIR SNL1_`, start the daemon, then retry without reinstalling. With a disposable
file, check `TRUNCATE #3\2` on an exclusive channel, append a byte, and confirm
the new length and contents. For the integration check, copy a file through SNL,
load a page with QLBrowse, close its TCP session, and run `DIR SNL1_` again.
Milestone 1 passed on QIMSI.

### Milestone 2

Driver 1.1.0 keeps up to four `TCP_` channels open alongside SNL channels.
Each socket has its own 128-byte read-ahead buffer, host handle and session
epoch. SNL and TCP operations take turns on the serial link, with one
request in flight. The driver retains trailing bytes from each serial read
and matches replies by service, operation and sequence.

The 68000 binary audit covers four sockets, interleaved TCP reads and SNL
writes, and daemon restart recovery. On QIMSI, a large SNL file copy ran
while QLTerm exchanged text with a host netcat listener and QLBrowser
loaded HTTPS pages. An earlier test copied an 836 KB file from `SNL1_` to
`SNL2_` while QLBrowser loaded pages.

### Stock 128K QL

Driver 1.1.1 adds the stock QDOS `SER2H` path. On a stock 128K QL, QLTerm
3.00b3 connected to Telehack. With the session still open, Ctrl+C switched
to SuperBASIC and `DIR SNL4_` succeeded. After switching back, Telehack
answered `help` on the same connection. The test ran without Toolkit II.

### SNL throughput on QIMSI Gold / SMSQ/E

User-reported timings for 20 × 256 KiB (5 MiB) in each direction.

| Driver | Write seconds | Write KiB/s | Read seconds | Read KiB/s |
| --- | ---: | ---: | ---: | ---: |
| Standalone SNL 2.41 | 39 | 131.28 | 60 | 85.33 |
| SNLTCP 1.1.3 | 73 | 70.14 | 103 | 49.71 |
| SNLTCP 1.1.4 candidate | 53 | 96.60 | 87 | 58.85 |
| SNLTCP 1.1.5 candidate | 42 | 121.90 | 64 | 80.00 |

The 1.1.3 run repeated at 73 seconds write and 103 seconds read after updating
the daemon to batch serial reads. The 1.1.4 candidate uses
[storage frames without CRC](WIRE.md#frames). Compared with that 1.1.3 rerun,
write throughput rose 37.7% and read throughput rose 18.4%. The candidate
still took 14 seconds longer to write and 27 seconds longer to read than
standalone SNL 2.41.

The 1.1.5 candidate transfers counted raw storage payloads and receives file
read data directly into the cache. Compared with 1.1.4, write throughput rose
26.2% and read throughput rose 35.9%. The remaining gap to standalone SNL 2.41
was 3 seconds for writes and 4 seconds for reads.

## Host test tools

For binary framed stdin/stdout development without pyserial:

```sh
python3 snltcp_serial --stdio --drive 1=/path/to/ql/files
```

This harness accepts wire frames, not text or JSON. Test the shared host with:

```sh
python3 -m unittest discover -s tests -v
```

The integration tests need permission to bind a local loopback TCP socket.

## CRC performance measurement

Before fixing the QL transport implementation, measure the reference CRC's CPU
cost using [the QIMSI benchmark](CRC_BENCHMARK.md). Assembly and BASIC
sources are in `tools/`; they have not yet been assembled or run on hardware.

## Baseline checks

The following historical baseline checks require the local ignored references;
they do not test the new shared dispatcher. Run them from their directories:

```sh
cd components/snldriver
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

```sh
cd components/qltcpip
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

QL assembly and hardware verification require the Talent/Quanta assembler and
actual QL environment. Passing host tests does not establish hardware readiness.

SNLTCP's Python dependencies are listed in [`host/requirements.txt`](../host/requirements.txt).
