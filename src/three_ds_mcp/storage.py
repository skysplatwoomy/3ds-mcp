"""Streaming verified transfers. Every remote path is relative to /3ds/3ds-mcp."""

from __future__ import annotations

import base64
import hashlib
import io
import os
import re
import struct
import tempfile
from pathlib import Path
from typing import BinaryIO, Literal

from .protocol import MAX, Error, Op

UINT32_MAX = 2**32 - 1
FILE_TIMEOUT = 6 * 3600  # Absolute cap. Link also bounds inactivity to 120 seconds.
Encoding = Literal["utf8", "base64"]


def remote(path: str, root: bool = False) -> bytes:
    if root and not path:
        return b""
    if len(path) > 191 or any(
        not re.fullmatch(r"[A-Za-z0-9_-][ A-Za-z0-9_.-]{0,95}", s) or s.endswith((".", " "))
        for s in path.split("/")
    ):
        raise ValueError(
            "Use a relative SD path with non-hidden ASCII components of 1..96 characters"
        )
    return path.encode("ascii")


def digest_bytes(value: str) -> bytes:
    if not re.fullmatch("[0-9a-fA-F]{64}", value) or int(value, 16) == 0:
        raise ValueError("Supply the exact 64-digit BLAKE2b-256 hash from sd_hash")
    return bytes.fromhex(value)


def hash_file(f: BinaryIO) -> tuple[int, bytes]:
    h = hashlib.blake2b(digest_size=32)
    size = 0
    while block := f.read(262144):
        h.update(block)
        size += len(block)
    return size, h.digest()


def entries(records: list[bytes]) -> list[dict]:
    result = []
    for record in records:
        if len(record) < 10 or record[0] > 1:
            raise Error("PROTOCOL", "Invalid directory entry")
        name = record[9:].decode("ascii")
        remote(name)
        if "/" in name:
            raise Error("PROTOCOL", "Invalid directory component")
        result.append(
            {
                "name": name,
                "directory": bool(record[0]),
                "size": int.from_bytes(record[1:9], "little"),
            }
        )
    return sorted(result, key=lambda entry: entry["name"].casefold())


class Storage:
    def sd_list(self, path: str = "") -> list[dict]:
        """List a directory under /3ds/3ds-mcp. Omit path for the managed root."""
        return entries(self.link.request(Op.LIST, remote(path, True), limit=4 << 20))

    def sd_free_space(self) -> dict:
        """Read available SD card space in bytes."""
        return {
            "free_bytes": struct.unpack("<Q", b"".join(self.link.request(Op.SPACE, limit=8)))[0]
        }

    def sd_hash(self, path: str) -> dict:
        """Get size and BLAKE2b-256 for checking content or authorizing a replacement."""
        data = b"".join(self.link.request(Op.HASH, remote(path), limit=40, timeout=FILE_TIMEOUT))
        if len(data) != 40:
            raise Error("PROTOCOL", "Invalid file hash record")
        return {"path": path, "size": int.from_bytes(data[:8], "little"), "blake2b": data[8:].hex()}

    def _existing(self, path):
        try:
            return self.sd_hash(path)
        except Error as exc:
            if exc.code != "MISSING":
                raise
            return None

    def sd_mkdir(self, path: str) -> dict:
        """Create a directory and any absent parents inside the managed root."""
        remote(path)
        parts = path.split("/")
        for count in range(1, len(parts) + 1):
            prefix = "/".join(parts[:count])
            try:
                self.link.request(Op.MKDIR, remote(prefix))
            except Error as exc:
                if exc.code != "CONFLICT":
                    raise
                self.sd_list(prefix)  # a file with the same name must still fail
        return {"directory": path}

    def _parents(self, path):
        remote(path)
        if "/" in path:
            self.sd_mkdir(path.rsplit("/", 1)[0])

    def read_bytes(self, path: str, offset: int = 0, length: int = 65536) -> bytes:
        """Read up to 8 MiB into memory. Larger files should be streamed with download."""
        if not 0 <= offset <= UINT32_MAX or not 0 <= length <= 8 << 20:
            raise ValueError("Invalid byte offset or length (maximum 8 MiB)")
        req = struct.pack("<II", offset, length) + remote(path)
        return b"".join(self.link.request(Op.READ, req, limit=length, timeout=FILE_TIMEOUT))

    def sd_read(
        self, path: str, offset: int = 0, length: int = 16384, encoding: Encoding = "utf8"
    ) -> dict:
        """Read up to 64 KiB from an SD file as UTF-8 or base64. Offset and length count bytes."""
        if length > 65536 or encoding not in ("utf8", "base64"):
            raise ValueError("Use utf8 or base64 and at most 65536 bytes")
        data = self.read_bytes(path, offset, length)
        return {
            "path": path,
            "offset": offset,
            "length": len(data),
            "encoding": encoding,
            "data": data.decode("utf8") if encoding == "utf8" else base64.b64encode(data).decode(),
        }

    def _put(self, path: str | None, stream: BinaryIO, previous_hash: str | None) -> dict:
        name = remote(path) if path is not None else b""
        old = digest_bytes(previous_hash) if previous_hash is not None else bytes(32)
        length, digest = hash_file(stream)
        if length > UINT32_MAX:
            raise ValueError("Maximum file size is 4 GiB minus one byte")
        stream.seek(0)
        with self.link.lock:
            self.link.request(
                Op.PUT, struct.pack("<I", length) + digest + old + name, timeout=FILE_TIMEOUT
            )
            generation = self.link.generation
            try:
                while block := stream.read(MAX - 1):
                    self.link.request(Op.CHUNK, block)
                self.link.request(Op.COMMIT, timeout=FILE_TIMEOUT)
            except BaseException:
                if self.link.sock and self.link.generation == generation:
                    try:
                        self.link.request(Op.ABORT)
                    except Error:
                        self.link.close()
                raise
            if path is None:
                return {"size": length, "blake2b": digest.hex()}
            result = self.sd_hash(path)
            if result["size"] != length or result["blake2b"] != digest.hex():
                raise Error("INTEGRITY", "Committed file failed its read-back check")
            return result

    def write_bytes(self, path: str, data: bytes, previous_hash: str | None = None) -> dict:
        return self._put(path, io.BytesIO(data), previous_hash)

    def sd_write(
        self, path: str, data: str, encoding: Encoding = "utf8", previous_hash: str | None = None
    ) -> dict:
        """Create a small SD file. To replace, pass its exact current BLAKE2b-256 as previous_hash."""
        if encoding not in ("utf8", "base64"):
            raise ValueError("Choose utf8 or base64")
        content = data.encode() if encoding == "utf8" else base64.b64decode(data, validate=True)
        if len(content) > 65536:
            raise ValueError("Use upload for files above 64 KiB")
        return self.write_bytes(path, content, previous_hash)

    def upload(self, local: str, path: str, previous_hash: str | None = None) -> dict:
        """Upload a workspace file to SD and verify it. Create-only unless previous_hash matches."""
        source = self._local(local)
        if not source.is_file():
            raise FileNotFoundError(local)
        with source.open("rb") as stream:
            return self._put(path, stream, previous_hash)

    def download(self, path: str, local: str) -> dict:
        """Stream to a new file in 3ds-artifacts and verify the hash before exposing it."""
        info = self.sd_hash(path)
        target = self.output(local)
        if target.exists():
            raise FileExistsError(target)
        h = hashlib.blake2b(digest_size=32)
        fd, tmp = tempfile.mkstemp(dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as stream:

                def receive(block):
                    h.update(block)
                    stream.write(block)

                req = struct.pack("<II", 0, info["size"]) + remote(path)
                self.link.request(
                    Op.READ, req, limit=info["size"], sink=receive, timeout=FILE_TIMEOUT
                )
                if stream.tell() != info["size"] or h.hexdigest() != info["blake2b"]:
                    raise Error("INTEGRITY", "Source changed during download")
            # Never replace an existing local artifact, even with two competing callers.
            os.link(tmp, target)
        finally:
            Path(tmp).unlink(missing_ok=True)
        return {**info, "local": str(target)}

    def sd_move(self, path: str, destination: str) -> dict:
        """Move one SD file to an unoccupied path. No implicit replacement."""
        src = remote(path)
        self.link.request(Op.MOVE, bytes([len(src)]) + src + remote(destination))
        return {"path": destination, "previous": path}

    def sd_delete(self, path: str, previous_hash: str, confirm: str) -> dict:
        """Permanently delete one file. Confirm with the exact relative path and current hash."""
        if confirm != path:
            raise ValueError("confirm must equal path")
        self.link.request(
            Op.REMOVE, digest_bytes(previous_hash) + remote(path), timeout=FILE_TIMEOUT
        )
        return {"deleted": path}

    def sync(self, local: str, path: str, replace: bool = False, dry_run: bool = False) -> dict:
        """Incrementally copy a directory to SD. No deletions. Opt in to replace changed files."""
        source = self._local(local)
        if not source.is_dir():
            raise NotADirectoryError(local)
        remote(path)
        changes, unchanged, conflicts = [], [], []
        seen = set()
        for item in sorted(source.rglob("*")):
            rel = item.relative_to(source)
            if any(p.startswith(".") for p in rel.parts):
                continue
            if item.is_symlink():
                raise ValueError("Refusing links in sync tree")
            self._local(item.relative_to(self.workspace).as_posix())
            dest = path + "/" + rel.as_posix()
            remote(dest)
            if dest.casefold() in seen:
                raise ValueError("Case-insensitive SD path collision")
            seen.add(dest.casefold())
            if item.is_dir():
                continue
            if not item.is_file():
                raise ValueError("Sync supports regular files only")
            with item.open("rb") as stream:
                size, digest = hash_file(stream)
            old = self._existing(dest)
            if old and old["blake2b"] == digest.hex():
                unchanged.append(dest)
            elif old and not replace:
                conflicts.append(dest)
            else:
                changes.append((item, dest, size, old and old["blake2b"]))
        if conflicts and not dry_run:
            raise Error("CONFLICT", f"Changed files require replace=true: {conflicts[:5]}")
        if not dry_run:
            self.sd_mkdir(path)
            for item, dest, _, previous in changes:
                self._parents(dest)
                self.upload(item.relative_to(self.workspace).as_posix(), dest, previous)
        return {
            "dry_run": dry_run,
            "changed": [dest for _, dest, _, _ in changes],
            "unchanged": unchanged,
            "conflicts": conflicts,
            "bytes": sum(c[2] for c in changes),
        }
