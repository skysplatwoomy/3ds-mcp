# 3ds-mcp 0.1.0

## Scope

Operate an owner's New Nintendo 3DS XL on a private LAN. Give an agent feedback at the level of displays, input and managed application state. Keep compilation on a PC. Preserve physical control, recovery and a bounded file namespace. Separate the LAN protocol from MCP so another client can use the device without running an agent framework.

The v1 target is an official SD-booted Luma release with its default native module set. An [existing DS-mode override](docs/COMPATIBILITY.md#existing-ds-mode-override) can remain in place when already enabled. The implementation is experimental. See [verification](docs/VERIFICATION.md) for tested boundaries and [hardware acceptance](docs/HARDWARE.md) for the pending device tests.

## Processes and lifecycle

| Component | Responsibility |
| --- | --- |
| Manager CIA | Inspect runtime and SD, choose one bundled replacement, safeguard existing files, manage role keys, disable, update, recover, remove and reboot. No background app trick. |
| Resident | A release-matched build of the existing Rosalina KIP. A low-priority worker serves one authenticated session, calls console services and releases input on disconnect. |
| PC library | Authenticate, negotiate, validate, stream files and images, compile input tapes, wait for visible transitions, compose deployments and collect artifacts. |
| CLI and MCP | Use a shared typed operation registry. CLI adds setup and offline inspection. MCP uses stdio and emits PNG content. |
| Simulator | Use the same C engine with loopback sockets, a temporary directory, synthetic screens, title metadata and simulated saves. |
| Optional SDK | Homebrew cooperatively publishes logs, timings, state and test results, and handles a short list of control commands. |

The worker checks the Luma ABI at entry. When enabled with at least one role, it waits for services, obtains the current address and binds. It closes on sleep, network change, a local overlay, the manager becoming current, shutdown or a physical stop. A subsequent eligible iteration reloads role keys and rebinds. The hard stop is latched until reboot. A session or a held input never survives a new authenticated connection. A [13.4 Observer trial](docs/VERIFICATION.md#physical-observer-trial) covered HOME, a homebrew title and reconnecting after wake. Network loss, held input and other titles need separate hardware tests. DS/DSi and GBA modes reload firmware and are outside this contract.

## Client contract

- `connect` returns protocol, role, backend and available low-level commands. An agent can inspect `3ds-mcp tools NAME` for a public tool's parameters and documentation. Each operation validates arguments. Unknown fields and unsupported capabilities fail. Host wrappers and device opcodes have different granularity.
- `device_status` distinguishes foreground applet from running title ID. HOME can suspend an application. `observe` returns status, BLAKE2b-128 image hashes and two RGB images, top left eye 400×240 and bottom 320×240. Wide output is sampled at logical resolution. A capture can tear. Status and pixels are successive samples. The resident negotiates lossless RGB run packing for image transfers. `screenshot` stores PNGs and `record` writes a short composite GIF with measured sample times, up to 100 samples and a requested 15 seconds.
- `press`, `hold`, `release`, `release_all`, `touch`, `swipe`, `circle_pad`, `c_stick`, `type_text` and `execute_sequence` share the scheduler. Input actions and title switches accept `observe_after` and `settle_ms` (0–15,000). An observation replaces the single action summary. `deploy` can include the observation alongside its result.
- Buttons accept a name, an array of names, or a chord like `L+A`. HOME uses system notifications. Analog axes range from −1 to +1 with positive right and up. Touch starts at (0,0) top left and ends at (319,239) bottom right. `type_text` takes a map of visible characters to [x,y] coordinates, up to 120 characters within the tape limit. It never assumes the keyboard locale or submits implicitly.
- A tape contains 1–255 high-level steps and expands to at most 255 timed pad states and a final persistent state. All are checked before execution. The maximum cumulative duration is 15,000 ms. A swipe consumes multiple states. Use explicit neutral waits between taps. A timed `state` step accepts simultaneous `buttons`, `touch`, `circle_pad` and `c_stick` arrays. Holds use the same open client. A one-shot CLI call closes its connection.
- `wait_for_change` compares the selected screen(s) with a baseline. Use `baseline_hash` to detect an already completed transition. `wait_for_stable` requires a minimum interval within a threshold relative to its first frame, resetting on movement. Delta is the larger of the selected screens' mean absolute RGB channel differences divided by 255. A stable image alone does not prove a successful launch or healthy process.
- `ping`, `firmware`, `diagnostics`, `reconnect`, `reboot` and `shutdown` expose device and connection state. A power acknowledgment confirms a request, with final effect observable separately. The server serializes operations. RPC cancellation closes the session. A timeout can leave a completed operation with a lost response. Inspect state before deciding what to retry.

## Access and state changes

| Minimum role | Additional tools |
| --- | --- |
| Observer | Device/connection state, native observations, screenshots, waits, recording, round-trip benchmark |
| Player | Input and sequences, list/info and preview of installed SD apps, launch, close and restart |
| Developer | Managed files and sync, homebrew discovery and 3DSX, CIA inspection and development deployment, cooperative debugging, telemetry, crash reports, symbolication and test artifacts |
| Admin | General CIA install/update, adoption, uninstall, saves, service update staging, reboot and shutdown |

Roles are cumulative. The device authorizes every opcode. General CIA operations use a distinct admin opcode even when invoked via the shared `install_cia`, `update_cia` and `deploy` names. Local CLI inspection of a CIA, save backup verification, symbol lookup and dump analysis need no device. A role is one random secret shared by its authorized clients. A new key revokes the old one. Use the [security guide](docs/SECURITY.md) to understand why roles do not isolate code running on a modified console.

Files are constrained to a user-selected PC workspace and the managed SD directory. Creation, verified replacement, hash-checked deletion, move without replacement and additive sync have explicit conflict semantics. [Application management](docs/APPLICATIONS.md) defines the supported CIA profile, save checks, backups and consent. [Development tools](docs/DEVELOPMENT.md) describe the SDK and independent crash parser. [Protocol v1](docs/PROTOCOL.md) specifies the binary transport.

## Non-goals and boundaries

No internet-facing service, unpaired control path, arbitrary remote shell, universal text injection, commercial content acquisition, decryption, system-title changes, NAND boot updates, arbitrary live process debugger or bypass of secure-save counters. Software backups are scoped user archives. They cannot reproduce a console. Recovery includes physical SD access. All supported releases have separate size, source, ABI, installation and rollback checks.
