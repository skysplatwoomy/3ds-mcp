# Verification record

The current implementation is experimental. The automated suite runs on a Linux PC with loopback networking and temporary files. It does not contact physical hardware or use a live SD card or MCP profile. The separate physical results below cover one console. Full [hardware acceptance](HARDWARE.md) remains open.

## Physical Observer trial

On 17 December 2026 one New Nintendo 3DS XL ran the local 0.1.0 manager with official Luma **13.4** (`b3282131`, INI 3.13), booted from SD. The trial used the build that accepts an already enabled DS-mode override. Match the build by hash. Other builds with the same displayed version may differ.

| Tested artifact | SHA-256 |
| --- | --- |
| Manager CIA | `0615fd93850d98f0e0ee14730a6d3f2cdb15c27775d20657decbf7d828040592` |
| Bundled 13.4 Rosalina CXI | `16ef5ff428974e1b39859943707633e9c644521d6b577ef0fa37b6f69e26fdee` |

The operator installed the CIA with FBI, verified release detection, cancelled the first preview, confirmed setup for Observer, and rebooted to HOME. With the manager closed, the SDK authenticated by explicit IP. The resident reported the expected build and role. A fresh CLI process reused the private profile. The local stdio MCP server advertised only the 12 Observer tools. On HOME and in FBI it returned both PNGs. On HOME the decoded RGB data matched the digests in the same response. FBI menu text was legible on both screens.

Each row is a single read-only checkpoint with status sampled before, during and after the image pair. Capture time includes the request, transfer and PC decoding. These measurements do not establish a streaming rate.

| Physical state | Application identity | Images | Capture time |
| --- | --- | --- | ---: |
| HOME after first reboot | None | 400×240 and 320×240 | 599 ms |
| FBI main menu | Foreground SD application | 400×240 and 320×240 | 328 ms |
| HOME with FBI suspended | Same SD title and process | 400×240 and 320×240 | 473 ms |
| HOME after lid close and wake | None, original pairing reused | 400×240 and 320×240 | 674 ms |

One continuous authenticated connection also observed suspended FBI, resume, a second suspension and closure. The process ID stayed the same until the application closed. The operator controlled all transitions. A new connection succeeded after wake. The test did not measure socket behavior during sleep or time to recover Wi-Fi.

The [checkpoint helper](HARDWARE.md#record-a-lifecycle-checkpoint) now distinguishes idle HOME from a suspended SD title and can watch the manual cycle. The original checkpoints and recorded event order passed an offline replay against these checks. The full watch command was exercised with simulated transitions.

**Open issue.** Directed UDP discovery on port 17483 received no reply before or after wake on this LAN. The cause remains unknown. Explicit-IP authentication over TCP worked. Broadcast discovery, address changes and independent Wi-Fi loss still need testing. The later PC retry and [diagnostic option](MANAGER.md#first-use) have only been tested locally.

**Scope.** This run did not exercise remote input, game compatibility, additional titles, AM operations through the resident, save access, service updates, rollback, emergency stop or DS mode. No result transfers to 13.5 or 13.3.3. Private profiles and raw device observations stay outside the repository.

## Reproduce

Use [the build procedure](BUILD.md) with the optional ARM tests enabled. Build all three releases before running the suite. A simulator-only run skips tests which need generated artifacts. Run the full tests from the root.

```sh
. build/toolchain.env
make console
.venv/bin/python -m pytest -q -W error::DeprecationWarning
.venv/bin/python -m pytest -q tests/test_arm.py tests/test_arm_link.py
./scripts/sanitize.sh
.venv/bin/python scripts/homebrew_check.py --fetch
.venv/bin/python examples/simulator.py
.venv/bin/python examples/development.py
make lint
(cd build/console && sha256sum -c SHA256SUMS)
```

## Automated evidence

| Check | Observed locally | What remains open |
| --- | --- | --- |
| Build and release selection | Official 13.5, 13.4 and 13.3.3 sources and binary profiles, independently built CXIs, strict size and descriptor checks, decoded image versus linked ELF, exact module bytes in one CIA | Other builds, repeated cold boots, RAM and stack under load on a New 3DS XL |
| Manager | Host C filesystem tests of installation, repeated updates, config preservation, conflicts, recovery, mismatches and rollback. CPU tests of the actual ARM selector and menu dispatch, including key hiding on sleep and suspend | APT during key display, RNG failures, FAT durability, interruption and recovery |
| ARM11 | Unicorn ARM11 MPCore runs functions from each final linked ELF. Calls to OS services are intercepted and device registers and framebuffer bytes supplied explicitly. Tests include firmware gates, manager exclusion, HID mapping and HOME, status, capture formats, packing, AM/FS/PM argument checks, rollback guards, crypto, network rebinds, hb:ldr command buffers, save traversal, commit and failure paths | AM and save IPC, scheduler behavior, display coherence across games, actual HID patching and additional title transitions |
| Transport | Authenticated C server and Python SDK over loopback, malformed records, tampering, wrong key, role separation, reconnect, interrupted actions, watchdog release and real MCP stdio cancellation. Each linked ARM worker answered SDK discovery and ignored malformed datagrams with a simulated SOC service on loopback. | Hardware UDP discovery, contention, held-input recovery and independent Wi-Fi changes |
| Applications | Simulated AM and archives, native C checks, CLI, Python and MCP. Existing and newly installed titles, non-project IDs, adoption, save-bearing and save-free packages, rejected mutations, wrong identities and versions, protected archives and backup verification | Actual AM overwrite and user deletion, access to saves, secure-value queries, APT and hb:ldr on hardware |
| Development | Host C SDK under the simulator, linked ARM sample with injected libctru HID values, pause/step/watchdog behavior, timed sampling, intentional test failure, artifacts, crash fixture and local symbol lookup against the built ARM ELF | Physical SD timing, real crash reports, exact ELF provenance and hardware performance |
| Setup | Linux private venv install/update and temporary JSON/TOML registrations. PowerShell parser check under Linux. Host dependency resolution with binary wheels for Python 3.10 and 3.14 on Windows x64 and both Mac architectures | Native Windows installation, DPAPI, macOS installation and live third-party client registration |

The full local run passed 219 tests, including 96 ARM cases, with no skips. The ARM tests execute the project's compiled functions with simulated peripherals. The C simulator uses a real socket and the same common protocol, scheduling, storage, CIA and save logic. Its images, application metadata and OS behavior are synthetic. The reported counts concern one local environment and change as tests are added. See [the compatibility matrix](COMPATIBILITY.md#release-matrix) for release-specific measurements.

The Linux sanitizer pass uses GCC undefined behavior, strict bounds and object-size instrumentation. AddressSanitizer was unavailable on the development host. The ASan runtime failed before main even in a minimal control program with the host's preloaded libraries. No system loader changes were made. No ASan coverage is claimed.

## Interrupted manager writes

The [host installer harness](../tests/installer.c) compiles the manager's transaction code with test-only wrappers around writes, renames and unlinks. [The tests](../tests/test_installer.py) run a child process in a disposable simulated SD layout. Execute `.venv/bin/python -m pytest -q -s tests/test_installer.py -k interrupted_at` to enumerate the interruptions. The harness refuses a directory without its test marker.

| Operation | Forced process exits | Short writes or I/O errors |
| --- | ---: | ---: |
| First setup with a prepared key | 17 | 12 |
| First update | 18 | 14 |
| Update replacing a prior backup | 20 | 16 |
| Key replacement | 5 | 4 |
| Rollback | 6 | 5 |
| Removal | 10 | 11 |
| Recovery with staged and old files | 14 | 15 |

For all 167 interruptions the test repeats recovery twice, checks the module, settings and credential state, verifies LAN disable and tries setup and removal again. A separate test checks that a newly created configuration with unrelated changes survives alongside the previous copy. These tests do not model media corruption, torn FAT directory sectors, hardware write caching, or a real boot between operations.

## SDK to ARM integration

[The loopback integration test](../tests/test_arm_link.py) connects the Python SDK over TCP to the actual `m3_serve` entry point in each linked ARM ELF. It executes the release's miniSoc polling, send and receive wrappers. A simulated SOC service bridges both forms of IPC buffer to loopback and fragments large records. The test verifies encrypted authentication, both RGB screens, a timed chord, launch, restart, closure and input cleanup. It exercises a save-bearing non-project update twice per release, with and without adoption.

For each run the simulated SD writer alters the staged CIA after preflight. The ARM service must cancel the AM stream, leave the original version and save intact, and allow a subsequent independently checked update. The client verifies its file backup, restores a changed file and checks the resulting bytes. A protected archive blocks removal. A separate removal with backup completes after the fixture clears its protection flag. The first 4 KiB of a 20 KiB test stack remain untouched in these paths.

The socket bridge, simulated services and memory fixtures cannot establish timing, real IPC semantics, hardware stack usage, filesystem durability or AM's actual handling of a save. No console is contacted.

## Additional non-project CIA checks

The optional [test manifest](../tests/homebrew.json) pins 12 real public homebrew CIAs. The [check](../scripts/homebrew_check.py) verifies their hashes and metadata, then runs the package operations against a throwaway C simulator. Each pair completed install, launch, restart, close, update, rejected downgrade and removal. The test never executes the application payload. The marker used for Anemone is generated test data.

| Upstream project | SD application ID | Numeric version pair | Declared save |
| --- | --- | --- | --- |
| [Checkpoint](https://github.com/BernardoGiordano/Checkpoint/releases) | `000400000bcfff00` | 5152 → 5168 | 0 |
| [ArticBaseServer](https://github.com/PabloMK7/ArticBaseServer/releases) | `000400000aba5e00` | 1040 → 1056 | 0 |
| [Universal-Updater](https://github.com/Universal-Team/Universal-Updater/releases) | `0004000004391700` | 3136 → 3137 | 0 |
| [Anemone3DS](https://github.com/astronautlevel2/Anemone3DS/releases) | `000400000bafe000` | 3072 → 3073 | 131072 bytes |
| [3DSident](https://github.com/joel16/3DSident/releases) | `0004000001610000` | 147 → 148 | 0 |
| [ftpd](https://github.com/mtheall/ftpd/releases) | `000400000beef500` | 3088 → 3105 | 0 |

The test set is evidence for the structural parser and workflow. It makes no claim of compatibility with all CIAs or preservation of every save format. The [application guide](APPLICATIONS.md) specifies exactly which operations decline rather than risk a destructive change.
