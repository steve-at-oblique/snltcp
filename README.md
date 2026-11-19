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

There is no combined QL driver binary yet. Neither original standalone driver
can connect to this new daemon. Assembly implementation and hardware validation
are next; see [the integration sequence](docs/INTEGRATION.md).

The first QL-side [shared link probe](docs/LINK_PROBE.md) passed on QIMSI Gold
USB / SMSQ/E 3.43 with the 40 MHz FPGA 68000. It uses table CRC to verify
RESET/HELLO and the daemon epoch over SER2IDR; it does not install device
registrations. Resident driver implementation is next.

## Run the host

The new `host/` package runs independently of the ignored `components/` references.
Use Python 3.10 or newer. Serial mode also requires pyserial:

```sh
python3 -m pip install -r host/requirements.txt
python3 -m host --port /dev/ttyACM0 --drive 1=/path/to/ql/files
```

Repeat `--drive N=PATH` to map additional drives. Directories must already exist.
QIMSI USB defaults: 8N2, RTS/CTS off, XON/XOFF off. UART profiles can use
`--baud 9600 --rtscts` as appropriate for the cable. Only this daemon may own
the serial port. No QL hardware validation is claimed yet.

For binary framed stdin/stdout development without pyserial:

```sh
python3 -m host --stdio --drive 1=/path/to/ql/files
```

This harness accepts wire frames, not text or JSON. Test the shared host with:

```sh
python3 -m unittest discover -s tests -v
```

The integration tests need permission to bind a local loopback TCP socket.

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
