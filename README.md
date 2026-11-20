# SNLTCP

Combined SNL file access and TCP networking over one serial cable.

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
All development belongs in this project. Do not modify either original project:

- `/path/to/checkouts/snldriver`
- `/path/to/checkouts/qltcpip`

The supplied Linux paths identify the corresponding projects on that machine.
The copies here were taken from the available macOS checkouts. The manifest
records their Git revisions and SHA-256 hashes of the actual copied files,
including any working-tree changes present at copy time. Each component retains
its license and notices. No user drive contents, private configurations, Git
metadata, caches, or prebuilt binaries were imported.

The component READMEs describe the original standalone projects. Their commands
must be run from the relevant copied component directory. Their serial daemons
still require exclusive port ownership and must not be run together.

## Current status

The new host dispatcher and daemon implement the [shared v2 protocol](docs/WIRE.md)
with CRC framing, separate file/socket services and resets, and 512-byte data
chunks. Host integration tests cover file → TCP → file, reset isolation, binary
data, metadata, EOF, corrupt frames, short serial writes, and cleanup.

The combined QL driver implements SNL file operations and TCP networking.
Use the combined daemon. See [the integration sequence](docs/INTEGRATION.md).

The first QL-side [shared link probe](docs/LINK_PROBE.md) passed on QIMSI Gold
USB / SMSQ/E 3.43 with the 40 MHz FPGA 68000. It uses table CRC to verify
RESET/HELLO and the daemon epoch over SER2IDR; it does not install device
registrations.

The [resident installer](docs/RESIDENT_INSTALLER.md) passed initial installation
on QIMSI: result 0, flags 15, stage 8. SNL OPEN returned not implemented as
intended, but TCP OPEN crashed version 0.1.0. Further OPEN testing of that build
is suspended. Version 0.1.1's simplified guarded TCP callback passed its hardware
OPEN test, returning not implemented and incrementing its counter. The original
crash cause remains unconfirmed. Removal also passed with flags, serial ID
and CDB all zero. Reinstallation
of the same image after removal passed with result 0, flags 15 and stage 8.
A redundant CALL while already installed also passed, leaving the serial
identity and OPEN counters unchanged. The next step is resident direct serial
dispatch and application operations. Version 0.1.2 now adds a guarded resident
HELLO test using direct serial dispatch; its source tests and cross-assembled
68000 emulator checks pass. The first QIMSI resident HELLO also passed with
result 0 and successes 1. A second call passed with successes 2, link blocked 0,
flags 15 and unchanged serial ID/CDB; see
[the resident HELLO instructions](docs/RESIDENT_HELLO.md).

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

## Run the host

The new `host/` package runs independently of the ignored `components/` references.
Use Python 3.10 or newer. Serial mode also requires pyserial:

```sh
python3 -m pip install -r host/requirements.txt
cp snltcp_config.example.json snltcp_config.json
```

Edit `snltcp_config.json` with your serial port and SNL drive directories:

```json
{
  "serial_port": "/dev/ttyACM0",
  "baud_rate": 9600,
  "stop_bits": 2,
  "rtscts": false,
  "trace": false,
  "channel_stats": false,
  "drives": {
    "1": "/path/to/ql/files",
    "2": "/path/to/another/drive"
  }
}
```

Drive directories must already exist. Relative JSON drive paths are resolved
against the directory containing the config file. For example,
`"1": "../other-tree/drive1"` maps SNL1 to a directory in a sibling tree. The machine-local
`snltcp_config.json` and top-level `drive1/` through `drive8/` are ignored by Git;
the example config is tracked. Existing SNL/TCP serial and `drives` keys use
the same spelling. `trace` and `channel_stats` are supported boolean settings;
old reply-pacing keys are currently ignored.

Start the daemon with no command-line options:

```sh
python3 snltcp_serial
```

It reads `snltcp_config.json` in the current directory and prints:

```text
SNLTCP daemon 1.0.0  BSD 2-clause
Copyright 2026 Steve Jennen
```

For optional diagnostics:

```sh
python3 snltcp_serial --trace --channel_stats
```

Trace logs received/replied frame metadata and discarded malformed frames.
Channel statistics log file/socket OPEN/CLOSE events, active/peak counts,
rejected opens, and a shutdown summary. With diagnostics disabled, channel
snapshots are skipped. Banner and diagnostic output go to stderr so binary
stdio remains clean. These switches can also be enabled in JSON; CLI overrides
JSON. `--no-trace` and `--no-channel_stats` disable the corresponding settings.
The `--channel-stats` spelling is also accepted.

`python3 snltcp_serial --check-config` optionally validates settings without
opening the port. No diagnostic flags are required for ordinary use.
Use `--config /path/to/settings.json` to select another file. CLI flags override
JSON settings; `--drive N=PATH` replaces/adds that drive while retaining others.
CLI drive paths are relative to the current working directory. Direct CLI use
is still supported:

```sh
python3 snltcp_serial --port /dev/ttyACM0 --drive 1=/path/to/ql/files
```

QIMSI USB defaults: 8N2, RTS/CTS off, XON/XOFF off. UART profiles can use
`--baud 9600 --rtscts` as appropriate for the cable. `--no-rtscts` disables
hardware flow control; `--stop-bits` overrides that setting. Only this daemon
may own the serial port. The 0.1.1 installer lifecycle passed on QIMSI; the
original 0.1.0 freeze remains unexplained.

For binary framed stdin/stdout development without pyserial:

```sh
python3 snltcp_serial --stdio --drive 1=/path/to/ql/files
```

This harness accepts wire frames, not text or JSON. Test the shared host with:

```sh
python3 -m unittest discover -s tests -v
```

The integration tests need permission to bind a local loopback TCP socket.

## HTTPS browsing with QLBrowse

Leave `snltcp_serial` running. From the SNLTCP checkout on the same Linux
host, start the bundled QLBrowse HTTPS helper in a second terminal:

```sh
python3 tools/https_helper.py
```

The helper uses the Python standard library and listens on `127.0.0.1:8787`.
QLBrowse connects to that address through `TCP_` for HTTPS pages. Leave both
processes running, then enter an HTTPS URL on the QL. The helper source comes
from the QLBrowse project and is covered by the repository's BSD 2-Clause license.

## Assembled releases

Place the assembled combined driver in the top-level `bin/` directory for
publication to GitHub. This directory and its binaries are not ignored.

## CRC performance measurement

Before fixing the QL transport implementation, measure the reference CRC's CPU
cost using [the QIMSI benchmark](docs/CRC_BENCHMARK.md). Assembly and BASIC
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

`requirements.txt` contains the original discussion, not Python dependencies.
The TCP component contains its own Python dependency file.
