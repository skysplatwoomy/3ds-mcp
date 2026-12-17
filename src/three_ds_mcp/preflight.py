"""Read-only compatibility checks for a user-selected SD backup or mounted directory."""

from __future__ import annotations

import configparser
import hashlib
import json
import os
import stat
import struct
from pathlib import Path

from .workspace import is_link


def profiles() -> list[dict]:
    return json.loads(Path(__file__).with_name("releases.json").read_text(encoding="utf-8"))


def _file(root: Path, relative: str, limit: int, required: bool = False) -> bytes | None:
    path = root
    for part in relative.split("/"):
        path = path / part
        if is_link(path):
            raise ValueError(f"Refusing linked path {relative}")
    try:
        info = path.stat()
    except FileNotFoundError:
        if required:
            raise ValueError(f"Missing {relative}") from None
        return None
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
        raise ValueError(f"Invalid size or file type for {relative}")
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) != info.st_size:
        raise ValueError(f"File changed while checking {relative}")
    return data


def preflight(root: Path) -> dict:
    """Check the SD-side prerequisites without opening secrets or writing any files.

    The CIA still independently verifies the running model and live boot information.
    Reject inconsistent metadata even if the supplied boot.firm is recognized.
    """
    root = root.expanduser().resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError(root)
    checks = {"read_only": True, "root": str(root), "supported": [r["version"] for r in profiles()]}
    boot = _file(root, "boot.firm", 8 << 20, True)
    sha = hashlib.sha256(boot).hexdigest()
    checks["boot_sha256"] = sha
    profile = next((r for r in profiles() if r["firm_sha256"] == sha), None)
    if profile is None:
        return {
            **checks,
            "matched": None,
            "blockers": ["Unknown boot.firm. No bundled module can be selected."],
        }
    checks["matched"] = profile["version"]
    checks["expected_commit"] = profile["commit"][:8]
    checks["expected_config"] = ".".join(map(str, profile["config"]))
    blockers = []
    settings = _file(root, "luma/config.ini", 0x23FF, True)
    parser = configparser.ConfigParser(
        interpolation=None, inline_comment_prefixes=(";",), delimiters=("=",)
    )
    parser.optionxform = str
    try:
        if b"\0" in settings:
            raise ValueError
        parser.read_string(settings.decode("utf-8"))
        flag = parser["boot"]["enable_external_firm_and_modules"]
        if parser.defaults() or flag not in ("0", "1"):
            raise ValueError
        checks["external_modules_enabled"] = flag == "1"
        for key, num in zip(("major", "minor"), profile["config"]):
            if parser["meta"]["config_version_" + key] != str(num):
                blockers.append(
                    "Luma INI format differs from boot.firm. Check the release and configuration."
                )
                break
    except (configparser.Error, KeyError, ValueError):
        blockers.append("Unreadable or ambiguous Luma config.ini. Verify it on the console.")
    folder = root / "luma"
    for entry in folder.iterdir():
        if entry.name.casefold() in {
            "native.firm",
            "twl.firm",
            "safe.firm",
            "agb.firm",
            "sysupdater.firm",
        }:
            blockers.append(f"External firmware detected at luma/{entry.name}")
    modules = folder / "sysmodules"
    manager = folder / "3ds-mcp"
    for directory in [folder, modules, manager]:
        if is_link(directory):
            raise ValueError("Refusing linked Luma directories")
        if not directory.exists():
            continue
        for entry in directory.iterdir():
            name = entry.name.casefold()
            if name.endswith((".m3new", ".m3old")):
                blockers.append(
                    "Interrupted write detected. Use manager recovery before installation."
                )
            if directory == modules and name == "twlbg.cxi":
                # Metadata only. Physical boot compatibility of a DS override
                # is outside this check. Never enable a dormant override.
                if "twlbg" in checks or is_link(entry) or not entry.is_file():
                    blockers.append("Ambiguous or invalid TwlBg.cxi entry.")
                elif not checks.get("external_modules_enabled"):
                    blockers.append("Refusing to activate a dormant TwlBg.cxi.")
                elif not (0xC00 < (size := entry.stat().st_size) <= 0x600000) or size % 512:
                    blockers.append("Unexpected TwlBg.cxi size.")
                else:
                    checks["twlbg"] = "Existing DS-mode override. Leave unchanged."
            elif directory == modules and name.endswith(".cxi") and name != "rosalina.cxi":
                blockers.append(f"External module detected at luma/sysmodules/{entry.name}")
    module = _file(root, "luma/sysmodules/rosalina.cxi", 1 << 20)
    owner = _file(root, "luma/3ds-mcp/owner.bin", 4096)
    checks["module"] = "absent"
    if module is not None:
        checks["module"] = "unrecognized"
    if owner is not None:
        major, minor = profile["config"]
        if len(owner) != 100 or owner[64:] != hashlib.blake2b(
            boot, digest_size=32
        ).digest() + struct.pack("<I", major << 16 | minor):
            blockers.append(
                "Existing ownership record belongs to another boot or format. Do not mix releases."
            )
        elif module and len(module) <= profile["cxi_limit"]:
            digest = hashlib.blake2b(module, digest_size=32).digest()
            if digest in (owner[:32], owner[32:64]):
                checks["module"] = "recognized by local ownership record"
        if not os.path.isfile(manager / "config.original"):
            blockers.append("Missing original Luma config backup. Use manager recovery.")
    if checks["module"] == "unrecognized":
        blockers.append("Unknown or oversized Rosalina override. Do not overwrite it.")
    return {
        **checks,
        "blockers": list(dict.fromkeys(blockers)),
        "next": "Stop and resolve the listed blockers."
        if blockers
        else "SD-side checks passed. The physical manager must still verify the running model, release, launch path, configuration and payload.",
    }
