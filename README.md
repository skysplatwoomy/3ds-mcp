<img src="assets/icon.svg" width="56" height="56" alt="">

# 3ds-mcp

Operate your own New Nintendo 3DS XL from a Python program, a terminal, or an MCP client. The PC talks to one paired console on a private IPv4 LAN. The manager CIA carries a release-specific build of Rosalina so the listener can run independently of the foreground title.

**Experimental. Partial hardware verification on Luma 13.4.** One New Nintendo 3DS XL booted the resident and returned both screens to an authenticated Observer on HOME and in FBI. The saved pairing worked after the lid was closed and reopened. Directed UDP discovery timed out on that network. Use the manager's IP for pairing. Remote input, games, title management, saves and recovery still need [hardware testing](docs/HARDWARE.md). Start with a copy of the SD and disposable homebrew. Keep a way to read the SD on another machine.

| Goal | Where to start |
| --- | --- |
| Set up a checkout with an agent | [AGENTS.md](AGENTS.md) |
| Try the PC interface without a console | [Local demo](#local-demo) |
| Build one CIA and check its contents | [Build instructions](docs/BUILD.md) |
| Install, pair, update or undo | [Manager guide](docs/MANAGER.md) |
| Work with installed apps, CIA files and saves | [Deployment guide](docs/APPLICATIONS.md) |
| Instrument a homebrew project | [Development guide](docs/DEVELOPMENT.md) |
| Review the implementation and limits | [Specification](SPEC.md), [wire protocol](docs/PROTOCOL.md), [security](docs/SECURITY.md) |
| Inspect upstream evidence and tests | [Compatibility](docs/COMPATIBILITY.md), [verification](docs/VERIFICATION.md) |

## Install the PC tools

Use a trusted checkout and Python 3.10 or newer.

```sh
git clone https://github.com/skysplatwoomy/3ds-mcp.git
cd 3ds-mcp
```

This is a source distribution. Build the experimental CIA locally using [the pinned toolchain and release checks](docs/BUILD.md). The simulator runs without a CIA or an SD card.

The installers create a project-local virtual environment. They run dependency checks and only edit an MCP client file if you give its path. An update uses the checkout you selected.

| Platform | Install | Update after reviewing the new checkout |
| --- | --- | --- |
| Linux or macOS | `./install.sh` | `./install.sh --update` |
| Windows PowerShell | `.\install.ps1` | `.\install.ps1 -Update` |

Run `.venv/bin/3ds-mcp` on Unix or `.\.venv\Scripts\3ds-mcp.exe` on Windows. Examples below assume the environment is active. Check the installation with `3ds-mcp doctor --offline`. No network discovery or pairing occurs during installation.

## Local demo

On Linux or macOS with make and a C11 compiler, use an editable installation for the native simulator. It binds to loopback only, generates temporary keys and operates in a temporary directory.

```sh
./install.sh --dev
make sim
.venv/bin/python examples/simulator.py
make test
```

For persistent interactive testing, keep this command running in one terminal.

```sh
.venv/bin/3ds-mcp simulate --config build/sim.json
```

In a second terminal in the same checkout, run the following.

```sh
. .venv/bin/activate
3ds-mcp doctor --config build/sim.json
3ds-mcp press A+B duration_ms=80 --config build/sim.json
3ds-mcp screenshot demo --config build/sim.json
3ds-mcp entry --config build/sim.json --workspace .
```

Use Ctrl+C in the first terminal to stop. The simulator uses the resident's C protocol, crypto, input scheduler, filesystem transactions and application checks. Its displays, platform services and installed applications are synthetic. It never runs supplied CIAs or 3DSX binaries. Release-specific tests require a console build.

## One-CIA setup

1. Read [recovery](docs/MANAGER.md#recovery) first. Make an independent SD and save backup. Check that your **official** Luma build is in the table below. Optionally run `3ds-mcp check_sd /path/to/sd-copy` on a backup. This reads only the relevant SD layout and cannot check the running console.
2. Build or verify the single **3ds-mcp.cia**. Install it with FBI. Open the manager, select the least powerful role, press A and physically confirm. Copy the displayed key privately, hide it, then reboot with SELECT and confirm. Leave the manager closed while connecting.
3. Run `3ds-mcp pair` or `3ds-mcp pair --ip 192.168.1.20` with your own address. Enter the 32 hex digits at the hidden prompt. Run `3ds-mcp doctor` and verify the backend is `rosalina`, the release matches and both images arrive.
4. Use `3ds-mcp entry --workspace /absolute/path/to/project` to print a stdio MCP entry. To register it, `3ds-mcp configure /path/to/client.json --workspace /absolute/path/to/project` supports JSON and TOML with a timestamped backup. Restart that client. Use its own registration interface for clients with managed configuration.

| Official SD boot | INI format | Manager payload | Physical result |
| --- | --- | --- | --- |
| 13.5 | 3.16 | built from a50bf165 | pending |
| 13.4 | 3.13 | built from b3282131 | [Observer trial](docs/VERIFICATION.md#physical-observer-trial) on one console |
| 13.3.3 | 3.13 | built from 55d694fb | pending |

The manager checks the running release, commit, model, SD launch path, exact boot file and configuration. It refuses unknown overrides. It backs up configuration, installs a managed SD override in `/luma/sysmodules` and enables external modules. It leaves `boot.firm`, NAND firmware and system titles alone. The replacement omits the stock network debugger and plaintext InputRedirection listener. The manager can preserve an [already enabled DS-mode `TwlBg.cxi`](docs/COMPATIBILITY.md#existing-ds-mode-override). Other external FIRMs and module overrides remain unsupported.

**Before changing Luma, uninstall the service and reboot into stock Rosalina first.** ARM9 loads the override by filename, before its runtime checks can run. A mismatched file can prevent boot. The manager cannot intercept an independent firmware update.

**Emergency stop** — Hold physical **L + R + START + SELECT** until the session drops, or open Rosalina and choose **3ds-mcp status / disconnect** then A. This stops LAN control for the current boot. Use X in the manager for a persistent disable. If boot fails, power off, put the SD in a computer, move the managed `/luma/sysmodules/rosalina.cxi` out of that folder and follow [recovery](docs/MANAGER.md#recovery). Never remove a file of unknown ownership.

## Use it

```sh
3ds-mcp device_status
3ds-mcp press RIGHT duration_ms=90 settle_ms=150 observe_after=true
3ds-mcp call execute_sequence '{"steps":[{"action":"press","buttons":"L+A","duration_ms":90},{"action":"wait","duration_ms":140},{"action":"touch","x":160,"y":120,"duration_ms":80}]}'
3ds-mcp screenshot run-01
3ds-mcp list_titles
3ds-mcp inspect_cia builds/my-app.cia
3ds-mcp preview_cia builds/my-app.cia
3ds-mcp tools
3ds-mcp tools deploy
```

`observe` returns two images in MCP, PNGs encoded as base64 in CLI JSON and Pillow images in Python. `screenshot`, recordings, exports and test artifacts are written under the workspace's `3ds-artifacts/`. For held controls across commands, use MCP, a Python context or `3ds-mcp session` with one JSON request per line.

```python
from three_ds_mcp import from_config

with from_config(workspace=".") as console:
    before = console.observe()
    print(before.status, before.top.size, before.bottom.size)
    console.hold("L")
    try:
        frame = console.press("A", duration_ms=90, observe_after=True, settle_ms=150)
        print(frame.digest())
    finally:
        console.release_all()
```

The active key controls access. Observer reads displays and status. Player adds input and application switching. Developer adds scoped SD operations, instrumentation, 3DSX and development deployments. Admin adds broader CIA management, removal, saves, service staging and power. Treat developer and admin access as highly trusted because they can deploy executable code. Use a dedicated workspace and trusted private network.

The manager supports existing SD applications without a project registration. General installs and updates require an admin preview and explicit consent. Updates use in-place overwrite, verify available save backups and decline unsafe cases. Encrypted content, system titles, separate retail patches/DLC, NAND and cartridge management are outside the supported profile. Read [application limits](docs/APPLICATIONS.md) before authorizing a change.

## Licensing

The manager, host tools and resident integration use GPL-3.0-or-later. The cooperative SDK is MIT licensed. See [LICENSE](LICENSE) and [third-party notices](THIRD_PARTY.md). This independent project has no affiliation with Nintendo or the Luma3DS team.
