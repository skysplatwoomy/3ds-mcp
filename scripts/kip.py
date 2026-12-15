"""Independent read-back of the compressed ARM executable carried by a Rosalina CXI."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

from elftools.elf.elffile import ELFFile


def expand(code: bytes, expected: int) -> bytes:
    """Decode backward LZSS. Bound both ends and validate in-place safety and final length."""
    if len(code) < 8 or not len(code) <= expected <= 0x80000:
        raise ValueError("KIP code size out of range")
    trailer, extra = struct.unpack_from("<II", code, len(code) - 8)
    skip = trailer >> 24
    start = len(code) - (trailer & 0xFFFFFF)
    src = len(code) - skip
    if skip < 8 or not 0 <= start < src or len(code) + extra != expected:
        raise ValueError("Invalid KIP compression trailer")
    out = bytearray(code) + bytearray(extra)
    dst = len(out)
    while src > start:
        src -= 1
        flags = out[src]
        for bit in range(7, -1, -1):
            if src == start:
                break
            if flags & (1 << bit):
                src -= 2
                if src < start:
                    raise ValueError("Truncated KIP backreference")
                token = struct.unpack_from("<H", out, src)[0]
                count = 3 + (token >> 12)
                distance = 3 + (token & 4095)
                if dst - count < src or dst + distance > len(out):
                    raise ValueError("Invalid KIP backreference")
                for _ in range(count):
                    dst -= 1
                    out[dst] = out[dst + distance]
            else:
                src -= 1
                dst -= 1
                if dst < src:
                    raise ValueError("KIP compression overlaps unread input")
                out[dst] = out[src]
    if dst != start:
        raise ValueError("KIP decompression length mismatch")
    return bytes(out)


def read_code(cxi: bytes) -> bytes:
    header = struct.unpack_from("<12I", cxi, 0x210)
    exefs = struct.unpack_from("<I", cxi, 0x1A0)[0] * 512
    length = struct.unpack_from("<I", cxi, exefs + 12)[0]
    data = cxi[exefs + 512 : exefs + 512 + length]
    return expand(data, header[2] + header[6] + header[10])


def check_elf(cxi: bytes, path: Path) -> str:
    """Check the exact loaded bytes and BSS of the three ARM11 segments used in CPU tests."""
    raw = read_code(cxi)
    h = struct.unpack_from("<12I", cxi, 0x210)
    with path.open("rb") as stream:
        elf = ELFFile(stream)
        segments = list(elf.iter_segments("PT_LOAD"))
        if (
            elf.elfclass != 32
            or not elf.little_endian
            or elf["e_machine"] != "EM_ARM"
            or elf["e_entry"] != h[0]
            or len(segments) != 3
        ):
            raise ValueError("Unexpected KIP ELF header or entry point")
        for seg, i in zip(segments, (0, 4, 8)):
            if (
                seg["p_vaddr"] != h[i]
                or seg["p_filesz"] != h[i + 2]
                or seg["p_memsz"] != h[i + 2] + (h[11] if i == 8 else 0)
            ):
                raise ValueError("KIP ELF segment layout differs from its CXI")
        if raw != b"".join(segment.data() for segment in segments):
            raise ValueError("Decompressed KIP code differs from the tested ELF")
    return hashlib.sha256(raw).hexdigest()


def _align(value: int, boundary: int) -> int:
    return (value + boundary - 1) & -boundary


def manager_payloads(cia: bytes) -> dict[str, bytes]:
    """Verify the manager's IVFC hash tree and follow the actual root file lookup table."""
    if len(cia) < 0x3000:
        raise ValueError("Truncated manager")
    header, _, cert, ticket, tmd = struct.unpack_from("<5I", cia)
    base = sum(_align(n, 64) for n in (header, cert, ticket, tmd))
    if cia[base + 0x100 : base + 0x104] != b"NCCH":
        raise ValueError("Manager has no application NCCH")
    offset, units, hashed = struct.unpack_from("<3I", cia, base + 0x1B0)
    rom = cia[base + offset * 512 : base + (offset + units) * 512]
    if (
        len(rom) != units * 512
        or not 0 < hashed <= units
        or rom[:8] != b"IVFC\0\0\1\0"
        or hashlib.sha256(rom[: hashed * 512]).digest() != cia[base + 0x1E0 : base + 0x200]
    ):
        raise ValueError("Invalid manager RomFS superblock")
    master = struct.unpack_from("<I", rom, 8)[0]
    levels = [struct.unpack_from("<QQI", rom, 12 + 24 * i) for i in range(3)]
    if (
        not master
        or 96 + master > hashed * 512
        or any(power != 12 or not n for _, n, power in levels)
    ):
        raise ValueError("Unsupported IVFC profile")
    start = _align(96 + master, 4096)
    refs = rom[96 : 96 + master]
    logical = 0
    for i, (offset, length, _) in enumerate(levels):
        if logical != offset:
            raise ValueError("Invalid IVFC layout")
        pos = start if i == 2 else start + _align(levels[-1][1], 4096) + offset
        pad = _align(length, 4096)
        if pos + pad > len(rom):
            raise ValueError("Truncated IVFC level")
        digests = b"".join(
            hashlib.sha256(rom[j : j + 4096]).digest() for j in range(pos, pos + pad, 4096)
        )
        if refs != digests:
            raise ValueError("IVFC block digest mismatch")
        refs = rom[pos : pos + length]
        logical += pad
    # The manager has only root files. Check libctru will find their exact names.
    info, _, _, directory, dir_size, buckets, hash_size, entries, entry_size, data = (
        struct.unpack_from("<10I", refs)
    )
    if (
        info != 40
        or dir_size != 24
        or directory + dir_size > buckets
        or not hash_size
        or hash_size % 4
        or buckets + hash_size > entries
        or entries + entry_size > data
        or data > len(refs)
    ):
        raise ValueError("Unexpected manager RomFS metadata")
    result = {}
    visited = set()
    for index in range(hash_size // 4):
        link = struct.unpack_from("<I", refs, buckets + index * 4)[0]
        while link != 0xFFFFFFFF:
            off = entries + link
            if link in visited or link + 32 > entry_size:
                raise ValueError("Bad manager file table link")
            visited.add(link)
            parent, _, position, size, link, chars = struct.unpack_from("<IIQQII", refs, off)
            if (
                parent
                or not chars
                or chars % 2
                or off + 32 + chars > entries + entry_size
                or data + position + size > len(refs)
            ):
                raise ValueError("Out-of-range manager file")
            name = refs[off + 32 : off + 32 + chars].decode("utf-16le")
            bucket = 123456789
            for c in name:
                bucket = (((bucket >> 5) | (bucket << 27)) & 0xFFFFFFFF) ^ ord(c)
            if (
                index != bucket % (hash_size // 4)
                or name in result
                or not name.isascii()
                or "/" in name
            ):
                raise ValueError("Unreachable or duplicate manager file")
            result[name] = refs[data + position : data + position + size]
    return result
