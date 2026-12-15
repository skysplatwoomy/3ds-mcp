# Homebrew development and testing

Build in your project shell with your ordinary compiler and keep the exact linked ELF. Put only inputs you intend to share in the configured workspace. Use [deployment](APPLICATIONS.md#build-and-deploy) to install or stage the result. The MCP server offers no compiler command or arbitrary shell execution.

## Cooperative SDK

[3dsmcp.h](../console/sdk/3dsmcp.h) and [3dsmcp.c](../console/sdk/3dsmcp.c) are a small MIT-licensed, optional C library. Use the built `build/console/lib3dsmcp.a` and matching header with your ARM11 build, or compile the C file with the normal `__3DS__` platform define. Link before libctru. It uses the application's existing filesystem access and writes under `sdmc:/3ds/3ds-mcp/dev/<app>/`. There is no socket, remote code interpreter or key in an instrumented application.

See [the executable example](../examples/telemetry/main.c). Initialize once after normal application setup. Keep the SDK on the main thread, service APT and render even while paused. Poll at a named location once per frame and report the work you want to measure. Identifiers accept 1–32 ASCII letters, digits, underscores or hyphens.

```c
M3SDK sdk;
bool instrumented = m3sdk_init(&sdk, "sample");
while (aptMainLoop()) {
    hidScanInput();
    if (hidKeysDown() & KEY_START)
        break;
    if (!instrumented || m3sdk_poll(&sdk, "update", run_test, &counter)) {
        uint64_t start = m3sdk_now_us();
        update(&counter);
        if (instrumented)
            m3sdk_frame(&sdk, m3sdk_now_us() - start, counter);
    }
    render(counter);
    gspWaitForVBlank();
}
if (instrumented)
    m3sdk_exit(&sdk);
```

The callback has signature `int run_test(const char *name, void *context)`. Implement a bounded allowlist of local tests. Return 0 for pass, a nonzero code for failure. A missing or unknown test must fail. Avoid long synchronous tests that prevent APT or the physical exit key from being serviced. Log concise non-sensitive messages with `m3sdk_log`.

### Testing a running sample

The sample ID is `000400000f73d100`. Its SDK app name is `sample`. The separate archive demo has ID `000400000e735a00` and uses the same telemetry name. Run only one at a time and verify a new session on each launch.

```sh
3ds-mcp debug_status sample
3ds-mcp read_logs sample
3ds-mcp debug_control sample break location=update
3ds-mcp debug_status sample
3ds-mcp debug_control sample step
3ds-mcp debug_control sample resume
3ds-mcp run_test sample counter collect=true
3ds-mcp run_test sample intentional_failure
3ds-mcp performance sample duration_ms=3000
3ds-mcp benchmark samples=5 capture=true
3ds-mcp collect_artifacts app=sample name=first-run
```

- A one-shot `break` pauses at the next matching location. Check `paused` before using `step`. One step allows a single simulation update. `clear` removes a pending breakpoint. `resume` leaves pause. The app auto-resumes after roughly 15 s without a command while it is polling. This is cooperative debugging. It cannot halt arbitrary processes, examine their RAM or set machine-code breakpoints.
- A heartbeat is written about once per second and at selected state changes. The status file may remain after a crash or suspension. Look for advancing counters in the same session. `performance` checks a pair of heartbeats and reports simulation updates per second plus last and peak instrumented work duration. These metrics depend on where your application calls the SDK. They cannot establish hardware frame presentation rate or system CPU load.
- `benchmark` measures individual authenticated round trips and optionally the time to receive and decode the two native images. It includes host and connection overhead. `rgb_bytes` is decoded payload size. `transfer.image_bytes` counts image record data after optional lossless packing, excluding status, tags and transport overhead. Use one backend, build, screen scene and network configuration per comparison. Simulator numbers do not predict a handheld's Wi-Fi performance.
- The test result has an explicit `passed` boolean. In the example `counter` should pass and `intentional_failure` must report false. Receipt of a valid reply is separate from success of the test. Store artifacts under new names. A partially written folder without a finished manifest is incomplete.
- Use `make build/telemetry-test` and the [loopback development example](../examples/development.py) for a host-side session with the same C SDK. The host example uses a temporary directory and loopback simulator. It does not emulate APT or run ARM application code.

### Controller exercise

The sample draws two screens and reads normal libctru HID events. The top screen shows the button mask, touch location, Circle Pad, C-stick, typed text and seven latched checks. The lower screen has tap and drag targets and a four-key keyboard. Y clears the exercise. START exits. The exercise never uses X, the archive marker control.

For a manual check, press A+B and ZL+ZR, push the Circle Pad right and the C-stick up, tap the left target, drag continuously across the line and type M3DS. The sample requires a release between letters. A series of disconnected touches does not count as a swipe.

With explicit permission to send these inputs, start the sample **CIA** in the foreground and leave the controls alone. Close other connections. Use a Developer profile and a private workspace.

```sh
.venv/bin/python examples/controller.py --config /path/to/profile.json --workspace . --exercise
```

The [script](../examples/controller.py) checks the backend, role, foreground application, SD media, title ID, PID, product code and a live SDK response. It clears the sample counter for this exercise, sends a tape and mapped text, releases controls, queries `pad_check` and collects screenshots and logs under `3ds-artifacts/`. Keep the sample in front. Checks between operations cannot prevent a switch during a tape. The program refuses simulation, the archive demo, another title and a 3DSX host. Exit code 0 means the app reported every observation, 1 lists missing channels and 2 means setup or communication failed.

The SDK test result for `pad_check` is a mask of missing observations. Bits 0 through 6 correspond to A+B, ZL+ZR, Circle right, C-stick up, tap, swipe and exact text. The sample measures what it receives through HID. It does not verify HOME transitions, calibration outside these targets or exact timing. The [hardware checklist](HARDWARE.md#input-capture-and-recovery) covers those separately.

### SDK files

| File | Content |
| --- | --- |
| `state.json` | Protocol v1 session ID, running/paused state, location, pending breakpoint, watch value, elapsed milliseconds and frame/work counters |
| `request.txt` | Session ID, random 16-hex request ID, allowlisted command and identifier argument separated by spaces |
| `reply.json` | Matching session and request IDs, result, paused state and frame |
| `log.txt`, `previous.log` | Timestamped text, 512 bytes per message, rotation around 128 KiB |
| `.m3sdk-tmp` | Temporary file used while publishing status and replies |

The SDK polls requests at most every 100 ms. Only the current session and a new request ID are accepted. The PC waits for a matching reply. Timeout or cancellation can occur after a command ran. Inspect the state before a retry. There is one mailbox per name. Other homebrew, local operators and developer clients can edit it. This is a debugging interface on a trusted SD, not authenticated proof of an application's identity.

## Crash reports and symbols

1. Preserve the exact unstripped little-endian ARM32 executable from the failing build. Use uncompressed debug sections. Record its SHA-256 with the CIA or 3DSX version. Source paths and return candidates are sensitive.
2. If a Luma exception occurs, use the physical exception UI to save a dump, then recover normally. This project has no autonomous exception handler and cannot fetch a dump while the console is halted.
3. After reboot, `3ds-mcp list_crashes` lists plausible ARM11 basenames. Supply a specific matching application ID. The service reads only the Luma ARM11 directory, checks the version, lengths and process identity and refuses manager, system, unknown and mismatched dumps. Unrelated names may appear in the list.
4. Supply the matching local ELF to resolve the PC, LR and possible return addresses. The address scans are heuristics. Compiler optimizations, inlining and 3DSX relocation can complicate attribution. The symbolicator does not perform a complete stack unwind or establish which ELF generated the dump.

```sh
3ds-mcp crash_report crash_dump_00000005.dmp 000400000f73d100 elf=build/console/sample-v1.elf
3ds-mcp collect_artifacts name=crash-run crash=crash_dump_00000005.dmp app_id=000400000f73d100 elf=build/console/sample-v1.elf
3ds-mcp analyze_dump 3ds-artifacts/crash-run/crash_dump_00000005.dmp 000400000f73d100 elf=build/console/sample-v1.elf
3ds-mcp symbolicate build/console/sample-v1.elf '[1048576,1048580]'
```

The last two CLI commands work without a profile or network connection. Supply actual addresses in decimal JSON. Dump parsing targets Luma v1.3 ARM11 application dumps with a 40-byte header, 92 register bytes, at most 96 code bytes, at most 4096 stack bytes and 16 additional bytes. Use `collect_artifacts` for top and bottom PNGs, status, firmware, and optional SDK or crash data. Its manifest contains SHA-256 of each collected file. Screenshots describe the moment of collection, which can be well after a crash. Keep raw reports private.
