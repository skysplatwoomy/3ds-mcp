"""Verified, bounded backups of inactive SD application user-save archives."""

from __future__ import annotations

import hashlib
import io
import os
import struct
import tempfile
import time
from pathlib import Path

from .packages import MANAGER_ID, title_id
from .protocol import Error, Op
from .storage import FILE_TIMEOUT, remote

HEADER = struct.Struct("<4sBBHQI")
LIMIT = 64 << 20


def _identity(app_id: str) -> bytes:
    if title_id(app_id) == MANAGER_ID:
        raise Error("UNSAFE", "Manager credentials are never save data")
    return struct.pack("<Q", int(app_id, 16))


def parse_save(data: bytes, app_id: str) -> dict:
    if not HEADER.size + 33 <= len(data) <= LIMIT + 32:
        raise Error("INTEGRITY", "Invalid snapshot length")
    digest = hashlib.blake2b(memoryview(data)[:-32], digest_size=32).digest()
    if digest != data[-32:]:
        raise Error("INTEGRITY", "Snapshot BLAKE2b-256 mismatch")
    magic, version, flags, reserved, identity, capacity = HEADER.unpack_from(data)
    if (
        magic != b"M3SV"
        or version != 1
        or flags & ~7
        or reserved
        or not flags & 1
        and capacity
        or flags & 1
        and not capacity
        and not flags & 4
        or f"{identity:016x}" == MANAGER_ID
        or identity != int(title_id(app_id), 16)
    ):
        raise Error("UNSAFE", "Wrong save format or application identity")
    end = len(data) - 32
    p = HEADER.size
    items = []
    seen = set()
    parents = []
    while p < end and data[p]:
        if p + 6 >= end or len(items) >= 1024:
            raise Error("INTEGRITY", "Invalid save entry")
        kind, n, size = struct.unpack_from("<BBI", data, p)
        p += 6
        if not n or p + n + size >= end or kind not in (1, 2) or (kind == 1 and size):
            raise Error("INTEGRITY", "Invalid snapshot item bounds")
        try:
            name = data[p : p + n].decode("ascii")
            remote(name)
        except ValueError as exc:
            raise Error("UNSAFE", "Unsupported save path") from exc
        # Match the bounded depth-first order emitted by the two archive walkers.
        parts = name.split("/")
        if len(parts) > (8 if kind == 1 else 9) or parts[:-1] != parents[: len(parts) - 1]:
            raise Error("UNSAFE", "Save path has no matching open parent or exceeds maximum depth")
        parents = parts if kind == 1 else parts[:-1]
        if name.lower() in seen:
            raise Error("UNSAFE", "Duplicate save path")
        seen.add(name.lower())
        p += n
        items.append(
            {
                "path": name,
                "directory": kind == 1,
                "size": size,
                "sha256": hashlib.sha256(memoryview(data)[p : p + size]).hexdigest(),
            }
        )
        p += size
    if p != end - 1 or data[p] or (not flags & 1 and items):
        raise Error("INTEGRITY", "Malformed save end marker")
    return {
        "title_id": f"{identity:016x}",
        "capacity": capacity,
        "present": bool(flags & 1),
        "secure_value": bool(flags & 2),
        "uncertain": bool(flags & 4),
        "bytes": len(data),
        "blake2b": digest.hex(),
        "entries": items,
    }


def load_save(file: Path, app_id: str):
    if not file.is_file() or file.stat().st_size > LIMIT + 32:
        raise ValueError("Use a regular .m3save file up to 64 MiB")
    with file.open("rb") as stream:
        data = stream.read(LIMIT + 33)
    return data, parse_save(data, app_id)


class Saves:
    def verify_save(self, local: str, app_id: str) -> dict:
        """Verify a local M3SV file for the expected ID, listing paths and sizes without file contents."""
        return load_save(self._local(local), app_id)[1]

    def list_saves(self, app_id: str | None = None) -> list[dict]:
        """Query installed SD application save archives. Running or inaccessible archives are unknown."""
        ids = (
            [app_id]
            if app_id
            else [
                t["title_id"] for t in self.list_titles(names=False) if t["title_id"] != MANAGER_ID
            ]
        )
        return [{"title_id": identity, **self.get_title_info(identity)["save"]} for identity in ids]

    def _snapshot(self, app_id):
        data = b"".join(
            self.link.request(
                Op.SAVE_EXPORT, _identity(app_id), limit=LIMIT + 32, timeout=FILE_TIMEOUT
            )
        )
        return data, parse_save(data, app_id)

    def backup_save(self, app_id: str, local: str | None = None) -> dict:
        """Export an inactive SD user save to a new .m3save file and verify the persisted copy."""
        app_id = title_id(app_id)
        target = self.output(local or f"saves/{app_id}-{time.time_ns()}.m3save")
        if target.suffix != ".m3save":
            raise ValueError("Use a .m3save filename")
        if target.exists():
            raise FileExistsError(target)
        data, info = self._snapshot(app_id)
        if not info["present"]:
            raise Error("MISSING", "No initialized user-save archive")
        fd, tmp = tempfile.mkstemp(dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if load_save(Path(tmp), app_id)[1] != info:
                raise Error("INTEGRITY", "Persisted backup did not verify")
            os.link(tmp, target)
        finally:
            Path(tmp).unlink(missing_ok=True)
        return {"local": str(target), "verified": True, **info}

    def export_save(self, app_id: str, local: str) -> dict:
        """Write a portable, integrity-checked .m3save archive. Treat it as private."""
        return self.backup_save(app_id, local)

    def _protect_save(self, info):
        save = info["save"]
        if save["uncertain"] or save["secure_value"]:
            raise Error("UNSAFE", "Cannot safely mutate a protected, running or inaccessible save")
        if not save["present"]:
            return None
        backup = self.backup_save(info["title_id"])
        if not backup["verified"] or backup["uncertain"] or backup["secure_value"]:
            raise Error("UNSAFE", "Save backup is unavailable or protected")
        return backup

    def preview_restore(self, app_id: str, local: str) -> dict:
        """Check a workspace .m3save against the current save layout and return exact consent text."""
        app_id = title_id(app_id)
        _, backup = load_save(self._local(local), app_id)
        _, current = self._snapshot(app_id)

        def layout(i):
            return [(e["path"], e["size"], e["directory"]) for e in i["entries"]]

        if any(not i["present"] or i["secure_value"] or i["uncertain"] for i in (backup, current)):
            raise Error("UNSAFE", "Restore requires two initialized, unprotected user saves")
        if backup["capacity"] != current["capacity"] or layout(backup) != layout(current):
            raise Error(
                "UNSAFE", "Archive shape differs. No save files were created, deleted or resized."
            )
        return {
            "title_id": app_id,
            "incoming": backup["blake2b"],
            "current": current["blake2b"],
            "files": len(backup["entries"]),
            "backup_required": True,
            "confirm": f"RESTORE {app_id} {current['blake2b'][:12]} {backup['blake2b'][:12]}",
        }

    def import_save(self, app_id: str, local: str, confirm: str) -> dict:
        """Replace an inactive save from a workspace .m3save after preview_restore and verified backup."""
        plan = self.preview_restore(app_id, local)
        if confirm != plan["confirm"]:
            raise Error("CONSENT", "Use the exact preview_restore confirmation")
        data, incoming = load_save(self._local(local), app_id)
        info = self.get_title_info(app_id)
        previous = self._protect_save(info)
        if (
            not previous
            or previous["blake2b"] != plan["current"]
            or incoming["blake2b"] != plan["incoming"]
        ):
            raise Error("CONFLICT", "Current or incoming save changed since preview")
        request = (
            _identity(app_id)
            + struct.pack("<H", info["version"])
            + bytes.fromhex(plan["current"])
            + bytes.fromhex(plan["incoming"])
            + b"YES!"
        )
        try:
            with self.link.lock:
                self._put(None, io.BytesIO(data[:-32]), None)
                self.link.request(Op.SAVE_RESTORE, request, timeout=FILE_TIMEOUT)
            _, verified = self._snapshot(app_id)
            if verified["blake2b"] != plan["incoming"]:
                raise Error("INTEGRITY", "Post-restore hash mismatch")
        except Error as exc:
            raise Error(
                exc.code,
                f"{exc.detail} Inspect the save. Prior backup at {previous['local']}",
                exc.native,
            ) from exc
        return {
            "restored": title_id(app_id),
            "backup": previous,
            "verified": True,
            "blake2b": plan["incoming"],
        }

    def restore_save(self, app_id: str, local: str, confirm: str) -> dict:
        """Restore an exported .m3save in the workspace. Use preview_restore for the confirmation."""
        return self.import_save(app_id, local, confirm)
