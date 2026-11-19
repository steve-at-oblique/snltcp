# Measure CRC CPU cost on the QL

The current benchmark compares three encoding passes into RAM: no CRC,
the original bitwise CRC, and a 256-word lookup-table CRC. The shared wire
protocol remains unchanged while we measure. No serial port is opened and
no driver is installed.

## Run the updated benchmark

1. Reassemble `tools/crcbench_asm` with Talent/Quanta 2.02 to a flat binary,
   entry at offset zero. Do not add an executable loader wrapper.
2. Load the updated `tools/crcbench_bas`, RUN, and supply the new binary filename.
   Use both updated files together: the result block has three new words.
3. The default is now **8192 frames per phase**. The no-CRC and bitwise phases
   should take roughly the 11 and 44 seconds previously measured; the table
   phase adds more time. Record all three timings and validation values.

A RUN reserves a small resident block using RESPR; it does not free that block.
To repeat without another allocation, with `p` intact, use `CALL p` and then
`GO TO 90`. To change the count, first use `POKE_W p+14,1024` (shorter) or
`POKE_W p+14,16384` (longer). Use 1–32767 frames; zero is not valid.

All phases process the same eight-byte v2 header and 512-byte payload containing
00–FF twice. Each CRC phase computes the same CRC, then escapes/appends its two
bytes. The table adds 512 bytes of constant data; its address is loaded outside
its timed loop. The table routine preserves the input byte for escaping.

| Validation | Expected |
| --- | ---: |
| Bitwise final CRC, decimal | 12442 |
| Table final CRC, decimal | 12442 |
| No-CRC encoded frame size | 526 bytes |
| Bitwise encoded frame size | 528 bytes |
| Table encoded frame size | 528 bytes |

If any validation value differs, disregard timings. Python tests validate the
emitted assembly table and update formula against `binascii.crc_hqx`, including
1000 varied payloads/initial CRC values. This does not replace assembly and QL
execution: the table-based assembly has not yet been hardware validated.

## Timer and interpretation

Timing uses MT.RCLCK wall-clock seconds, with one-second resolution. Aim for at
least 10 seconds per phase. Each result is a word, so each phase must finish
within 65536 seconds. Milliseconds/frame = seconds * 1000 / frame count.
The fixed order is no CRC, bitwise CRC, then table CRC; repeat runs to check
background-job and clock-quantization effects.

This is an encoding CPU benchmark. Serial calls, USB buffering, receive CRC
checking/decoding, filesystem operations, and host response latency are absent.
No-CRC frames are a timing model; the current host still requires CRC for all
services. The table method changes calculation only, not the CRC or wire format.

## Result block

The entry uses BRA.S plus NOP to keep the block at entry+4. The routine returns
D0=0 for a successful SuperBASIC CALL.

| Offset | Unsigned word |
| ---: | --- |
| 4 | No-CRC elapsed seconds |
| 6 | Bitwise CRC elapsed seconds |
| 8 | Bitwise final CRC |
| 10 | No-CRC frame size |
| 12 | Bitwise frame size |
| 14 | Frame count (default 8192) |
| 16 | Table CRC elapsed seconds |
| 18 | Table final CRC |
| 20 | Table frame size |

## Recorded QIMSI results

QIMSI Gold USB variant, SMSQ/E 3.43, 40 MHz FPGA 68000:

| Frames per phase | No CRC | Bitwise CRC |
| ---: | ---: | ---: |
| 1024 | 2 seconds | 5 seconds |
| 8192 | 11 seconds | 44 seconds |

Three-phase benchmark runs, 8192 frames each:

| Run | No CRC | Bitwise CRC | Table CRC |
| ---: | ---: | ---: | ---: |
| 1 | 12 seconds | 43 seconds | 23 seconds |
| 2 | 11 seconds | 44 seconds | 23 seconds |

Both methods returned CRC 12442, with encoded sizes 526/528/528, in both runs.
Table CRC added 11–12 seconds versus the no-CRC baseline (1.34–1.46 ms/frame)
and reduced the added CRC cost by about 64%. The project decision is to use
table CRC wherever CRC is enabled. Per-service CRC policy is still separate;
the current v2 host and new link probe require CRC on every frame.

Both runs returned CRC 12442 and frame sizes 526/528. The longer run measured
about 4.03 ms/frame added encoding cost for the bitwise method.

Earlier benchmark defects were corrected: Talent/Quanta rejected BRA.W; the
first return path failed to set D0=0; and SV.POLLM at $30 was incorrectly used
as elapsed time. It counts missed polling interrupts, not monotonic elapsed
frames, and returned zero timings on this setup. Those zero timings are invalid.

## Per-service CRC option

It is possible to define CRC-free file-service frames and CRC-required socket
frames, using service identity to determine the trailer length. Both endpoints
must implement the same rule; it cannot be switched unilaterally. CRC-free SNL
would retain delimiter, escape, version, and length checks but lose CRC detection
of corrupted payloads and headers. TCP's network checksum does not protect the
serial segment between the QL and host.

Because the service byte itself could be corrupted, a decoder must not silently
fall back from failed CRC validation to accepting a CRC-free packet. Any policy
needs an explicit protocol revision and tests for service-byte corruption and
trailer-length validation. Link/control CRC policy also needs to be defined.
No such protocol change is made by this benchmark update.
