# Resident strategy and release matching

All three profiles have source, build, byte-level, POSIX and simulated ARM checks. One **13.4** build also passed a [physical Observer trial](VERIFICATION.md#physical-observer-trial). Full hardware acceptance remains open on every release. The supported target is the New Nintendo 3DS XL, model code 4, booted from the exact official `sdmc:/boot.firm` on SD. Never install a raw CXI by hand.

## Why Rosalina

A normal application participates in the [APT lifecycle](https://github.com/devkitPro/libctru/blob/master/libctru/source/services/apt.c). Pressing HOME, suspending or switching applications can stop its work. The manager is an ordinary SD application. The separate service is linked into a modified build of the *existing* Rosalina system module launched in native mode.

In [Luma's FIRM merger](https://github.com/LumaTeam/Luma3DS/blob/v13.5/arm9/source/firm.c#L452-L559) there is a fixed six-entry list. The loader can substitute external files by module name when the [external firmware and modules option](https://github.com/LumaTeam/Luma3DS/blob/v13.5/arm9/source/main.c) is set. The NATIVE_FIRM section has a **0x80000-byte combined limit**, including the stock FS module supplied by the system. This excludes an independent additional KIP as a general solution. The installer uses `/luma/sysmodules/rosalina.cxi` and rejects other external module or FIRM combinations it cannot budget. The loader's name and size checks alone cannot ensure ABI compatibility.

The custom module keeps the overlay, hub, input patches, and hb:ldr integration from that release. A dedicated worker services authenticated connections independently of the title. The integration hooks sleep and termination, polls network availability and stops on local overlay access or manager use. It removes the original remote GDB and InputRedirection listeners and changes the menu. See [the patch generator](../scripts/rosalina.py) and [worker](../console/resident/worker.c). There are no writes to NAND firmware, boot sectors or installed system titles.

This design targets normal native-mode HOME and application changes. Switching to another firmware mode, e.g. TWL or AGB, is outside the service lifecycle. There is no guarantee the device can keep a socket while asleep, during a title transition, or while a title has exclusive control of networking. Recovery means a fresh authenticated connection when the network returns. Inspect the console before repeating any interrupted operation.

### Existing DS-mode override

On the three pinned releases, [the ARM9 loader](https://github.com/LumaTeam/Luma3DS/blob/v13.4/arm9/source/firm.c#L452-L559) constructs a module list for the firmware being started and requests each override by its exact module name. [Native and TWL mode call the merger separately](https://github.com/LumaTeam/Luma3DS/blob/v13.4/arm9/source/firm.c#L640-L688). `TwlBg` belongs to the TWL list, which has a separate 0x600000-byte budget. It does not consume the native 0x80000-byte budget. The build pins the reviewed merge function and checks both calls. Review those assumptions again for any new release.

The manager and offline check accept a single regular `/luma/sysmodules/TwlBg.cxi` (case-insensitive) only when external loading is already enabled. They check the file size for alignment and bounds. They do not read its contents, certify that DS mode works or change the file. A dormant file blocks activation. Removal preserves the external loading switch if another override depends on it. Unknown native overrides and external firmware files remain blockers. The resident service does not run in DS mode.

## Release matrix

Each row is a separate source and release archive pair from [official releases](https://github.com/LumaTeam/Luma3DS/releases). All sizes below are in bytes. The linked source and [release profiles](../src/three_ds_mcp/releases.json) identify exact revisions and SHA-256 values. See the local `build/console/limits.json` for the measurements associated with a given CIA.

| Release | Commit | Config | Stock CXI | Built CXI | Stock static | Built static | Space remaining for stock FS |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| [13.5](https://github.com/LumaTeam/Luma3DS/releases/tag/v13.5) | [a50bf165](https://github.com/LumaTeam/Luma3DS/tree/a50bf165f04f91c1bcf8a9384f773d4855cf50e1) | 3.16 | 109056 | 108544 | 344064 | 282624 | 351232 |
| [13.4](https://github.com/LumaTeam/Luma3DS/releases/tag/v13.4) | [b3282131](https://github.com/LumaTeam/Luma3DS/tree/b3282131c4c091cfa9a57d59c1b6fc67f08a3a3f) | 3.13 | 110080 | 105984 | 339968 | 274432 | 356864 |
| [13.3.3](https://github.com/LumaTeam/Luma3DS/releases/tag/v13.3.3) | [55d694fb](https://github.com/LumaTeam/Luma3DS/tree/55d694fbdd3ef457bd2a9e063e914cfa5a4b7ee1) | 3.13 | 109568 | 105472 | 339968 | 274432 | 357376 |

The static total rounds text, read-only data and data plus BSS to pages. The FS allowance subtracts the actual Luma section with the replacement from 0x80000. There was no system FS dump in these tests. Requiring that neither the compressed CXI nor the static footprint grow relative to the original preserves the stock budget when all other modules are unchanged. It cannot prove runtime allocation success, KIP launch order, stack high-water marks or hardware IPC behavior.

### Enforced gates

1. [The build](../scripts/build_console.py) rehashes the pinned source archive, release ZIP and `boot.firm`. It locates the official Rosalina NCCH in the real FIRM section and checks the module set and pinned budget. It inspects the loader, configuration, system information, input and shared loader interface on a fresh checkout for each release. Integration stops on changed anchors.
2. It checks NCCH identity, ExeFS lengths and hashes, load addresses, page layout, the 4096-byte main stack, access descriptors, permissions and static size against stock. It rejects missing custom symbols, original network servers and oversized or unbounded individual stack frames reported for the resident objects. The new worker has a separate 0x5000-byte stack. Compiler estimates do not measure total call depth or the stack usage of library calls.
3. [The reader](../scripts/kip.py) expands backward LZSS and compares the image with the linked ARM ELF. It walks the final manager's integrity levels, RomFS directory and file data and compares each packaged module against that release's exact CXI. The installer table is generated from the same build. Distinct config versions may match several releases, so **config alone is insufficient**.
4. [Manager detection](../console/manager/main.c) requires the New 3DS XL, release and SD flags, packed version, commit prefix, config version, UTF-16 launch path and expected BLAKE2b-256 of the SD boot file. See [GetSystemInfo](https://github.com/LumaTeam/Luma3DS/blob/v13.5/k11_extension/source/svc/GetSystemInfo.c). The manager reads the selected RomFS payload, enforces its per-release size, identity and digest, checks the SD configuration and verifies replacements. It refuses a different release's saved owner record. `3ds-mcp check_sd` only checks files on a local copy. The running manager remains the authority.
5. The worker checks the running Luma profile again before listening. The status page identifies the compiled release. `3ds-mcp firmware` reads the service profile after pairing. A mismatched, corrupt or missing module may fail **before** runtime checks. The ARM9 loader will still look for the same filename after a manual firmware swap. [Remove the managed override before changing Luma](MANAGER.md#recovery).

### Runtime boundaries to test

- The display path reads both live framebuffer slots, uses the left top eye, converts native formats to upright RGB, and reduces double-width top images to 400×240. Physical address validation and the mapped region depend on the [K11 extension](https://github.com/LumaTeam/Luma3DS/blob/v13.5/k11_extension/source/main.c). The temporary allocation, cache visibility, format changes and tearing need physical tests. An image is a sample of each screen, without a shared frame lock.
- [APT](https://www.3dbrew.org/wiki/NS_and_APT_Services), PMDBG, PMAPP and AM calls are compiled for Rosalina. Application jump requests from this context, HOME foreground reporting and host selection require validation against a running system. A successful IPC alone is insufficient. The client checks the selected SD application's ID and foreground. AM and FS errors must propagate. See [application limits](APPLICATIONS.md#what-the-service-accepts).
- The [libctru AM](https://github.com/devkitPro/libctru/blob/master/libctru/include/3ds/services/am.h) interface includes separate overwrite and user-removal calls. The [FS interface](https://github.com/devkitPro/libctru/blob/master/libctru/include/3ds/services/fs.h), [Checkpoint user-save access](https://github.com/BernardoGiordano/Checkpoint/blob/740f221a853db784401458fe74276977afcfa8b0/3ds/source/archive.cpp) and [FBI](https://github.com/Steveice10/FBI) inform the archive, metadata and secure-value checks. They do not prove that the same commands work from this particular system module, including when another application uses a service. An uncertain save blocks destructive operations.
- The development SDK is cooperative. It deliberately replaces the need for a remote GDB listener in the supported sample workflow. Existing unrelated debugger clients will not connect to this build.

## Prototype backends evaluated

| Candidate | Upstream evidence | Decision |
| --- | --- | --- |
| [Luma InputRedirection](https://github.com/LumaTeam/Luma3DS/blob/v13.5/sysmodules/rosalina/source/input_redirection.c) and [Qt client](https://github.com/TuxSH/InputRedirectionClient-Qt/blob/019cb9f127df12b51ecdf43fe93e27ef321a7d2b/main.cpp) | Buttons, touch, analog channels and HOME are useful native primitives. The stock listener accepts control datagrams on UDP 4950 without per-client authentication. It has no paired frame capture or package manager. | Keep the release-matched local patch mechanism. Feed it only from authenticated, timed state sequences. Omit the legacy listener and GDB servers. |
| [NTR-HR](https://github.com/xzn/ntr-hr/tree/051578df2fce7243ddda2eb27475ea934d6843ba) | A streaming-oriented alternative for New-family hardware. Its [network service](https://github.com/xzn/ntr-hr/blob/051578df2fce7243ddda2eb27475ea934d6843ba/source/ns.c) and [wireless sender](https://github.com/xzn/ntr-hr/blob/051578df2fce7243ddda2eb27475ea934d6843ba/source/nwm/main_nwm.c) use their own transports. Its lifecycle and documented compatibility differ from the required single-manager setup. | No automatic activation or plaintext fallback. The paired service uses bounded, on-demand screen snapshots and short recordings. It makes no live-video frame-rate claim. |

This comparison is based on upstream source, without enabling either legacy service on a console.

## Adding another official release

1. Resolve the exact official tag and archive, independently obtain the source, release ZIP and boot SHA-256 values and the BLAKE2b-256 boot fingerprint, inspect the stock KIP and config revision, then add a row to `releases.json`. Do not use a wildcard, a nearest-version fallback or an unofficial build advertising the same version.
2. Audit the new merge path, release flags, configuration names, access descriptors, input redirection patch sites, display mapping, networking, PM and hb:ldr layout. If a source anchor changed, implement an explicit revision-specific adaptation and keep earlier gates intact. Review the manager buffer ceiling if the official maximum increases.
3. Run the full build and tests, including the ARM manager selection tests, release mismatch fixtures and extracted RomFS/ELF comparison. Review the size report and all removals or changes to stock features. Add a matrix row with its evidence level.
4. Complete [hardware acceptance](HARDWARE.md) separately on that release before claiming device support. Keep the previous same-release manager and a known-good SD copy. There is no need to distribute one CIA per release.
