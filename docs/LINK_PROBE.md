# Shared serial link probe

`driver/linkprobe_asm` is the first QL-side v2 implementation. It does not
register SNL/TCP devices or remain resident as an installed driver. It opens
SER2IDR once for its own job, sends a link RESET, receives and checks the reply,
then sends HELLO and verifies that the daemon epoch is unchanged. It closes
SER2IDR before reporting the result. RESET closes every file and socket in the
new daemon, so run this before starting application sessions.

The user assembled and ran the probe successfully on QIMSI Gold USB,
40 MHz FPGA 68000, SMSQ/E 3.43, reporting PASS. This validates the probe's
RESET/HELLO exchange with the new host daemon, including table CRC, framing,
reply fields, and epoch consistency. It does not yet validate file/socket
operations, resident driver registration, or sustained transfer performance.
Host-side contract tests check request
bytes, reply fields, an epoch requiring escaping, and the CRC table's identity
with the hardware-benchmarked table. They do not execute the assembly.

## Host setup

Run from the SNLTCP project directory on the host. Choose an existing directory
for SNL drive 1:

```sh
python3 -m pip install -r host/requirements.txt
python3 -m host --port /dev/ttyACM0 --drive 1=/path/to/ql/files
```

Only the new daemon should own the host port. Stop standalone SNL and TCP
daemons first. There is currently no success banner: the daemon waits for
requests. Ctrl-C stops it and releases the port and backend handles.

You can instead put the serial settings and SNL drive mappings in
`snltcp_config.json`, following `snltcp_config.example.json`. Then run
`python3 -m host --check-config` to validate without opening serial, followed
by `python3 -m host`. An explicit `--config filename.json` selects another file.

## QL setup and run

1. Transfer `driver/linkprobe_asm` and `tools/linkprobe_bas` to the QL using
   your existing workflow. Assemble the source to a flat binary, entry zero.
   Keep benchmark and probe binaries separate. No executable wrapper is needed.
2. Reboot the QL with the original SNL and TCP drivers disabled: the original
   SNL installation keeps SER2 open even after its file channels are closed.
   Have the files locally accessible on SD/RAM before disabling SNL.
3. Load `tools/linkprobe_bas` in BASIC, RUN, and supply the assembled probe
   filename. The loader reserves a small resident block; repeat with `CALL p`
   instead of RUN to avoid allocating another block each time.
4. Expected output:

```text
PASS: SNLTCP v2 RESET + HELLO, CRC and epoch verified
```

Errors identify serial open, send, receive/timeout, reply fields, epoch, or close.
For a timeout, check that the new daemon is running on the matching device.
Do not substitute the old daemon: v1 TCP and unframed SNL are incompatible.
The probe does not retry a transaction. After a failed exchange, restart the
host daemon before trying again to clear uncertain state and queued output.

## Implementation boundary

Both encoder and decoder use the 512-byte CRC lookup table. The send path
escapes a bounded frame into a 1062-byte buffer and block-writes it, accounting
for successful short writes. Any I/O error or zero-progress write aborts the
exchange. It never resends a complete request after a timeout.

Receive uses a bounded 530-byte unescaped buffer. It rejects invalid escape
sequences, oversize data, wrong version/length, and nonzero CRC remainder.
CRC is checked over the complete received frame once its delimiter arrives.
The whole receive operation has a ten-second wall-clock deadline with short
individual byte-read timeouts. The probe then validates service, reply operation,
sequence, status, payload limit, and the eight-byte epoch. The wall-clock deadline
uses MT.RCLCK, not SV.POLLM. No integer reads are made at the odd sequence offset.

The ordinary TRAP #3 serial calls here run from a BASIC diagnostic. An installed
device driver must use a suitable direct serial-dispatch path instead of nesting
the I/O manager. These routines are the framing foundation, not a claim that
the probe's serial-call wrapper is ready for resident driver context. The
combined installer still needs job-zero serial ownership, both registrations,
guarded shared transport access and stack handling, and install-failure cleanup.
