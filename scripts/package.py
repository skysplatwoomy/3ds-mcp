"""Create a local source and binary kit from a verified build. No publishing."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from kip import check_elf, manager_payloads

from three_ds_mcp.packages import inspect_cia

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build/console"
DIST = ROOT / "dist"
# Limit the source set to reviewed files. Do not include user assets, configurations or captures.
SOURCE = [
    ".clang-format",
    ".gitignore",
    "AGENTS.md",
    "LICENSE",
    "Makefile",
    "README.md",
    "SPEC.md",
    "THIRD_PARTY.md",
    "install.sh",
    "install.ps1",
    "pyproject.toml",
    "assets/icon.svg",
    "docs/APPLICATIONS.md",
    "docs/BUILD.md",
    "docs/COMPATIBILITY.md",
    "docs/DEVELOPMENT.md",
    "docs/HARDWARE.md",
    "docs/MANAGER.md",
    "docs/PROTOCOL.md",
    "docs/SECURITY.md",
    "docs/VERIFICATION.md",
    "scripts/build_console.py",
    "scripts/kip.py",
    "scripts/rosalina.py",
    "scripts/toolchain.py",
    "scripts/homebrew_check.py",
    "scripts/hardware_acceptance.py",
    "scripts/sanitize.sh",
    "scripts/package.py",
    "console/manager/application.rsf",
    "console/manager/install.c",
    "console/manager/install.h",
    "console/manager/main.c",
    "console/common/core.c",
    "console/common/crash.c",
    "console/common/m3.h",
    "console/common/pack.c",
    "console/common/pixels.h",
    "console/common/saves.c",
    "console/common/saves.h",
    "console/common/storage.c",
    "console/common/store.h",
    "console/common/titles.c",
    "console/common/titles.h",
    "console/resident/apps.c",
    "console/resident/capture.c",
    "console/resident/m3_resident.h",
    "console/resident/save_archive.c",
    "console/resident/sd.c",
    "console/resident/worker.c",
    "console/sdk/3dsmcp.c",
    "console/sdk/3dsmcp.h",
    "console/sdk/LICENSE",
    "console/sim/device.c",
    "console/sim/posix.c",
    "console/sim/save_archive.c",
    "console/vendor/monocypher/monocypher.c",
    "console/vendor/monocypher/monocypher.h",
    "examples/controller.py",
    "examples/development.py",
    "examples/observe.py",
    "examples/simulator.py",
    "examples/telemetry/main.c",
    "examples/telemetry/controller.h",
    "tests/installer.c",
    "tests/selector.c",
    "tests/conftest.py",
    "tests/manual.rsf",
    "tests/homebrew.json",
    "tests/test_actions.py",
    "tests/test_arm.py",
    "tests/test_arm_link.py",
    "tests/test_clients.py",
    "tests/test_development.py",
    "tests/test_installer.py",
    "tests/test_management.py",
    "tests/test_protocol.py",
    "tests/test_releases.py",
    "tests/test_storage.py",
    "tests/test_titles.py",
    "tests/test_acceptance.py",
]
SOURCE += [
    f"src/three_ds_mcp/{module}"
    for module in [
        "__init__.py",
        "actions.py",
        "cancel.py",
        "cli.py",
        "client.py",
        "config.py",
        "crashes.py",
        "development.py",
        "mcp_server.py",
        "packages.py",
        "preflight.py",
        "protocol.py",
        "releases.json",
        "saves.py",
        "simulator.py",
        "storage.py",
        "titles.py",
        "tools.py",
        "vision.py",
        "workspace.py",
    ]
]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    if path.is_symlink() or path.resolve(strict=True) != path or not path.is_file():
        raise ValueError(f"Expected a regular file with no links: {path}")
    return path.read_bytes()


def validate():
    profiles = json.loads(read(ROOT / "src/three_ds_mcp/releases.json"))
    needed = {"3ds-mcp.cia", "3ds-mcp.elf", "limits.json", "3dsmcp.h", "lib3dsmcp.a"}
    needed.update(f"rosalina-{row['version']}.elf" for row in profiles)
    needed.update(
        f"{kind}-v{version}.{suffix}"
        for kind in ("sample", "archive")
        for version in (1, 2)
        for suffix in ("elf", "cia", "3dsx")
    )
    manifest = "".join(f"{sha(read(OUT / name))}  {name}\n" for name in sorted(needed))
    if read(OUT / "SHA256SUMS") != manifest.encode():
        raise ValueError(
            "Build outputs differ from the expected checksums or file set. Run make clean and make console."
        )
    if inspect_cia(OUT / "3ds-mcp.cia")["title_id"] != "000400000f73d000":
        raise ValueError("Wrong manager application")
    embedded = manager_payloads(read(OUT / "3ds-mcp.cia"))
    limits = json.loads(read(OUT / "limits.json"))
    sources = list(SOURCE)
    if len(profiles) != len(embedded) or len(limits) != len(profiles):
        raise ValueError("Release table and CIA disagree")
    for profile in profiles:
        tag = profile["version"]
        name = f"rosalina-{tag}"
        archive = f"build/cache/luma-{tag}.tar.gz"
        data = embedded[f"{name}.cxi"]
        report = limits[tag]
        if (
            sha(read(ROOT / archive)) != profile["source_sha256"]
            or report["luma_commit"] != profile["commit"]
            or report["config"] != profile["config"]
            or report["sha256"] != sha(data)
            or len(data) != report["replacement"]["compressed_bytes"]
            or len(data) > profile["cxi_limit"]
            or report["replacement"]["static_bytes"] > profile["static_limit"]
            or check_elf(data, OUT / f"{name}.elf") != report["uncompressed_code_sha256"]
        ):
            raise ValueError(f"Check failed for Luma {tag}")
        sources.append(archive)
    return sources, sorted(needed | {"SHA256SUMS"})


def main():
    sources, binaries = validate()
    version = re.search(
        r'^version = "([0-9.]+)"$', read(ROOT / "pyproject.toml").decode(), re.MULTILINE
    )[1]
    name = "3ds-mcp-" + version
    DIST.mkdir(exist_ok=True)
    if DIST.is_symlink() or DIST.resolve() != DIST:
        raise ValueError("dist may not be a link")
    with tempfile.TemporaryDirectory(dir=DIST) as temp:
        directory = Path(temp)
        checkout = directory / name
        kit = directory / (name + "-kit.zip")
        with zipfile.ZipFile(kit, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as output:
            for path in sorted(sources):
                dest = checkout / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(read(ROOT / path))
                dest.chmod(0o755 if path.endswith(".sh") else 0o644)
                output.write(dest, f"{name}/{path}")
            for path in binaries:
                data = read(OUT / path)
                if os.fsencode(str(ROOT)) in data:
                    raise ValueError(f"Local build path in {path}. Rebuild with debug prefix maps.")
                output.writestr(f"{name}/build/console/{path}", data)
        with zipfile.ZipFile(kit) as z:
            if z.testzip() is not None or len(set(z.namelist())) != len(sources) + len(binaries):
                raise ValueError("Kit integrity check failed")
        if shutil.which("uv"):
            cmd = ["uv", "build", "--wheel", "--out-dir", directory]
        else:
            cmd = [sys.executable, "-m", "pip", "wheel", "--no-deps", "--wheel-dir", directory, "."]
        subprocess.run(cmd, cwd=checkout, check=True)
        (wheel,) = directory.glob("*.whl")
        with zipfile.ZipFile(wheel) as z:
            if z.testzip() is not None or z.read("three_ds_mcp/releases.json") != read(
                ROOT / "src/three_ds_mcp/releases.json"
            ):
                raise ValueError("Wheel release data mismatch")
        items = [kit, wheel]
        for filename in ("3ds-mcp.cia", "limits.json"):
            dest = directory / filename
            dest.write_bytes(read(OUT / filename))
            items.append(dest)
        sums = directory / "SHA256SUMS"
        sums.write_text("".join(f"{sha(read(file))}  {file.name}\n" for file in sorted(items)))
        for file in items + [sums]:
            file.replace(DIST / file.name)
        print((DIST / "SHA256SUMS").read_text(), end="")


if __name__ == "__main__":
    main()
