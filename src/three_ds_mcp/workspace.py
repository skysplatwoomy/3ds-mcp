"""File policy shared by offline CLI inspection and paired operations."""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path


def _reserved_windows_name(part: str) -> bool:
    device = part.partition(".")[0].rstrip(" ")
    return (
        re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]", device, re.IGNORECASE)
        is not None
    )


def is_link(path: Path) -> bool:
    """Include Windows junctions and other reparse points on Python 3.11 too."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def private_output(path: Path):
    """Never overwrite an existing output, including an existing symlink."""
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    return os.fdopen(os.open(path, flags, 0o600), "wb")


def local_path(
    workspace: Path, relative: str, credential: Path | None, output: bool = False
) -> Path:
    """Limit file inputs to the chosen workspace and isolate generated artifacts."""
    path = Path(relative)
    if (
        not path.parts
        or path.anchor
        or "\\" in relative
        or any(ord(c) < 32 or c in '<>:"|?*' for c in relative)
        or any(
            part.startswith(".") or part.endswith((" ", ".")) or _reserved_windows_name(part)
            for part in path.parts
        )
    ):
        raise ValueError("Use a relative, non-hidden path inside the configured workspace")
    root = workspace
    if output:
        root = root / "3ds-artifacts"
        if is_link(root):
            raise ValueError("Artifact root must not be a link")
    target = root
    for part in path.parts:
        target = target / part
        if is_link(target):
            raise ValueError("Symlinks are outside the workspace policy")
        if target.exists() and not (target.is_file() or target.is_dir()):
            raise ValueError("Only regular files and directories are in scope")
    if not target.resolve().is_relative_to(root):
        raise ValueError("Path leaves workspace")
    if credential and (
        target.resolve() == credential
        or (credential.exists() and target.exists() and target.samefile(credential))
    ):
        raise ValueError("The private pairing file is outside the workspace policy")
    if not output and target.is_file() and target.stat().st_nlink != 1:
        raise ValueError("Hard links are outside the workspace policy")
    if output:
        directory = workspace
        for part in target.parent.relative_to(workspace).parts:
            directory /= part
            directory.mkdir(mode=0o700, exist_ok=True)
    return target
