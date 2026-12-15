"""Decode Luma ARM11 v1.3 dumps and match executable addresses to an operator-supplied ELF."""

from __future__ import annotations

import bisect
import hashlib
import re
import struct
from pathlib import Path

from .packages import MANAGER_ID, title_id
from .protocol import Error, Op
from .storage import entries

DUMP_NAME = re.compile(r"crash_dump_[0-9]{8}\.dmp")
MAX_DUMP = 40 + 92 + 96 + 4096 + 16
DUMP = struct.Struct("<IIHHHH6I")
EXCEPTIONS = ("FIQ", "undefined instruction", "prefetch abort", "data abort")
REG_NAMES = tuple(f"r{i}" for i in range(13)) + (
    "sp",
    "lr",
    "pc",
    "cpsr",
    "dfsr",
    "ifsr",
    "far",
    "fpexc",
    "fpinst",
    "fpinst2",
)


def decode_dump(data: bytes, app_id: str) -> tuple[dict, list[int]]:
    if not 148 <= len(data) <= MAX_DUMP:
        raise Error("FORMAT", "Unsupported dump length")
    a, b, minor, major, processor, core, kind, total, regs, code, stack, extra = DUMP.unpack_from(
        data
    )
    if (
        (a, b, minor, major, processor) != (0xDEADC0DE, 0xDEADCAFE, 3, 1, 11)
        or kind >= 4
        or total != len(data)
        or regs != 92
        or code > 96
        or stack > 4096
        or extra != 16
        or 148 + code + stack != total
    ):
        raise Error("FORMAT", "Expected a Luma ARM11 v1.3 user process dump with complete sections")
    name, identity = struct.unpack_from("<8sQ", data, total - 16)
    if f"{identity:016x}" != title_id(app_id) or title_id(app_id) == MANAGER_ID:
        raise Error("UNSAFE", "Dump does not belong to the requested SD application")
    registers = dict(zip(REG_NAMES, struct.unpack_from("<23I", data, DUMP.size)))
    result = {
        "title_id": title_id(app_id),
        "process": name.rstrip(b"\0").decode("ascii", "replace"),
        "format": "Luma ARM11 1.3",
        "core": core,
        "exception": EXCEPTIONS[kind],
        "registers": {n: f"0x{v:08x}" for n, v in registers.items()},
        "arm_state": "thumb" if registers["cpsr"] & 32 else "arm",
        "stack_bytes": stack,
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    if kind == 3:
        result["access"] = "write" if registers["dfsr"] & (1 << 11) else "read"
    stack_words = struct.unpack_from(f"<{stack // 4}I", data, 132 + code)
    return result, [registers["pc"], registers["lr"], *stack_words]


def _lines(elf, addresses):
    lines = {}
    if not elf.has_dwarf_info(strict=True):
        return lines
    # Linked devkitARM programs may retain relocation entries. Applying them a second
    # time corrupts reported source positions.
    dwarf = elf.get_dwarf_info(relocate_dwarf_sections=False, follow_links=False)
    needles = sorted(set(addresses))
    for cu in dwarf.iter_CUs():
        program = dwarf.line_program_for_CU(cu)
        if program is None:
            continue
        prev = None
        for entry in program.get_entries():
            cur = entry.state
            if cur is None:
                continue
            if prev and prev.address < cur.address:
                lo = bisect.bisect_left(needles, prev.address)
                hi = bisect.bisect_left(needles, cur.address)
                if lo != hi:
                    idx = prev.file - (program["version"] < 5)
                    table = program["file_entry"]
                    if 0 <= idx < len(table):
                        name = (
                            table[idx]
                            .name.decode("utf8", "replace")
                            .replace("\\", "/")
                            .split("/")[-1]
                        )
                        for addr in needles[lo:hi]:
                            lines[addr] = {"file": name, "line": prev.line}
            prev = None if cur.end_sequence else cur
    return lines


def resolve_elf(path: Path, addresses: list[int], *, stack: bool = False) -> dict:
    """Read symbols in-process. No debugger, executable or debug-link files are opened."""
    from elftools.common.exceptions import ELFError
    from elftools.elf.elffile import ELFFile

    if not path.is_file() or path.stat().st_size > 64 << 20:
        raise ValueError("Provide a local ARM ELF up to 64 MiB")
    if (
        not addresses
        or len(addresses) > (1026 if stack else 128)
        or any(type(a) is not int or not 0 <= a <= 0xFFFFFFFF for a in addresses)
    ):
        raise ValueError("Supply 1..128 unsigned 32-bit addresses")
    with path.open("rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
        f.seek(0)
        try:
            elf = ELFFile(f)
            if (
                elf.elfclass != 32
                or not elf.little_endian
                or elf["e_machine"] != "EM_ARM"
                or elf["e_type"] != "ET_EXEC"
            ):
                raise ValueError("Expected a linked little-endian ARM32 ELF")
            if any(
                s["sh_flags"] & 0x800 or s.name.startswith(".zdebug") for s in elf.iter_sections()
            ):
                raise ValueError("Use an ELF with uncompressed symbols")
            table = elf.get_section_by_name(".symtab")
            if table is None or table.num_symbols() > 500000:
                raise ValueError("Use an unstripped ELF with a symbol table")
            funcs = sorted(
                (s["st_value"] & ~1, s["st_size"], s.name)
                for s in table.iter_symbols()
                if s["st_info"]["type"] == "STT_FUNC"
                and s["st_size"]
                and s["st_shndx"] != "SHN_UNDEF"
            )
            starts = [t[0] for t in funcs]
            rows = []
            for index, address in enumerate(addresses):
                pc = address & ~1
                row = {"address": f"0x{address:08x}", "function": None}
                i = bisect.bisect_right(starts, pc) - 1
                if i >= 0 and pc - starts[i] < funcs[i][1]:
                    row.update(function=funcs[i][2], offset=pc - starts[i])
                if stack:
                    if index < 2:
                        row["source"] = ("pc", "lr")[index]
                    elif row["function"]:
                        row.update(source="possible return address", stack_offset=4 * (index - 2))
                    else:
                        continue
                rows.append(row)
                if len(rows) >= 128:
                    break
            lines = _lines(elf, [int(r["address"], 16) & ~1 for r in rows])
            for r in rows:
                r.update(lines.get(int(r["address"], 16) & ~1, {}))
        except (ELFError, IndexError, KeyError, struct.error) as exc:
            raise Error("FORMAT", "Unreadable ELF symbols or DWARF line information") from exc
    return {"elf_sha256": sha, "locations": rows, "build_match": "operator-supplied, unverified"}


def report(data: bytes, app_id: str, elf: Path | None = None) -> dict:
    result, words = decode_dump(data, app_id)
    if elf:
        result["symbols"] = resolve_elf(elf, words, stack=True)
        result["note"] = (
            "PC and LR are registers. Stack matches are candidates only. Verify the ELF build."
        )
    return result


def analyze_file(path: Path, app_id: str, elf: Path | None = None) -> dict:
    if not path.is_file() or path.stat().st_size > MAX_DUMP:
        raise ValueError("Expected an ARM11 dump file")
    with path.open("rb") as stream:
        return report(stream.read(MAX_DUMP + 1), app_id, elf)


class Crashes:
    def list_crashes(self) -> list[dict]:
        """List candidate ARM11 dump filenames. A read requires the exact application ID."""
        try:
            items = entries(self.link.request(Op.CRASH_LIST))
        except Error as exc:
            if exc.code == "MISSING":
                return []
            raise
        return [
            e
            for e in items
            if not e["directory"]
            and DUMP_NAME.fullmatch(e["name"])
            and 148 <= e["size"] <= MAX_DUMP
        ]

    def _crash(self, name, app_id):
        if not DUMP_NAME.fullmatch(name):
            raise ValueError("Use crash_dump_00000000.dmp style filenames")
        identity = title_id(app_id)
        if identity == MANAGER_ID:
            raise Error("UNSAFE", "Manager dumps are private")
        request = struct.pack("<Q", int(identity, 16)) + name.encode()
        return b"".join(self.link.request(Op.CRASH_READ, request, limit=MAX_DUMP))

    def _report(self, data, app_id, elf):
        return report(data, app_id, self._local(elf) if elf else None)

    def crash_report(self, name: str, app_id: str, elf: str | None = None) -> dict:
        """Inspect your application's ARM11 dump. Optional matching local ELF adds source locations."""
        return self._report(self._crash(name, app_id), app_id, elf)

    def analyze_dump(self, local: str, app_id: str, elf: str | None = None) -> dict:
        """Analyze a local ARM11 user dump and optional matching ARM ELF inside the workspace."""
        return analyze_file(self._local(local), app_id, self._local(elf) if elf else None)

    def symbolicate(self, elf: str, addresses: list[int]) -> dict:
        """Resolve up to 128 virtual addresses in a linked workspace ARM32 ELF with debug symbols."""
        return resolve_elf(self._local(elf), addresses)
