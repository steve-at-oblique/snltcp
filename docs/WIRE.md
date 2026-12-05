# SNLTCP wire protocol

## Frames

Every frame begins and ends with `7E`. Throughout the body, `7E` becomes
`7D 5E` and `7D` becomes `7D 5D`. Other escaped values are invalid. The fields
appear in this order before escaping.

| Field | Bytes | Meaning |
| --- | ---: | --- |
| Version | 1 | 2 for CRC-protected frames, 3 for escaped storage, 4 for raw storage |
| Service | 1 | Version 2 uses 0 link, 1 legacy files, 2 sockets. Version 3 uses A1 files. Version 4 uses A2 files. |
| Operation | 1 | Request 00–7F; reply is request operation OR 80 |
| Sequence | 2 | Unsigned request identifier, echoed by reply |
| Status | 1 | Request must be zero; reply status below |
| Payload length | 2 | 0–520 bytes |
| Payload | length | Operation-specific binary data |
| CRC | 2 for version 2 | CRC-16/CCITT, polynomial 1021, initial FFFF, no final XOR |

All multibyte integers, including CRC, are big endian. CRC covers the unescaped
header and payload, excludes delimiters and CRC itself. Appending the CRC yields
a zero CRC remainder. The largest body is 530 bytes before escaping, with a
1062-byte maximum frame buffer including delimiters.

The 1.1.4 resident sends all file requests with the `03 A1` header and expects
the same header on the reply. Those frames end immediately after the declared
payload. Length, escaping, service, operation and sequence checks still apply.
This format requires the updated daemon. The daemon also accepts `02 01` file
requests from earlier drivers and replies with a version 2 CRC frame.

The 1.1.5 resident uses `04 A2` for file requests and replies. The opening
and closing `7E` delimiters surround only the escaped eight-byte header.
Exactly the declared number of raw payload bytes follow the closing header
delimiter. There is no payload terminator or CRC. A zero-length payload ends
at the closing header delimiter. The next packet starts with a new delimiter.
TCP and link control continue to use version 2 framing.

The physical serial daemon drops an incomplete raw payload after a half-second
read returns no bytes. It keeps partial escaped frames across idle gaps.
The resident receives matching file READ payloads into an unpublished cache
slot and publishes the slot only after the full reply passes its length and
status checks.

Frames with a failed CRC, incorrect length, unknown version, or invalid escape
are ignored. The next delimiter starts recovery. Reply frames and nonzero-status requests
received by the host are ignored. A valid request with an unknown service or
malformed operation receives BAD_REQUEST. No unsolicited data is sent.

## Transaction and recovery rules

The QL sends exactly one request and waits for its matching service, operation,
and sequence reply before sending another. The resident driver skips
nonmatching frames while waiting and retains unread bytes from a serial
read for the next transaction. Sequence wraps modulo 65536 and is used for
correlation. The host does **not** deduplicate or replay cached replies.
Do not automatically retry a request after timeout: OPEN, WRITE, DELETE and
other mutations may already have happened. A timeout leaves the link uncertain.
Stop issuing operations, discard stale serial input, re-establish the physical
link if necessary, then send link RESET and invalidate all QL file/socket handles.
Do not send RESET into the middle of an exchange still being processed.

HELLO reports the daemon/session epoch and maximum payload. A new daemon or
link RESET changes the epoch. QL handles from a different epoch are invalid,
even if their numerical values happen to match new handles. HELLO alone does
not recover an uncertain exchange. The epoch is not carried on every operation;
the QL driver must enforce session invalidation. It sends link RESET before
the first file or socket operation and when renegotiating a lost session.

No numeric timeout has been hardware-qualified. Serial disconnect, stream EOF,
or output failure triggers backend cleanup. DNS resolution and
socket connect may block the one outstanding transaction (connect timeout is
10 seconds, but system DNS may exceed it). Normal socket READ/WRITE poll without
waiting. There is no scheduling for simultaneous applications in this milestone.

## Reply status

| Value | Meaning | Payload |
| ---: | --- | --- |
| 0 | OK | Operation result |
| 1 | PENDING (socket polling only) | Empty READ or two-byte zero WRITE count |
| 2 | EOF | File short-read data, or empty socket data |
| 3 | BAD_REQUEST | Empty |
| 4 | IO_ERROR (socket/host error) | Empty |
| 5 | QDOS_ERROR | One signed 8-bit QDOS error |
| 6 | SESSION_REQUIRED | Empty |

File reads returning fewer bytes than requested return EOF **with those bytes**.
An exact-length read at the end returns OK; a later read returns empty EOF.
File errors such as not-found, invalid channel, and read-only retain QDOS codes.
Unknown socket handles return BAD_REQUEST.

## Link service (0)

| Op | Name | Request | OK reply |
| ---: | --- | --- | --- |
| 0 | HELLO | Empty | Eight opaque epoch bytes, u16 maximum payload (520) |
| 1 | RESET | Empty | New epoch and maximum payload, as HELLO |

RESET closes all file and socket handles. HELLO changes no state.

The serial daemon starts with no session. It answers application requests
received before RESET with status 6 and an empty body (SESSION_REQUIRED).
It performs no file or socket operation for that response. The driver can
then negotiate a new epoch and retry a fresh OPEN once. Handle operations
from the earlier epoch fail with QDOS -13. A timed-out application request
is never replayed because the daemon may already have executed it.

## File service (1)

`handle` and `offset` are u32. Counts are u16. Names are raw QDOS ASCII bytes;
their length is u8. Existing SNL name validation, case matching, underscore
directory mapping, emulator headers, and `.snl_headers` sidecars are retained.
Drive numbers are 1–8, configured explicitly on the host. At most 16 file handles
are open. File offsets and lengths are limited to 7FFFFFFF.

| Op | Name | Request | OK reply |
| ---: | --- | --- | --- |
| 0 | RESET | Empty | Empty; closes files only |
| 1 | OPEN | u8 drive, u8 mode, u8 name length, name | u32 handle, u32 size |
| 2 | READ | handle, offset, u16 count (1–512) | Up to count bytes; see EOF |
| 3 | WRITE | handle, offset, 0–512 data bytes | u16 actual count |
| 4 | CLOSE | handle | Empty |
| 5 | GET_HEADER | handle | 64-byte QDOS header |
| 6 | SET_HEADER | handle, 14 header bytes | Empty |
| 7 | FLUSH | handle | Empty |
| 8 | DELETE | u8 drive, u8 name length, name | Empty |
| 9 | MEDIUM_INFO | handle | u16 free sectors, u16 total sectors, 10-byte space-padded label |
| 10 | RENAME | handle, full ASCII SNLn_qualified destination (6–41 bytes) | Empty |
| 11 | MAKE_DIRECTORY | handle, u32 key (0) | u32 directory stream size |
| 12 | FILE_DATE | handle, u32 value, u8 date selector (0 update, 2 backup) | u32 date |
| 13 | FILE_VERSION | handle, u32 value | u32 version |
| 14 | EXTENDED_INFO | handle, u32 key (0) | 64-byte QDOS extended medium info |
| 15 | TRUNCATE | handle, u32 offset | Empty |

Modes: 0 existing exclusive update, 1 existing shared read, 2 create new,
3 overwrite/create, 4 directory snapshot. Empty name is allowed for directory
root opens. SET_HEADER follows SNL semantics: attributes at header bytes 4–13
are applied; length is computed from actual data. Short writes acknowledge only
the actual count; the driver advances by that count. Large transfers must be
split into 512-byte chunks. Use FFFFFFFF to query file dates and versions.

## Socket service (2)

At most four sockets. An OPEN at capacity returns QDOS_ERROR (-3).
Channel identifiers are u32, independent of file handles.
Raw TCP is binary transparent; no Telnet transformation is performed.

| Op | Name | Request | OK reply |
| ---: | --- | --- | --- |
| 0 | RESET | Empty | Empty; closes sockets only |
| 1 | OPEN | u16 port (1–65535), ASCII host (1–255 bytes, no NUL) | u32 channel |
| 2 | READ | u32 channel, u16 count (1–512) | Up to count bytes |
| 3 | WRITE | u32 channel, 0–512 data bytes | u16 actual count |
| 4 | CLOSE | u32 channel | Empty |

READ returns PENDING if no data is ready, EOF on orderly peer closure.
WRITE can accept fewer bytes than supplied; advance by the returned count and
send the remainder in a new transaction. PENDING means no bytes were sent.
TCP RESET never closes files or changes the link epoch. File RESET likewise
leaves sockets and the link epoch alone.
