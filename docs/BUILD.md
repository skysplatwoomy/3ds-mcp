# Building and testing locally

Use a fresh source directory. The PC tools run on Python 3.10 or later. The full build path used here is Linux x86-64 with Python 3.12, GNU make, GCC, G++, zip and a network connection to fetch dependencies. Use a source path without whitespace for the ARM makefiles. No system package or toolchain configuration is written by this project.

## PC tools and host tests

```sh
./install.sh --dev
make sim build/telemetry-test
.venv/bin/python examples/simulator.py
.venv/bin/python examples/development.py
make test
make lint
```

Use `--arm-tests` instead of `--dev` for the optional Unicorn tests. With a custom environment set `M3_VENV` for the installer and pass `PYTHON=/path/to/venv/bin/python` to make. An exported `PYTHON` overrides the Makefile default. Use the interpreter containing the project dependencies. Client setup and Windows commands are in the [README](../README.md#install-the-pc-tools). Installation creates a private environment for the project. It does not pair a console or modify a client file unless explicitly requested. The C simulator and host test harness use POSIX APIs. Use Linux or WSL for the native test suite on a Windows machine. No console is needed or contacted by the automated tests.

## Building the handheld software

On Linux x86-64 the optional bootstrap fetches two SHA-256-pinned devkitPro container layers, the pinned makerom release, and the pinned bannertool and buildtools source tarballs. It extracts only the needed tool directories and builds bannertool inside `build/`. Docker and administrator rights are unnecessary. Allow several hundred MiB of downloads and about 2 GiB for tools, source and outputs.

```sh
./install.sh --arm-tests
.venv/bin/python scripts/toolchain.py
. build/toolchain.env
make console
make test
(cd build/console && sha256sum -c SHA256SUMS)
```

- Use an interpreter with `tarfile.data_filter`, e.g. Python 3.12+. Review [the toolchain pins](../scripts/toolchain.py) before first use. An existing toolchain with a different pin is refused. Re-running the helper on the same trusted copy reuses the installation. When moving a checkout, regenerate the environment file.
- With an existing toolchain, set `DEVKITPRO`, `DEVKITARM`, and include the ARM, devkitPro tools, makerom and bannertool directories in `PATH`. Skip the bootstrap. This build was exercised with devkitARM r68, GCC 16.1.0, libctru 2.7.0, makerom 0.19.0 and the pinned diasurgical bannertool source. Different toolchains may exceed the stock size limits. Do not bypass a failed check.
- [The console build](../scripts/build_console.py) downloads each pinned Luma source and official release into `build/cache/` and verifies them again on reuse. Builds after both caches have been populated can run offline. If an archive hash changes, stop and inspect the upstream source. Remove only a verified bad local cache entry before retrying. The generated Luma trees are replaced on each build. Edit `console/` or [the integration script](../scripts/rosalina.py) instead.
- Run tests after the build completes. Some tests read actual outputs and are skipped until they exist. `make clean` removes generated application, module and host outputs, retaining toolchain and download caches.
- The default manager title version is 1. To build a reviewed update with a larger numeric version, use `M3_MANAGER_VERSION=2 make console` or another number in 1..65535. This number is independent of the project version and wire version. The build checks the version in the resulting CIA. Recheck digests after **each** build as makerom can vary package bytes between builds.

## Outputs

| Path in `build/console/` | Purpose |
| --- | --- |
| `3ds-mcp.cia` | The single experimental manager CIA, ID `000400000f73d000`, with all checked modules embedded |
| `limits.json`, `SHA256SUMS` | Release/size/ABI report and local build checksums |
| `3ds-mcp.elf`, `rosalina-*.elf` | Linked ARM images for symbolication and CPU tests |
| `lib3dsmcp.a`, `3dsmcp.h` | Optional cooperative SDK |
| `sample-v1`, `sample-v2` | Instrumented development examples, ID `000400000f73d100`, CIA/3DSX/ELF |
| `archive-v1`, `archive-v2` | Out-of-range save-bearing examples, ID `000400000e735a00`, CIA/3DSX/ELF |

Only the first CIA is part of initial setup. The examples are for deliberate testing. They are never automatically installed. The ARM source has no console keys or Nintendo firmware. `build/parser-test/` is a synthetic multi-content parser fixture. Do not install it. Never copy intermediate CXIs directly to an SD.

## Additional verification and local packaging

```sh
.venv/bin/python -m pytest -q -W error::DeprecationWarning
./scripts/sanitize.sh
.venv/bin/python scripts/homebrew_check.py --fetch
.venv/bin/python scripts/package.py
(cd dist && sha256sum -c SHA256SUMS)
```

- The sanitizer command uses GCC's undefined behavior, bounds and object-size checks on native C targets. It restores unsanitized host binaries afterwards. It does not instrument ARM device code.
- The opt-in [homebrew corpus check](../scripts/homebrew_check.py) fetches pinned public application builds from the upstream projects using the sizes and digests in [the test manifest](../tests/homebrew.json). It parses the files and exercises simulated install/update/removal. It never executes those packages. To reuse already downloaded files, supply `--cache DIR` without `--fetch`. The files are excluded from the local kit.
- The packaging script needs `uv` or a Python environment with pip and build dependencies. It validates the existing build, emits a PC wheel, the manager, and a source and test kit into `dist/`. Inspect the files locally. There is no publication or console connection step.
- Validate the manager against the [release matrix](COMPATIBILITY.md), [hardware checklist](HARDWARE.md) and [recovery guide](MANAGER.md). Cross-compilation and testing a CPU in isolation cannot establish that external modules boot safely on an actual handheld.
