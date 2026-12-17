# M3DS LAN protocol 1.0

MCP runs over stdio on the PC. The console speaks the smaller binary protocol here. The reference implementations are [protocol.py](../src/three_ds_mcp/protocol.py), [m3.h](../console/common/m3.h) and [core.c](../console/common/core.c). Integers are unsigned little-endian unless marked signed. Layouts use Python struct notation with a leading `<` and no implicit padding. IDs are binary u64 on the wire, represented by sixteen hexadecimal digits in user interfaces.

## Discovery and pairing

- Use IPv4 UDP and TCP on port 17483. A simulator can select a different port. One operator session occupies the service at a time. Discovery can be unavailable while the service is busy.
- Optional UDP broadcast or directed probe is `M3F?\x01\x00` plus 16 random bytes. A matching `M3F!\x01\x00` echoes those bytes. There is no other information in a reply. The address is a hint. Authenticate before trusting anything.
- The PC broadcasts once and collects private addresses until the deadline. For a specific IP it accepts only the requested address and port, returns on the first matching response, and retries once halfway through the same timeout using the original challenge. Only discovery packets are retried. A missing UDP echo does not rule out a working TCP connection.
- The user creates or displays a role key in the physical manager. The PC accepts the 32 hex digits privately and saves a profile only after authentication. An all-zero key disables a role. The key is 16 **random bytes**, never a PIN or password. See [security](SECURITY.md).

## TCP connection

1. Server sends `M3DS\x01\x00` and a fresh 16-byte nonce. Reject any other version.
2. Client generates a fresh 16-byte nonce. The transcript T is the 22 server bytes followed by these 16 client bytes. Define K(i) as BLAKE2b with a 32-byte digest, the role key in keyed mode, and input T followed by the single byte i.
3. Client sends its nonce followed by K(0), 48 bytes in all. The server checks all four slots and closes silently on failure. K(1) protects client-to-server traffic and K(2) protects server-to-client traffic. Discard these values on close.
4. Server sends the first encrypted record. Its plaintext is byte 0 followed by `<BBHQ` containing role (observer 0, player 1, developer 2, admin 3), backend (simulator 0, Rosalina 1), maximum plaintext bytes (8192) and a bitmap of implemented opcodes. Bit k advertises opcode k. The client verifies the saved backend and role and filters commands by role. The server checks every request. A capability describes implemented code, not physical acceptance or the availability of a particular OS service.

Each record is a two-byte plaintext length (1–8192), the same number of ciphertext bytes, and the 16-byte tag from [XChaCha20-Poly1305 IETF](https://monocypher.org/manual/aead). The length bytes are associated data. Each direction has a separate counter starting at zero. The nonce is the 64-bit counter followed by 16 zero bytes. Increment per record, including the welcome and intermediate records. The first client request uses counter 0. The first regular server reply uses counter 1. End the session before wrap. Invalid framing, failed authentication or loss of synchronization requires a new handshake.

For a deterministic test vector only, use key bytes 00 through 0f, server nonce 10 through 1f and client nonce 20 through 2f, all hexadecimal. Never use this key on a console.

| Value | Hexadecimal |
| --- | --- |
| K(0) | `ce0b58f4c750c95cd196bcb787e53c07002c74a1c5fae508db30869c1cb6f809` |
| K(1) | `6304866e0aae5edf44758e030475072b4dd8b8fc290b0fe81d8f9e2c9905576b` |
| K(2) | `f35558b08a0a3a5218494b77cb9b306839bf6c67dfebb4bc31125a0549c1e2ab` |
| First PING record, including length | `010013fb342e664dc2b7d5cb735f633697da73` |

## Request and response

Send one opcode byte followed by the body. Wait for completion before issuing another request. Each data record begins with byte 1 (MORE), then 1–8191 data bytes. A terminal record is byte 0 alone (OK), or an error code followed by a u32 native result, zero when absent. Discard a partial stream on failure. The handheld can cancel a long action on incoming data or socket closure. Close the socket to cancel. There is no automatic replay or transaction recovery across a disconnect.

| Error | Meaning | Error | Meaning |
| --- | --- | --- | --- |
| 2 | INVALID | 9 | BUSY |
| 3 | DENIED | 10 | INTEGRITY |
| 4 | UNSUPPORTED | 11 | PLATFORM |
| 5 | MISSING | 12 | UNSAFE |
| 6 | CONFLICT | 13 | CANCELLED |
| 7 | IO | 14 | TOO_LARGE |
| 8 | NO_SPACE | 15 | BAD_VERSION |

Device transfer timeouts are 2 s per handshake part, 15 s waiting for a record header, 2.5 s for an incoming record body and 3 s per outgoing record. The Python client uses an 8 s base timeout, adds local tape duration and allows longer file, application and save requests. Operations with long file or save checks use a 120 s inactivity bound and a six-hour absolute cap per request. When the server advertises bit 41, the client can prefix a request with opcode 41 (PROGRESS), leaving at most 8190 bytes for the inner body. Wrapping another PROGRESS is invalid. The server dispatches the inner operation with its ordinary authorization rules. During long checking and copying loops it can emit authenticated one-byte status 16 (WORKING) at most once every two seconds. This is an intermediate liveness indication with no application bytes. It refreshes the idle timer, never the hard deadline. Without this negotiation only MORE can extend activity. I/O and OS services can block. On a timeout inspect state after reconnect, especially after installation, removal, restore or power requests.

The tables give minimum roles O, P, D and A in increasing order. Data after a layout is concatenated without another framing layer. An empty reply means just the terminal record. D32 is a raw BLAKE2b-256 digest. Z32 is 32 zero bytes. YES is the four literal bytes `YES!`. The PC computes more specific human confirmations and checks them before building guarded requests.

### State, capture and input

| Code | Role | Body | Data records |
| --- | --- | --- | --- |
| 1 PING | O | empty | empty |
| 2 STATUS | O | empty | one 32-byte status |
| 3 CAPTURE | O | empty | status, then raw RGB bytes |
| 4 INPUT | P | 1–256 pad states | empty |
| 37 SYSTEM | O | empty | `<III` packed Luma version, first 8 commit digits as u32, config format. All zero on simulator |
| 39 PACKED | O | empty | status, then losslessly encoded RGB blocks |
| 40 SIM_TRACE | P | empty | simulator only, up to 256 records of u32 time, pad, four u32 redirection words |
| 41 PROGRESS | inner role | one normal request, no nesting | optional WORKING records in addition to inner response |

- Status is `<QIIIIHBBBBH` for running application ID (0 if none), PID, active applet, wrapping millisecond clock, kernel version, battery mV if available, media, battery level, flags, model, reserved. Flag bits 0 and 1 indicate Wi-Fi and charging. A zero applet or battery field can be unknown. HOME (0x101) can coexist with an application suspended in memory. The packed Luma version has major, minor and patch in bits 24, 16 and 8. The format has major in the upper half.
- RGB is row-major, origin top left, top left-eye 400×240 followed by bottom 320×240, three bytes per pixel in R,G,B order. Require exactly 518400 decoded bytes. For PACKED each data record after status starts with tag 0 for literal complete pixels, or 1 for repeated tuples of one nonzero count byte and one RGB triple. Runs never cross record boundaries. Check the total before expanding. Use CAPTURE when the packed capability is absent.
- Pad layout `<HhhhhhhH` gives button mask, signed touch x,y (−1,−1 for no touch), Circle Pad x,y and C-stick x,y (each −1000 to 1000), duration in ms. Touch bounds are 320×240. Positive stick axes point right and up. Bits 0–14 are A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L, X, Y, ZL, ZR and HOME. Bit 15 is invalid.
- All states except the last must have positive durations. The total must be at most 15000 ms. A final zero-duration state persists until changed, disconnected or its 2500 ms lease expires. A neutral final state releases controls. Send a PING to renew a hold. The SDK also caps a hold at about 60 s and sends a neutral state at expiry. It never resumes a held state on a new session.

### Managed SD files

A path occupies the rest of a body and has no terminator. It is relative to `/3ds/3ds-mcp`, ASCII, up to 191 bytes. Slash separates 1–96 byte components. Start with a letter, digit, hyphen or underscore. Subsequent characters may also include spaces and periods. Neither can end a component. Only LIST permits the empty root. The SD is case insensitive. Budget space for temporary files.

| Code | Role | Body | Data records |
| --- | --- | --- | --- |
| 8 LIST | D | path | one per entry, `<BQ` directory flag and size followed by name |
| 9 READ | D | `<II` offset and count, path | at most count bytes up to EOF |
| 10 HASH | D | path | u64 size, D32 |
| 11 SPACE | D | empty | u64 free bytes |
| 12 PUT | D | u32 length, incoming D32, current D32 or Z32 for create, path | empty |
| 13 CHUNK | D | 1–8191 bytes | empty |
| 14 COMMIT | D | empty | empty |
| 15 ABORT | D | empty | empty |
| 16 MKDIR | D | path | empty |
| 17 MOVE | D | u8 source length, source, destination | empty |
| 18 REMOVE | D | current nonzero D32, path | empty |

PUT uses one private staging file. It checks free space and the destination, then COMMIT checks length, rereads the digest and checks the prior destination again. Existing data is moved aside during promotion. Disconnect aborts active staging. A power failure can leave `.m3-part` or `.m3-previous` requiring manual inspection. Restore is the only pathless PUT variant. It requires admin, a zero current digest, and leaves the verified staging file private to that session.

### Applications, saves and diagnostics

An installed row is `<QQHBB` for title ID, size, version, media (1 for SD), flags. Detail flags 1 and 2 mean development and adopted. The base mutation body B is `<QHH` title ID, target version, prior version, then package D32 and path. Prior is zero for install. For removal in MANAGE omit digest and path and set the target version to zero.

| Code | Role | Body | Data records |
| --- | --- | --- | --- |
| 20 TITLES | P | empty | one installed row per SD application |
| 21 LAUNCH | P | u64 title | empty |
| 22 CLOSE | P | u64 title, YES | empty |
| 23 RUN3DSX | D | path | u64 selected SD host ID, require foreground confirmation |
| 24 INSTALL, 25 UPDATE | D | B, guarded development path only | empty |
| 26 UNINSTALL | A | `<QH` development title, installed version, YES | empty |
| 28 REBOOT, 29 SHUTDOWN | A | YES | empty, request acknowledged before execution |
| 30 CRASH_LIST | D | empty | LIST entries for ARM11 dump names |
| 31 CRASH_READ | D | u64 expected user title, dump basename | validated dump bytes |
| 32 TITLE_DETAIL | P | u64 title | installed row, 16-byte product code, 20-byte save header |
| 33 ADOPT | A | `<QH` title, installed version, YES | empty |
| 34 MANAGE | A | u8 action 24, 25 or 26, YES, verified current save D32 or Z32 if absent, B | empty |
| 35 SAVE_EXPORT | A | u64 title | complete M3SV archive |
| 36 SAVE_RESTORE | A | `<QH` title, version, current D32, proposed D32, YES | empty |
| 38 CATALOG | P | u8 SMDH language 0–11 and optional u64 title | matching installed rows with optional 512-byte language block |

A SMDH block contains 64, 128 and 64 little-endian UTF-16 code units for the short description, long description and publisher. Metadata can be unavailable. These strings are untrusted. The client verifies the exact title ID separately.

M3SV v1 starts with `<4sBBHQI`, magic M3SV, version 1, flags (1 present, 2 secure, 4 uncertain), reserved zero, title ID and capacity. Each item has `<BBI` for kind (1 directory, 2 file), path byte length and file size, then relative path and file bytes. A single zero byte ends the tree. Append D32 of all bytes through that terminator. Preserve enumeration order. Limits are 1024 items, eight directory levels and 64 MiB before the digest. To restore, PUT the bytes **without** the trailing digest into the private slot, COMMIT, then SAVE_RESTORE on the same connection. Restoration walks the existing tree and checks each name, type and size before writing. See [limitations](APPLICATIONS.md).

## Extending v1

Allocate an unused bitmap bit for an optional new command. Preserve old wire meanings and reject unknown commands. Add both client and resident role checks, simulator behavior, malformed-input tests, CPU tests where appropriate and the size checks in [BUILD.md](BUILD.md). Use a new version for an incompatible handshake or framing change.
