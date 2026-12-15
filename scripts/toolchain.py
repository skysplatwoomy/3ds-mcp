"""Prepare a local, pinned Linux x86-64 ARM toolchain without system installs.

Only public content is downloaded. devkitARM layers are selected from the
linux/amd64 image of devkitpro/devkitarm at the digest below. Archives are
verified before extraction. The only executable built on the host is bannertool.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
TARGET = BUILD / "toolchain"
CACHE = BUILD / "toolchain-cache"
IMAGE = (
    "devkitpro/devkitarm@sha256:15b79ce75822c289538d8153da5fa7aafe5e6adc32ad8a575a197beca0f0761b"
)
LAYERS = (
    "3c5026e520aeec9e208399f6d0a62098d5ee4c13d8cca97cdb9adbc6bb56a1c0",
    "ea5d3216df1fb580c54c016ee13ff58eb965c0a0b0ef08afd8dfd5a1c03e95a8",
)
MAKEROM = (
    "https://github.com/3DSGuy/Project_CTR/releases/download/makerom-v0.19.0/makerom-v0.19.0-ubuntu_x86_64.zip",
    "287b809dec064e0ad597e3d272c49ecb7eed41693d5ee6fef9d8a8aa24c2497e",
)
BANNER = (
    "https://codeload.github.com/diasurgical/bannertool/tar.gz/16d8c5a0ce02a5e06e64ab42275132fca57c04a2",
    "133ff39019ec5ce41bea41d98736ff853495ffda66a37d64675d7b23e00d6ff8",
)
TOOLS = (
    "https://codeload.github.com/Steveice10/buildtools/tar.gz/b7043ff1854be48ef0d055bba81b0a69a5bc892f",
    "f86c0d390c44d668d0d2c83ad9f804ccb313affc9ee80fda0347e675eef28511",
)
PIN = hashlib.sha256(repr((IMAGE, LAYERS, MAKEROM, BANNER, TOOLS)).encode()).hexdigest()


def verified(path, digest):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1 << 20):
            h.update(chunk)
    if h.hexdigest() != digest:
        raise ValueError(
            f"Checksum mismatch for {path}. Remove the cached archive before retrying."
        )


def fetch(url, digest):
    path = CACHE / digest
    if path.exists():
        verified(path, digest)
        return path
    print("Downloading", url, flush=True)
    req = urllib.request.Request(url)
    if digest in LAYERS:
        endpoint = "https://auth.docker.io/token?service=registry.docker.io&scope=repository:devkitpro/devkitarm:pull"
        with urllib.request.urlopen(endpoint, timeout=30) as response:
            token = json.load(response)["token"]
        req.add_unredirected_header("Authorization", "Bearer " + token)
    with tempfile.NamedTemporaryFile(dir=CACHE, delete=False) as tmp:
        partial = Path(tmp.name)
    try:
        with urllib.request.urlopen(req, timeout=90) as resp, partial.open("wb") as out:
            while chunk := resp.read(1 << 20):
                if out.tell() > 350 << 20:
                    raise ValueError("Archive too large")
                out.write(chunk)
        verified(partial, digest)
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)
    return path


def install_linux(folder):
    for digest in LAYERS:
        path = fetch(
            "https://registry-1.docker.io/v2/devkitpro/devkitarm/blobs/sha256:" + digest, digest
        )
        with tarfile.open(path, "r:gz") as archive:
            for entry in archive:
                if not entry.name.startswith(
                    ("opt/devkitpro/devkitARM/", "opt/devkitpro/tools/", "opt/devkitpro/libctru/")
                ):
                    continue
                if entry.linkname.startswith("/opt/devkitpro/"):
                    entry.linkname = os.path.relpath(
                        entry.linkname[1:], os.path.dirname(entry.name)
                    )
                archive.extract(entry, folder, filter="data")
    tools = folder / "bin"
    tools.mkdir()
    with zipfile.ZipFile(fetch(*MAKEROM)) as archive:
        (tools / "makerom").write_bytes(archive.read("makerom"))
        (tools / "makerom").chmod(0o755)
    with tempfile.TemporaryDirectory(dir=BUILD) as temp:
        sources = Path(temp)
        for artifact in (BANNER, TOOLS):
            with tarfile.open(fetch(*artifact), "r:gz") as archive:
                archive.extractall(sources, filter="data")
        banner = next(sources.glob("bannertool-*"))
        (banner / "buildtools").rmdir()
        next(sources.glob("buildtools-*")).rename(banner / "buildtools")
        # Archive builds have no .git metadata. Pin the source tag explicitly.
        makefile = banner / "Makefile"
        text = makefile.read_text().replace("$(shell git describe --tags --abbrev=0)", "1.2.0")
        makefile.write_text(text)
        subprocess.run(["make", "--no-print-directory", "-j4"], cwd=banner, check=True)
        shutil.copy2(banner / "output/linux-x86_64/bannertool", tools / "bannertool")
    root = folder / "opt/devkitpro"
    for path in ("devkitARM/bin/arm-none-eabi-gcc", "tools/bin/3dsxtool", "libctru/lib/libctru.a"):
        if not (root / path).is_file():
            raise ValueError(f"Incomplete toolchain. Missing {path}")
    (folder / "pin").write_text(PIN + "\n")


def main():
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise SystemExit(
            "This optional helper targets Linux x86-64. See docs/BUILD.md for manual toolchains."
        )
    if not hasattr(tarfile, "data_filter"):
        raise SystemExit("Use a Python with safe tar extraction, such as Python 3.12 or later.")
    if any(c.isspace() for c in str(ROOT)):
        raise SystemExit("Use a source path without spaces for devkitARM.")
    for command in ("make", "zip", "gcc", "g++"):
        if not shutil.which(command):
            raise SystemExit(f"Install {command} for the host build")
    CACHE.mkdir(parents=True, exist_ok=True)
    if TARGET.exists():
        marker = TARGET / "pin"
        if not marker.is_file() or marker.read_text().strip() != PIN:
            raise SystemExit(f"Existing toolchain differs. Move {TARGET} aside before rebuilding.")
    else:
        with tempfile.TemporaryDirectory(dir=BUILD) as temp:
            stage = Path(temp) / "ready"
            stage.mkdir()
            install_linux(stage)
            stage.rename(TARGET)
    path = BUILD / "toolchain.env"
    path.write_text(
        f"export DEVKITPRO={shlex.quote(str(TARGET / 'opt/devkitpro'))}\n"
        'export DEVKITARM="$DEVKITPRO/devkitARM"\n'
        f'export PATH={shlex.quote(str(TARGET / "bin"))}:"$DEVKITARM/bin:$DEVKITPRO/tools/bin:$PATH"\n'
    )
    print(f"Ready. From the repository root, run  . {path.relative_to(ROOT)} && make console")


if __name__ == "__main__":
    main()
