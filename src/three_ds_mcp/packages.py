"""Structural, content and identity checks for the supported SD application CIA profiles."""

from __future__ import annotations

import hashlib
import re
import struct
import unicodedata
from pathlib import Path

from .protocol import Error

MANAGER_ID = "000400000f73d000"


def title_id(value: str, *, managed: bool = False) -> str:
    if not re.fullmatch(r"00040000[0-9a-fA-F]{8}", value):
        raise ValueError("Use all 16 hexadecimal digits of an SD application title ID")
    value = value.lower()
    if not int(value[8:], 16):
        raise ValueError("Empty SD title identifier")
    if managed and (not re.fullmatch(r"000400000f73[0-9a-f]{2}00", value) or value == MANAGER_ID):
        raise Error(
            "UNSAFE", "Use a project homebrew title ID in 000400000f73xx00, excluding the manager"
        )
    return value


def _check(ok, detail):
    if not ok:
        raise Error("PACKAGE", detail)


def _aligned(n):
    return (n + 63) & ~63


def smdh_text(data: bytes, language: int) -> dict | None:
    """Treat package strings as untrusted labels. Do not use them as identifiers."""
    if len(data) != 512:
        return None

    def decode(field):
        text = field.decode("utf-16le", "replace").partition("\0")[0]
        return "".join(c if unicodedata.category(c)[0] != "C" else " " for c in text).strip()

    name = decode(data[:128])
    if not name:
        return None
    return {
        "language": language,
        "display_name": name,
        "description": decode(data[128:384]),
        "publisher": decode(data[384:]),
    }


def inspect_cia(path: Path) -> dict:
    """Verify an unencrypted SD executable with optional manual or download-play data. No signature trust implied."""
    _check(path.is_file(), "Choose a regular CIA file")
    size = path.stat().st_size
    _check(0x3000 <= size < 2**32, "Unsupported CIA size")
    with path.open("rb") as f:
        header = f.read(0x2020)
        _check(len(header) == 0x2020, "Truncated CIA header")
        length, flags, cert, ticket_size, tmd_size, meta, content = struct.unpack_from(
            "<6IQ", header
        )
        _check(
            length == 0x2020 and flags == 0 and header[32] & 0x80 and not any(header[33:]),
            "Expected a standard header with a primary executable",
        )
        _check(
            cert <= 65536
            and 0x1E8 <= ticket_size <= 65536
            and 0xB34 <= tmd_size <= 65536
            and meta <= 65536,
            "Invalid section sizes",
        )
        ticket = _aligned(length) + _aligned(cert)
        tmd = ticket + _aligned(ticket_size)
        offset = tmd + _aligned(tmd_size)
        _check(
            0xA00 <= content and offset + content + meta == size,
            "Truncated CIA or unexpected extra content",
        )
        f.seek(ticket)
        tik = f.read(ticket_size)
        f.seek(tmd)
        manifest = f.read(tmd_size)
        f.seek(offset)
        ncch = f.read(0xA00)
        _check(
            tik[:4] == manifest[:4] == bytes.fromhex("00010004"),
            "Unsupported ticket or TMD signature format",
        )
        identity = manifest[0x18C:0x194]
        version = int.from_bytes(manifest[0x1DC:0x1DE], "big")
        _check(
            identity
            == tik[0x1DC:0x1E4]
            == ncch[0x108:0x110][::-1]
            == ncch[0x118:0x120][::-1]
            == ncch[0x400:0x408][::-1],
            "Ticket, TMD, NCCH and exheader identities must agree",
        )
        _check(manifest[0x1DC:0x1DE] == tik[0x1E6:0x1E8], "Ticket/TMD version mismatch")
        save_size = int.from_bytes(manifest[0x19A:0x19E], "little")
        _check(
            not any(manifest[0x19E:0x1A2])
            and int.from_bytes(ncch[0x3C0:0x3C8], "little") == save_size,
            "TMD and exheader save sizes must agree",
        )
        count, boot = struct.unpack_from(">HH", manifest, 0x1DE)
        _check(
            1 <= count <= 3 and boot == 0 and tmd_size == 0xB04 + count * 48,
            "Expected an application with at most two additional data archives",
        )
        _check(
            hashlib.sha256(manifest[0x204:0xB04]).digest() == manifest[0x1E4:0x204],
            "Invalid TMD content-info hash",
        )
        covered = 0
        for base in range(0x204, 0xB04, 36):
            start, number = struct.unpack_from(">HH", manifest, base)
            if not number:
                continue
            stop = start + number
            _check(
                start == covered
                and stop <= count
                and hashlib.sha256(manifest[0xB04 + start * 48 : 0xB04 + stop * 48]).digest()
                == manifest[base + 4 : base + 36],
                "Invalid TMD content group",
            )
            covered = stop
        _check(covered == count, "Incomplete TMD integrity chain")
        _check(
            hashlib.sha256(ncch[0x200:0x600]).digest() == ncch[0x160:0x180],
            "Bad NCCH exheader hash",
        )
        expected_mask = 0
        cursor = offset
        items = []
        for i in range(count):
            cid, index, ctype, n, digest = struct.unpack_from(">IHHQ32s", manifest, 0xB04 + 48 * i)
            _check(
                ctype == 0
                and index <= 2
                and (index == 0 if i == 0 else index > items[-1]["index"])
                and all(e["content_id"] != cid for e in items),
                "Invalid, encrypted, repeated or out-of-order CIA content",
            )
            _check(
                (0xA00 if i == 0 else 0x200) <= n <= offset + content - cursor,
                "Invalid NCCH content bounds",
            )
            f.seek(cursor)
            part = f.read(0x200)
            _check(
                len(part) == 0x200
                and part[0x100:0x104] == b"NCCH"
                and 512 * int.from_bytes(part[0x104:0x108], "little") == n
                and part[0x18E] == 0
                and part[0x18F] & 4
                and part[0x118:0x120] == identity[::-1],
                "Expected an unencrypted NCCH for the same application",
            )
            kind = part[0x18D]
            if not i:
                _check(
                    part[0x180:0x184] == b"\0\4\0\0" and kind in (2, 3),
                    "Expected a primary application CXI",
                )
            else:
                _check(
                    not any(part[0x180:0x184]) and kind == (9 if index == 1 else 13),
                    "Additional data must be a manual or download-play CFA",
                )
            expected_mask |= 128 >> index
            items.append(
                {
                    "content_id": cid,
                    "index": index,
                    "size": n,
                    "sha256": digest.hex(),
                    "type": ("executable", "manual", "download_play")[index],
                }
            )
            cursor += n
        _check(
            header[32] == expected_mask and cursor == offset + content,
            "Content list and header disagree",
        )
        sha = hashlib.sha256()
        digest = hashlib.blake2b(digest_size=32)
        f.seek(0)

        def consume(length, section=None):
            while length:
                data = f.read(min(length, 262144))
                _check(bool(data), "CIA changed during verification")
                sha.update(data)
                digest.update(data)
                if section is not None:
                    section.update(data)
                length -= len(data)

        consume(offset)
        for item in items:
            content_hash = hashlib.sha256()
            consume(item["size"], content_hash)
            _check(content_hash.hexdigest() == item["sha256"], "CIA content SHA-256 mismatch")
        consume(meta)
        _check(not f.read(1), "Extra bytes after the CIA metadata")
        labels = None
        if meta == 0x3AC0:
            f.seek(size - 0x36C0)
            if f.read(4) == b"SMDH":
                f.seek(size - 0x36C0 + 8 + 512)
                labels = smdh_text(f.read(512), 1)
        return {
            "title_id": title_id(identity.hex()),
            "labels": labels,
            "version": version,
            "size": size,
            "content_size": content,
            "product_code": ncch[0x150:0x160].partition(b"\0")[0].decode("ascii", "replace"),
            "contents": items,
            "save_size": save_size,
            "sha256": sha.hexdigest(),
            "blake2b": digest.hexdigest(),
            "name": ncch[0x200:0x208].rstrip(b"\0").decode("ascii", "replace"),
        }


def check_3dsx(header: bytes, size: int):
    _check(len(header) >= 32, "Truncated 3DSX")
    magic, length, reloc, version, _flags, code, ro, data, bss = struct.unpack_from(
        "<4sHH6I", header
    )
    _check(
        magic == b"3DSX"
        and length >= 32
        and reloc >= 8
        and reloc % 4 == 0
        and version == 0
        and 3 * reloc <= 4096
        and code > 0
        and bss <= data
        and code + ro + data <= 256 << 20
        and length + 3 * reloc + code + ro + data - bss <= size,
        "Invalid 3DSX header or segment bounds",
    )
