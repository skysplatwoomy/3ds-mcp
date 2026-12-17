"""Run code from the final ARM11 ELF. External services are explicit test doubles.

This is a CPU-level check of linked code, ABI layouts and error paths. It does
not simulate the OS, real service availability, timing or graphics hardware.
"""

import hashlib
import json
import struct
from pathlib import Path

import pytest
from elftools.elf.elffile import ELFFile

from three_ds_mcp.actions import State
from three_ds_mcp.protocol import MAGIC, Op, decrypt, derive, encrypt

uc = pytest.importorskip("unicorn")
from unicorn import arm_const as arm

ROOT = Path(__file__).resolve().parents[1]
VERSIONS = [
    entry["version"] for entry in json.loads((ROOT / "src/three_ds_mcp/releases.json").read_text())
]
RAM = 0x300000
END = 0x4FF000
VRAM = 0x98000000
GPU = 0x90400000
REGS = [arm.UC_ARM_REG_R0, arm.UC_ARM_REG_R1, arm.UC_ARM_REG_R2, arm.UC_ARM_REG_R3]


class ARM:
    def __init__(self, path):
        self.cpu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
        self.cpu.ctl_set_cpu_model(arm.UC_CPU_ARM_11MPCORE)
        self.cpu.mem_map(RAM, 0x200000)
        self.cpu.mem_map(VRAM, 0x100000)
        self.cpu.mem_map(GPU, 4096)
        with path.open("rb") as stream:
            elf = ELFFile(stream)
            for segment in elf.iter_segments("PT_LOAD"):
                begin = segment["p_vaddr"]
                self.cpu.mem_map(begin, (segment["p_memsz"] + 4095) & ~4095)
                self.cpu.mem_write(begin, segment.data())
            self.symbols = {
                sym.name: sym["st_value"]
                for sym in elf.get_section_by_name(".symtab").iter_symbols()
            }
        self.calls = []

    def read(self, address, size):
        return bytes(self.cpu.mem_read(address, size))

    def write(self, address, data):
        self.cpu.mem_write(address, data)

    def word(self, address, value):
        self.write(address, struct.pack("<I", value))

    def stub(self, name, func=0):
        address = self.symbols[name]

        def on_call(cpu, pc, size, user):
            registers = [cpu.reg_read(reg) for reg in REGS]
            self.calls.append((name, registers))
            result = func(*registers) if callable(func) else func
            cpu.reg_write(arm.UC_ARM_REG_R0, result or 0)
            cpu.reg_write(arm.UC_ARM_REG_PC, cpu.reg_read(arm.UC_ARM_REG_LR))

        self.cpu.hook_add(uc.UC_HOOK_CODE, on_call, begin=address, end=address)

    def run(self, symbol, *params):
        cpu = self.cpu
        cpu.reg_write(arm.UC_ARM_REG_SP, END - 1024)
        cpu.reg_write(arm.UC_ARM_REG_LR, END)
        for reg, p in zip(REGS, params):
            cpu.reg_write(reg, p)
        for i, p in enumerate(params[4:]):
            self.word(END - 1024 + 4 * i, p)
        cpu.emu_start(self.symbols[symbol], END, timeout=5_000_000, count=12_000_000)
        assert cpu.reg_read(arm.UC_ARM_REG_PC) == END, f"Stopped early in {symbol}"
        return cpu.reg_read(arm.UC_ARM_REG_R0)


@pytest.fixture(params=VERSIONS)
def resident(request):
    return load_resident(request.param)


def load_resident(version):
    path = ROOT / "build/console" / f"rosalina-{version}.elf"
    if not path.is_file():
        pytest.skip("Run make console for ARM CPU tests")
    machine = ARM(path)
    machine.profile = next(
        p
        for p in json.loads((ROOT / "src/three_ds_mcp/releases.json").read_text())
        if p["version"] == version
    )
    return machine


def test_both_displays(resident):
    m = resident
    for offset, top, width, slot in [(0x400, 1, 400, 1), (0x500, 0, 320, 0)]:
        bank = GPU + offset
        m.word(bank + 0x78, slot)
        m.word(bank + 0x68 + slot * 4, 0x18000000)
        for fmt, px, rgb in (
            (0, b"\x42\x21\x96\xf0", b"\xf0\x96\x21"),
            (1, b"\x21\x96\xf0", b"\xf0\x96\x21"),
            (2, struct.pack("<H", (31 << 11) | (25 << 5) | 13), bytes([255, 101, 107])),
            (3, struct.pack("<H", (31 << 11) | (23 << 6) | (13 << 1) | 1), bytes([255, 189, 107])),
            (4, b"\x32\xf9", b"\xff\x99\x33"),
        ):
            stride = len(px) * 240 + 32
            m.word(bank + 0x70, fmt | 64)
            m.word(bank + 0x90, stride)
            m.write(VRAM, px)
            m.write(VRAM + stride * (width - 1) + len(px) * 239, px)
            assert m.run("sample", RAM, top) == 1
            assert m.read(RAM + 3 * width * 239, 3) == rgb
            assert m.read(RAM + 3 * (width - 1), 3) == rgb
        m.word(bank + 0x70, 7)
        assert m.run("sample", RAM, top) == 0
        m.word(bank + 0x70, 1 | 64)
        m.word(bank + 0x90, 719)
        assert m.run("sample", RAM, top) == 0
        m.word(bank + 0x90, 720)
        m.word(bank + 0x68 + slot * 4, 0x185FFF00)
        assert m.run("sample", RAM, top) == 0
    # Wide non-stereoscopic mode reads every other top-screen column.
    m.word(GPU + 0x46C, 0x18000000)
    m.word(GPU + 0x470, 1)
    m.word(GPU + 0x490, 720)
    m.write(VRAM + 2 * 720, b"\xde\xad\xbe")
    assert m.run("sample", RAM, 1) == 1
    assert m.read(RAM + 3 * (400 * 239 + 1), 3) == b"\xbe\xad\xde"


def test_paired_session_and_home(resident):
    m = resident
    key = bytes(range(1, 17))
    m.write(RAM + 16, key)  # player slot
    challenge = bytes(range(16))
    salt = bytes(range(32, 48))
    transcript = MAGIC + challenge + salt
    tape = State(keys=0x7201, x=160, y=120, cx=1000, cy=-1000, rx=1000).pack()
    request = bytes([Op.INPUT]) + tape
    header = struct.pack("<H", len(request))
    ciphertext = encrypt(request, header, bytes(24), derive(key, transcript, 1))
    incoming = bytearray(salt + derive(key, transcript, 0) + header + ciphertext)
    outgoing = bytearray()
    final_words = []
    ticks = iter(range(10_000))
    m.stub("platform_ms", lambda *_: next(ticks))
    m.stub("platform_random", lambda dst, n, *_: m.write(dst, challenge) or 1)
    m.stub("platform_ready", 1)
    m.stub("allowed", 1)
    m.stub("net_poll", lambda fd, write, ms, _: 1 if write or incoming else (0 if ms == 0 else -1))
    m.stub("InputRedirection_DoOrUndoPatches")
    m.stub("srvPublishToSubscriber")
    m.stub(
        "svcConvertVAToPA",
        lambda addr, *_: 0x18000000 if addr == m.symbols["hidData"] else 0x18001000,
    )

    def words():
        return struct.unpack("<4I", m.read(VRAM + 20, 12) + m.read(VRAM + 4096, 4))

    def transfer(fd, write, buf, size):
        if write:
            outgoing.extend(m.read(buf, size))
            final_words.append(words())
        else:
            m.write(buf, bytes(incoming[:size]))
            del incoming[:size]
        return size

    m.stub("net_io", transfer)
    m.run("m3_serve", 17, RAM)
    assert bytes(outgoing[:22]) == transcript[:22]
    del outgoing[:22]
    for i in range(2):
        length = int.from_bytes(outgoing[:2], "little")
        reply = decrypt(
            bytes(outgoing[2 : 18 + length]),
            bytes(outgoing[:2]),
            i.to_bytes(24, "little"),
            derive(key, transcript, 2),
        )
        if not i:
            assert reply[:5] == b"\0\1\1\0\x20"
        else:
            assert reply == b"\0"
        del outgoing[: 18 + length]
    assert not outgoing
    assert final_words[-1] == (0xDFE, 0x017FF7FF, 0x230DD0, 0x27D90681)
    assert words() == (0xFFF, 0x2000000, 0x7FF7FF, 0x80800081)
    assert [args[0] for name, args in m.calls if name == "srvPublishToSubscriber"] == [0x204, 0x205]
    assert [name for name, args in m.calls].count("InputRedirection_DoOrUndoPatches") == 2


@pytest.mark.parametrize(
    "case",
    [
        "fresh",
        "update",
        "low_space",
        "wrong_identity",
        "io_failure",
        "am_refused",
        "finish_refused",
        "changed_stream",
        "disconnect",
        "last_write",
        "opened",
        "state_error",
    ],
)
def test_am_write_path(resident, case):
    m = resident
    app = 0x000400000E735A00
    size = 16128
    version = 13
    info = struct.pack("<QQHBB", app, size, version, 1, 0)
    m.write(RAM, info)
    m.stub("amInit")
    m.stub("amExit")
    m.stub(
        "AM_GetCiaFileInfo",
        lambda media, ptr, *_: m.write(ptr, info if case != "wrong_identity" else bytes(20)),
    )
    m.stub("AM_GetCiaRequiredSpace", lambda ptr, *_: m.word(ptr, size))
    m.stub("disk_space", lambda ptr, *_: m.word(ptr, size - 1 if case == "low_space" else 100000))
    remaining = iter([1, 1, 0]) if case == "disconnect" else iter([1] * 8)
    if case == "last_write":
        remaining = iter([1, 1, 1, 0])
    m.stub("m3_alive", lambda *_: next(remaining))
    m.stub(
        "m3_application",
        lambda ptr, *_: (
            m.write(ptr, struct.pack("<Q", app if case == "opened" else 0))
            or (11 if case == "state_error" else 0)
        ),
    )
    m.stub("AM_StartCiaInstall", lambda media, ptr, *_: m.word(ptr, 7))
    m.stub(
        "AM_StartCiaInstallOverwrite",
        lambda ptr, media, *_: 0xD9000001 if case == "am_refused" else m.word(ptr, 7),
    )
    package = bytes(i % 251 for i in range(size))
    m.write(RAM + 768, hashlib.blake2b(package, digest_size=32).digest())

    def read(handle, offset, out, n):
        assert handle == 3
        fragment = bytearray(package[offset : offset + n])
        if case == "changed_stream" and offset:
            fragment[-1] ^= 1
        m.write(out, bytes(fragment))

    m.stub("disk_read", read)
    m.stub("disk_write", 7 if case == "io_failure" else 0)
    m.stub("AM_FinishCiaInstall", 0xD9000001 if case == "finish_refused" else 0)
    m.stub("AM_CancelCIAInstall")
    rc = m.run("title_install", 3, size, RAM, case != "fresh", 524288, RAM + 512, RAM + 768)
    names = [name for name, args in m.calls]
    assert "AM_DeleteTitle" not in names
    assert rc == {
        "low_space": 8,
        "wrong_identity": 12,
        "io_failure": 7,
        "am_refused": 11,
        "finish_refused": 11,
        "changed_stream": 10,
        "disconnect": 13,
        "last_write": 13,
        "opened": 9,
        "state_error": 9,
    }.get(case, 0)
    assert ("AM_FinishCiaInstall" in names) == (rc == 0 or case == "finish_refused")
    assert ("AM_CancelCIAInstall" in names) == (
        case
        in ("io_failure", "disconnect", "last_write", "opened", "state_error", "changed_stream")
    )
    assert ("AM_StartCiaInstall" in names) == (case == "fresh")
    assert ("AM_StartCiaInstallOverwrite" in names) == (
        case not in ("fresh", "low_space", "wrong_identity")
    )
    if not rc:
        assert [(args[0], args[1], args[3]) for name, args in m.calls if name == "disk_write"] == [
            (7, 0, 8192),
            (7, 8192, size - 8192),
        ]


def test_worker_release_guards(resident):
    m = resident
    profile = m.profile
    version = sum(int(v) << (24 - i * 8) for i, v in enumerate(profile["version"].split(".")))
    major, minor = profile["config"]
    live = {
        0: version,
        1: int(profile["commit"][:8], 16),
        2: major << 16 | minor,
        0x200: 1,
        0x203: 1,
    }

    def system_info(dst, kind, key, _):
        assert kind == 0x10000
        m.write(dst, struct.pack("<Q", live[key]))

    m.stub("svcGetSystemInfo", system_info)
    m.stub("svcWaitSynchronization")
    m.write(m.symbols["isN3DS"], b"\1")
    for k in live:
        m.write(m.symbols["stopped"], b"\0")
        live[k] ^= 1
        m.run("run")
        live[k] ^= 1
        assert m.read(m.symbols["stopped"], 1) == b"\1"
        assert all(name == "svcGetSystemInfo" for name, _ in m.calls)
    m.write(m.symbols["stopped"], b"\0")
    m.run("run")
    assert m.read(m.symbols["stopped"], 1) == b"\0"
    assert m.calls[-1][0] == "svcWaitSynchronization"


def test_manager_exclusion_sleep_and_physical_stop(resident):
    m = resident
    pad = 0x90146000
    m.cpu.mem_map(pad, 4096)
    m.word(pad, 0xFFF)
    tick = iter(range(100, 5000, 100))
    m.stub("platform_ms", lambda *_: next(tick))
    active = 0

    def app(dst, pid, flags, _):
        m.write(dst, struct.pack("<QB7x", active, 1))
        m.word(pid, 42)
        m.word(flags, 0)

    m.stub("PMDBG_GetCurrentAppInfo", app)
    assert m.run("platform_ready") == 1
    for event in ["m3_suspend", "m3_overlay"]:
        m.run(event, 1)
        assert m.run("platform_ready") == 0
        m.run(event, 0)
        assert m.run("platform_ready") == 1
    active = 0x000400000F73D000
    assert m.run("platform_ready") == 0
    active = 0x000400000E735A00
    assert m.run("platform_ready") == 1
    m.word(pad, 0xFFF ^ 0x30C)
    assert m.run("platform_ready") == 0
    m.word(pad, 0xFFF)
    assert m.run("platform_ready") == 0


def test_ambiguous_title_info_does_not_authorize_install(resident):
    m = resident
    app = 0x000400000E735A00
    ids = [app]
    m.stub("amInit")
    m.stub("amExit")
    m.stub("AM_GetTitleInfo", 0xD8E0806A)
    m.stub("AM_GetTitleCount", lambda media, ptr, *_: m.word(ptr, len(ids)))
    m.stub(
        "AM_GetTitleList", lambda ptr, media, count, out: m.write(out, struct.pack("<Q", ids[0]))
    )
    assert m.run("title_info", app & 0xFFFFFFFF, app >> 32, RAM) == 12
    ids[0] += 256
    assert m.run("title_info", app & 0xFFFFFFFF, app >> 32, RAM) == 5
    ids.extend([app] * 1024)
    assert m.run("title_info", app & 0xFFFFFFFF, app >> 32, RAM) == 14
    assert "AM_DeleteTitle" not in m.symbols
    m.stub("AM_DeleteUserTitle")
    assert m.run("title_remove", app & 0xFFFFFFFF, app >> 32) == 0
    assert m.calls[-2][0] == "AM_DeleteUserTitle"
    args = m.calls[-2][1]
    assert args[0] == 1 and args[2:] == [app & 0xFFFFFFFF, app >> 32]


def test_hardware_save_checks_fail_closed(resident):
    m = resident
    app = 0x000400000E735A00
    exists = False
    error = 0
    secure_rc = 0
    capacity = 524288

    def secure(ptr, unused, slot, unique):
        assert slot == 0x1000 and unique == 0xE735A
        m.write(ptr, bytes([exists]))
        return secure_rc

    def archive(ptr, kind, encoding, size):
        assert kind == 0x567890B2 and encoding == 2 and size == 12
        ptr_arg = int.from_bytes(m.read(m.cpu.reg_read(arm.UC_ARM_REG_SP), 4), "little")
        assert m.read(ptr_arg, 12) == struct.pack("<IQ", 1, app)
        if not error:
            m.write(ptr, struct.pack("<Q", 4))
        return error

    m.stub("FSUSER_GetSaveDataSecureValue", secure)
    m.stub("FSUSER_OpenArchive", archive)
    m.stub("FSUSER_CloseArchive")
    m.stub("FSUSER_GetFormatInfo", lambda ptr, *_: m.word(ptr, capacity))

    def check(expected_rc, flags):
        m.write(RAM, bytes(20))
        assert m.run("save_info", app & 0xFFFFFFFF, app >> 32, RAM) == expected_rc
        assert m.read(RAM + 5, 1) == bytes([flags])

    check(0, 1)
    assert int.from_bytes(m.read(RAM + 16, 4), "little") == capacity
    exists = True
    check(0, 3)
    secure_rc = 0xD9000001
    check(0, 5)
    secure_rc = 0
    exists = False
    capacity = 0
    check(0, 5)
    for error in [0xC8804478, 0xC92044FA]:
        check(0, 0)
    error = 0xD9000001
    check(12, 0)


def test_sd_launch_requires_idle_home_and_close_matches_running(resident):
    m = resident
    target = 0x000400000E735A00
    lo = target & 0xFFFFFFFF
    hi = target >> 32
    current = target
    active = 0x101
    medium = 1

    def running(ptr, pid, flags, _):
        m.write(ptr, struct.pack("<QB7x", current, medium))
        m.word(pid, 12)
        m.word(flags, 0)

    def foreground(*_):
        arg = m.read(m.cpu.reg_read(arm.UC_ARM_REG_SP), 4)
        m.word(int.from_bytes(arg, "little"), active)

    m.stub("PMDBG_GetCurrentAppInfo", running)
    m.stub("APT_GetAppletManInfo", foreground)
    m.stub("APT_PrepareToDoApplicationJump")
    m.stub("APT_DoApplicationJump")
    m.stub("PMAPP_TerminateTitle")
    assert m.run("title_launch", lo, hi) == 9
    assert m.run("title_close", lo + 256, hi) == 6
    medium = 2
    assert m.run("title_close", lo, hi) == 6
    medium = 1
    assert m.run("title_close", lo, hi) == 0
    assert m.calls[-1] == ("PMAPP_TerminateTitle", [lo, hi, 3000000000, 0])
    current = 0
    active = 0x401
    assert m.run("title_launch", lo, hi) == 9
    active = 0x101
    assert m.run("title_launch", lo, hi) == 0
    assert m.calls[-2][0] == "APT_PrepareToDoApplicationJump"
    assert m.calls[-2][1][2:] == [lo, hi]
    assert m.calls[-1][0] == "APT_DoApplicationJump"
    assert m.calls[-1][1][1] == 0x300


def test_arm_compression_including_raw_fallback(resident):
    import random

    from three_ds_mcp.vision import unpack_rgb

    m = resident
    rng = random.Random(1907)
    for data in (
        b"abc",
        b"xyz" * 256,
        rng.randbytes(3 * 4100),
        b"aBc" * 12345,
        b"".join(rng.randbytes(3) * rng.randint(1, 6) for _ in range(3520)),
    ):
        m.write(RAM, data)
        pos = 0
        records = []
        while pos < len(data):
            m.write(RAM + 0x40000, b"\xfe" * 8192)
            length = m.run("m3_pack_rgb", RAM + 0x40000, RAM + pos, len(data) - pos, RAM + 0x50000)
            used = struct.unpack("<I", m.read(RAM + 0x50000, 4))[0]
            assert (
                0 < used <= len(data) - pos and used % 3 == 0 and 1 < length <= min(8191, used + 1)
            )
            assert m.read(RAM + 0x40000 + 8191, 1) == b"\xfe"
            records.append(m.read(RAM + 0x40000, length))
            pos += used
        assert unpack_rgb(records, len(data)) == data


def test_installed_application_label(resident):
    m = resident
    app = 0x000400000EA00500
    lang = 7
    label = "Prueba".encode("utf-16le").ljust(512, b"\0")

    def open_file(ptr, kind, path_kind, path_size):
        assert (kind, path_kind, path_size) == (0x2345678A, 2, 16)
        stack = m.cpu.reg_read(arm.UC_ARM_REG_SP)
        desc, kind, size, icon, flags, attrs = struct.unpack("<6I", m.read(stack, 24))
        assert m.read(desc, 16) == struct.pack("<QII", app, 1, 0)
        assert (kind, size, flags, attrs) == (2, 20, 1, 0)
        assert m.read(icon, 20) == struct.pack("<III4sI", 0, 0, 2, b"icon", 0)
        m.word(ptr, 171)

    def read_file(f, offset, buf, size):
        assert f == 171
        if offset == 0:
            assert size == 4
            m.write(buf, b"SMDH")
        else:
            assert (offset, size) == (8 + 512 * lang, 512)
            m.write(buf, label)

    m.stub("FSUSER_OpenFileDirectly", open_file)
    m.stub("disk_read", read_file)
    m.stub("disk_close")
    assert m.run("title_label", app & 0xFFFFFFFF, app >> 32, lang, RAM) == 1
    assert m.read(RAM, 512) == label


@pytest.fixture
def manager():
    path = ROOT / "build/console/3ds-mcp.elf"
    if not path.exists():
        pytest.skip("Build the manager CIA first")
    return ARM(path)


@pytest.mark.parametrize("version", VERSIONS)
def test_arm_manager_detects_release_and_rejects_drift(manager, version):
    m = manager
    profiles = json.loads((ROOT / "src/three_ds_mcp/releases.json").read_text())
    index = VERSIONS.index(version)
    profile = profiles[index]
    config = profile["config"]
    expected = sum(int(n) << (24 - i * 8) for i, n in enumerate(version.split(".")))
    live = {
        0: expected,
        1: int(profile["commit"][:8], 16),
        2: config[0] << 16 | config[1],
        0x200: 1,
        0x203: 1,
    }
    path = "sdmc:/boot.firm".encode("utf-16le") + bytes(2)
    model = 4
    allow_hash = True
    digest = bytes.fromhex(profile["firm_blake2b"])

    def query(ptr, kind, field, _):
        assert kind == 0x10000
        if field >= 0x400:
            assert field in (0x400, 0x408, 0x410, 0x418)
            m.write(ptr, path[field - 0x400 : field - 0x400 + 8])
        else:
            m.write(ptr, struct.pack("<Q", live[field]))

    def boot(file, signature, *_):
        assert m.read(file, 16) == b"sdmc:/boot.firm\0"
        assert m.read(signature, 32) == digest
        return int(allow_hash)

    m.stub("svcGetSystemInfo", query)
    m.stub("cfguInit")
    m.stub("cfguExit")
    m.stub("CFGU_GetSystemModel", lambda ptr, *_: m.write(ptr, bytes([model])))
    m.stub("m3_hash_matches", boot)
    m.write(m.symbols["romfs"], b"\1")
    assert m.run("detect") == 0
    chosen = struct.unpack("<I", m.read(m.symbols["selected"], 4))[0]
    assert chosen == m.symbols["releases"] + index * 88
    label, resource = struct.unpack("<2I", m.read(chosen, 8))
    assert m.read(label, len(version) + 1) == version.encode() + b"\0"
    source = f"romfs:/rosalina-{version}.cxi".encode() + b"\0"
    assert m.read(resource, len(source)) == source
    for field, code in ((0, 10), (1, 11), (2, 11), (0x200, 1), (0x203, 1)):
        live[field] ^= 1
        assert m.run("detect") == code
        assert m.read(m.symbols["selected"], 4) == bytes(4)
        live[field] ^= 1
    model = 2
    assert m.run("detect") == 1
    model = 4
    allow_hash = False
    assert m.run("detect") == 12
    allow_hash = True
    path = "sdmc:/old1.firm".encode("utf-16le") + bytes(2)
    assert m.run("detect") == 14
    m.write(m.symbols["romfs"], b"\0")
    assert m.run("detect") == 2


def test_manager_arm_menu_needs_explicit_confirmation(manager):
    m = manager
    for name in (
        "gfxInitDefault",
        "consoleInit",
        "consoleSelect",
        "consoleClear",
        "aptHook",
        "aptUnhook",
        "aptSetHomeAllowed",
        "aptSetSleepAllowed",
        "romfsMountSelf",
        "romfsUnmount",
        "memalign",
        "detect",
        "gspWaitForEvent",
        "hidScanInput",
        "osGetTime",
        "gfxExit",
        "m3_prepare",
        "m3_enable",
        "m3_disable",
        "m3_rollback",
        "m3_uninstall",
        "m3_resume",
        "m3_recover",
        "APT_HardwareResetAsync",
        "psInit",
        "psExit",
    ):
        m.stub(name)
    A, B, X, Y, L, R, START, SELECT, RIGHT, UP, DOWN = 1, 2, 1024, 2048, 512, 256, 8, 4, 16, 64, 128
    # Cancel install and removal once, then test role selection, key display,
    # disable, rollback, recover, resume, remove and reboot.
    stream = iter(
        [
            A,
            B,
            L | R | X,
            B,
            A,
            A,
            B,
            RIGHT,
            Y,
            A,
            B,
            UP,
            B,
            DOWN,
            A,
            X,
            A,
            L,
            A,
            R,
            A,
            L | A,
            A,
            L | R | X,
            A,
            SELECT,
            A,
            START,
        ]
    )
    states = []
    keys = []
    buttons = 0

    def step(*_):
        nonlocal buttons
        buttons = next(stream)
        return 1

    def save(path, buf, n, _):
        assert n == 64 and m.read(path, 16) == b"sdmc:/luma/3ds-m"
        keys.append(m.read(buf, 64))
        return 1

    def generate(ptr, n, *_):
        assert n == 16
        m.write(ptr, bytes([len(keys) + 1]) * 16)

    m.stub("aptMainLoop", step)
    m.stub("hidKeysDown", lambda *_: buttons)
    m.stub("hidKeysHeld", lambda *_: buttons)
    m.stub("draw", lambda _, pending, reveal, _unused: states.append((pending, reveal)))
    m.stub("m3_present", lambda *_: int(bool(keys)))
    m.stub("m3_read", lambda _, ptr, n, _unused: m.write(ptr, keys[-1]) or 1)
    m.stub("m3_save", save)
    m.stub("PS_GenerateRandomBytes", generate)
    assert m.run("main") == 0
    actions = [
        name
        for name, args in m.calls
        if name
        in (
            "m3_enable",
            "m3_disable",
            "m3_rollback",
            "m3_uninstall",
            "m3_resume",
            "m3_recover",
            "APT_HardwareResetAsync",
        )
    ]
    assert next(args[1] for name, args in m.calls if name == "aptHook") == m.symbols["on_apt"]
    assert "aptUnhook" in [name for name, _ in m.calls]
    assert actions == [
        "m3_enable",
        "m3_disable",
        "m3_rollback",
        "m3_recover",
        "m3_resume",
        "m3_uninstall",
        "APT_HardwareResetAsync",
    ]
    assert [p for p, r in states if p != 0xFFFFFFFF] == [0, 5, 0, 1, 2, 3, 4, 6, 8, 5, 7]
    assert sum(r for p, r in states) == 3
    assert keys[0] == keys[2] == bytes(16) + b"\1" * 16 + bytes(32)
    assert keys[1] == bytes(16) + b"\1" * 16 + b"\2" * 16 + bytes(16)
    assert [args[0] for name, args in m.calls if name == "aptSetSleepAllowed"] == [0, 1] * 9


def test_arm_save_export_restore_and_live_layout_guards(resident):
    """Execute the linked FS archive walker, staging checks and restore commit path."""
    import hashlib

    from three_ds_mcp.protocol import Op
    from three_ds_mcp.saves import parse_save

    m = resident
    app = 0x000400000E735A00
    title = f"{app:016x}"
    capacity = 0x80000
    live = bytearray(b"marker-v1")
    source = b""
    active = 0
    dirs = {}
    writes = []
    commits = []
    records = []
    secure = False
    fail_write = False
    fail_commit = False

    def stack(n):
        return struct.unpack(f"<{n}I", m.read(m.cpu.reg_read(arm.UC_ARM_REG_SP), 4 * n))

    def open_dir(out, _, lo, hi):
        assert (lo, hi) == (17, 0)
        kind, n, pointer = stack(3)
        assert kind & 0xFF == 3  # FS_PathType is an 8-bit enum with trailing padding.
        name = m.read(pointer, n)
        assert name in (b"/\0", b"/slot\0")
        root = name == b"/\0"
        handle = 30 if root else 31
        dirs[handle] = iter(
            [("slot", 1, 0), ("empty", 0, 0)] if root else [("save.bin", 0, len(live))]
        )
        m.word(out, handle)

    def read_dir(handle, count, maximum, ptr):
        assert maximum == 1
        item = next(dirs[handle], None)
        m.word(count, int(item is not None))
        if item:
            name, attr, size = item
            entry = name.encode("utf-16le").ljust(540, b"\0") + struct.pack("<IQ", attr, size)
            m.write(ptr, entry)

    def open_file(out, _, lo, hi):
        assert (lo, hi) == (17, 0)
        kind, n, ptr, flags, attrs = stack(5)
        assert (kind & 0xFF, attrs) == (3, 0)
        name = m.read(ptr, n)
        assert name in (b"/slot/save.bin\0", b"/empty\0")
        assert flags in (1, 2)
        m.word(out, 8 if name == b"/empty\0" else 7)

    def read(handle, offset, ptr, n):
        assert handle in (7, 9)
        data = (source if handle == 9 else live)[offset : offset + n]
        if len(data) != n:
            return 7
        m.write(ptr, bytes(data))

    def write(handle, offset, ptr, n):
        assert (handle, offset, n) == (7, 0, len(live))
        if fail_write:
            return 7
        writes.append(m.read(ptr, n))
        live[:] = writes[-1]

    def commit(lo, hi, action, ptr):
        assert (lo, hi, action, ptr) == (17, 0, 0, 0)
        commits.append(bytes(live))
        if fail_commit:
            return 0xD9000001

    def stage(file, length, *_):
        m.word(file, 9)
        m.write(length, struct.pack("<Q", len(source)))

    def identify(lo, hi, out, _):
        assert lo | hi << 32 == app
        m.write(out, struct.pack("<QQHBB", app, 0x80000, 2, 1, 0))

    def request(op, payload):
        m.write(RAM, payload)
        return m.run("save_command", op, RAM, len(payload))

    def export():
        records.clear()
        assert request(Op.SAVE_EXPORT, struct.pack("<Q", app)) == 0
        data = b"".join(records)
        return data, parse_save(data, title)

    m.stub("title_info", identify)
    m.stub("platform_status", lambda out, *_: m.write(out, struct.pack("<Q", active)))
    m.stub("m3_alive", 1)
    m.stub("m3_more", lambda p, n, *_: records.append(m.read(p, n)) or 1)
    m.stub("m3_restore_open", stage)
    m.stub("disk_read", read)
    m.stub("disk_write", write)
    m.stub("disk_close")
    m.stub("FSUSER_GetSaveDataSecureValue", lambda out, *_: m.write(out, bytes([secure])))
    m.stub("FSUSER_OpenArchive", lambda ptr, *_: m.write(ptr, struct.pack("<Q", 17)))
    m.stub("FSUSER_GetFormatInfo", lambda ptr, *_: m.word(ptr, capacity))
    m.stub("FSUSER_ControlArchive", commit)
    m.stub("FSUSER_CloseArchive")
    m.stub("FSUSER_OpenDirectory", open_dir)
    m.stub("FSDIR_Read", read_dir)
    m.stub("FSDIR_Close")
    m.stub("FSUSER_OpenFile", open_file)

    first, report = export()
    assert report["present"] and not report["uncertain"] and report["capacity"] == capacity
    assert [e["path"] for e in report["entries"]] == ["slot", "slot/save.bin", "empty"]
    assert report["entries"][1]["sha256"] == hashlib.sha256(live).hexdigest()
    source = first[:-32]
    live[:] = b"marker-v2"
    second, _ = export()
    command = struct.pack("<QH", app, 2) + second[-32:] + first[-32:] + b"YES!"
    assert request(Op.SAVE_RESTORE, command[:-1] + b"?") == 2
    assert request(Op.SAVE_RESTORE, command[:8] + b"\1" + command[9:]) == 15
    active = app
    assert request(Op.SAVE_RESTORE, command) == 9
    active = 0
    secure = True
    assert request(Op.SAVE_RESTORE, command) == 12
    secure = False
    source = source.replace(b"save.bin", b"evil.bin")
    assert request(Op.SAVE_RESTORE, command) == 12
    source = first[:-32]
    live[0] = ord("!")
    assert request(Op.SAVE_RESTORE, command) == 6
    live[0] = ord("m")
    fail_write = True
    assert request(Op.SAVE_RESTORE, command) == 7
    assert not writes and not commits and live == b"marker-v2"
    fail_write = False
    assert request(Op.SAVE_RESTORE, command) == 0
    assert writes == commits == [b"marker-v1"]
    assert export()[0] == first
    live[:] = b"marker-v2"
    fail_commit = True
    assert request(Op.SAVE_RESTORE, command) == 11


def prepare_worker(m):
    """Present a matching official SD boot and completed HID initialization."""
    profile = m.profile
    live = {
        0: sum(int(n) << (24 - i * 8) for i, n in enumerate(profile["version"].split("."))),
        1: int(profile["commit"][:8], 16),
        2: profile["config"][0] << 16 | profile["config"][1],
        0x200: 1,
        0x203: 1,
    }
    m.stub("svcGetSystemInfo", lambda dst, kind, key, _: m.write(dst, struct.pack("<Q", live[key])))
    m.write(m.symbols["isN3DS"], b"\1")
    m.write(m.symbols["isHidInitialized"], b"\1")


def test_resident_rebinds_after_network_and_manager_changes(resident):
    """Run the actual release worker loop with a sequence of OS/network states."""
    m = resident
    prepare_worker(m)
    # Values in network byte order as returned by socGethostid.
    stations = [0, 0, 0, 0, 0x0201A8C0, 0x0301A8C0, 0, 0x0401A8C0, 0x0501A8C0]
    index = -1
    connected = False
    stopped = False
    accepted = []
    sockets = []
    keys = []

    m.word(m.symbols["preTerminationEvent"], 19)

    def sleep(event, _, lo, hi):
        nonlocal index, connected, stopped
        assert event == 19 and lo == 1_000_000_000 and not hi
        index += 1
        connected = False
        stopped = False
        if index == len(stations) - 1:
            return 0  # Sticky pre-termination event.
        return 0x09401BFE  # RD_TIMEOUT

    def registered(out, name, *_):
        assert m.read(name, 6) in (b"soc:U\0", b"ps:ps\0")
        m.write(out, bytes([index != 0]))

    def credentials(ptr, *_):
        if index == 2:
            return 0
        m.write(ptr, bytes([index]) * 64)
        keys.append(ptr)
        return 1

    def bind(fd, ptr, n, _):
        assert n == 16
        family, port, ip = struct.unpack("<HHI", m.read(ptr, 8))
        assert (family, port) == (2, 0x4B44)
        sockets.append((fd, ip))

    def poll(ptr, n, ms, _):
        assert n == 2 and ms == 150
        assert struct.unpack("<6I", m.read(ptr, 24)) == (10, 1, 0, 11, 1, 0)
        m.word(ptr + 8, 1)
        return 1

    def serve(fd, ptr, *_):
        nonlocal connected, stopped
        assert fd == 12 and m.read(ptr, 64) == bytes([index]) * 64
        assert not connected
        connected = True
        accepted.append(index)
        if index == 5:
            stopped = True  # e.g. the user closed the lid or opened the overlay

    m.stub("svcWaitSynchronization", sleep)
    m.stub("platform_ready", lambda *_: int(not stopped))
    m.stub("allowed", lambda *_: int(index != 1))
    m.stub("srvIsServiceRegistered", registered)
    m.stub("m3_sd_open", credentials)
    m.stub("m3_sd_close")
    m.stub("miniSocInit", lambda *_: 0xD9000111 if index == 3 else 0)
    m.stub("miniSocExit")
    m.stub("socGethostid", lambda *_: stations[index] + int(connected))
    m.stub("socSocket", lambda protocol, kind, *_: 9 + kind)
    m.stub("socSetsockopt")
    m.stub("socBind", bind)
    m.stub("socListen")
    m.stub("socPoll", poll)
    m.stub("socAccept", 12)
    m.stub("m3_serve", serve)
    m.stub("socClose")
    m.run("run")
    assert accepted == [4, 5, 7]
    assert sockets == [s for i in accepted for s in [(10, stations[i]), (11, 0)]]
    assert [args[0] for name, args in m.calls if name == "socClose"] == [12, 11, 10] * 3
    assert sum(name == "m3_sd_close" for name, _ in m.calls) == 5
    assert sum(name == "miniSocExit" for name, _ in m.calls) == 4
    assert m.read(keys[-1], 64) == bytes(64)


def test_arm_hbldr_target_args_and_host_identity(resident):
    m = resident
    shared = 0x1FF81000
    m.cpu.mem_map(shared, 4096)
    host = 0x000400000D921E00
    m.write(RAM, b"apps/demo.3dsx\0")
    tls = RAM + 0x4000
    m.cpu.cpr_write(15, 0, 13, 0, 3, 0, False, tls)
    ipc = tls + 0x80
    code = 0
    commands = []
    outputs = []

    def connect(ptr, name, *_):
        assert m.read(name, 7) == b"hb:ldr\0"
        m.word(ptr, 61)

    def send(handle, *_):
        assert handle == 61
        head, desc, ptr = struct.unpack("<3I", m.read(ipc, 12))
        assert (head, desc & 0x3FFF) in ((0x30002, 0x402), (0x20002, 2))
        commands.append((head >> 16, m.read(ptr, desc >> 14)))
        m.word(ipc + 4, 0)

    m.stub("idle")
    m.stub("title_info")
    m.stub("svcConnectToPort", connect)
    m.stub("svcSendSyncRequest", send)
    m.stub("svcCloseHandle")
    m.stub("title_launch", lambda *_: code)
    m.stub("m3_more", lambda ptr, n, *_: outputs.append(m.read(ptr, n)) or 1)
    for id, enable in [(host, 0), (0x0004001000021100, 1), (0x000400000F73D000, 1)]:
        m.write(shared + 0x800, struct.pack("<QQB", id, host, enable))
        assert m.run("title_run", RAM) == 12
    assert not commands
    m.write(shared + 0x800, struct.pack("<QQB", host, 0, 1))
    assert m.run("title_run", RAM) == 0
    path = b"/3ds/3ds-mcp/apps/demo.3dsx\0"
    argv = (struct.pack("<I", 1) + b"sdmc:" + path).ljust(0x400, b"\0")
    assert commands == [(3, argv), (2, path)]
    assert outputs == [struct.pack("<Q", host)]
    code = 9
    assert m.run("title_run", RAM) == 9
    assert commands[-1] == (2, b"\0")
    assert len(outputs) == 1


def test_arm_manager_hides_keys_and_cancels_on_suspend(manager):
    m = manager
    m.stub("consoleSelect")
    m.stub("consoleClear")
    for event in (0, 2, 4):
        m.write(m.symbols["reset_menu"], b"\0")
        m.calls.clear()
        m.run("on_apt", event, 0)
        assert [args[0] for name, args in m.calls if name == "consoleSelect"] == [
            m.symbols["top"],
            m.symbols["bottom"],
        ]
        assert [name for name, _ in m.calls].count("consoleClear") == 2
        assert m.read(m.symbols["reset_menu"], 1) == b"\1"


def test_arm_rechecks_application_after_slow_verification(resident):
    m = resident
    app = 0x000400000E735A00
    current = struct.pack("<QQHBB", app, 3210, 41, 1, 0)
    m.write(RAM, current)

    def info(lo, hi, dst, _):
        assert lo | (hi << 32) == app
        if result == 0:
            m.write(dst, live)
        return result

    m.stub("title_info", info)
    result = 5
    assert m.run("unchanged", app & 0xFFFFFFFF, app >> 32, 0) == 0
    assert m.run("unchanged", app & 0xFFFFFFFF, app >> 32, RAM) == 5
    result = 11
    assert m.run("unchanged", app & 0xFFFFFFFF, app >> 32, 0) == 11
    result = 0
    live = current
    assert m.run("unchanged", app & 0xFFFFFFFF, app >> 32, 0) == 6
    assert m.run("unchanged", app & 0xFFFFFFFF, app >> 32, RAM) == 0
    for offset in (0, 8, 16, 18):
        live = bytearray(current)
        live[offset] ^= 1
        live = bytes(live)
        assert m.run("unchanged", app & 0xFFFFFFFF, app >> 32, RAM) == 6


def test_sample_arm_reads_application_hid_and_reports_missing_channels():
    from examples.controller import KEYMAP, STEPS
    from three_ds_mcp.actions import PAD, compile_sequence

    elf = ROOT / "build/console/sample-v1.elf"
    if not elf.exists():
        pytest.skip("Build the sample for the application-side HID test")
    m = ARM(elf)
    for name in [
        "gfxInitDefault",
        "consoleInit",
        "printf",
        "puts",
        "gspWaitForEvent",
        "hidScanInput",
        "m3sdk_poll",
        "m3sdk_exit",
        "gfxExit",
        "m3sdk_log",
    ]:
        m.stub(name)
    m.stub("svcGetProcessInfo", 0xD9000111)
    m.stub("m3sdk_init", 1)
    events = []
    state = State()

    def step(*_):
        nonlocal state
        if not events:
            return 0
        state = events.pop(0)
        return 1

    def held(*_):
        return state.keys & 0xFFF | (state.keys & 0x3000) << 2 | (1 << 20 if state.x >= 0 else 0)

    m.stub("aptMainLoop", step)
    m.stub("hidKeysHeld", held)
    m.stub("hidKeysDown", held)

    def coords(ptr, x, y):
        m.write(ptr, struct.pack("<hh", x, y))

    m.stub("hidTouchRead", lambda ptr, *_: coords(ptr, max(0, state.x), max(0, state.y)))
    m.stub("hidCircleRead", lambda ptr, *_: coords(ptr, state.cx // 7, state.cy // 7))
    m.stub("irrstCstickRead", lambda ptr, *_: coords(ptr, state.rx // 7, state.ry // 7))

    def check():
        m.write(RAM, b"pad_check\0")
        return m.run("run_test", RAM, RAM + 32)

    def play():
        assert m.run("main") == 0 and not events

    assert check() == 127
    tape, _, _ = compile_sequence(STEPS, State())
    for frame in PAD.iter_unpack(tape):
        events.append(State(*frame[:-1]))
    play()
    assert check() == 64
    for key in "M3DS":
        x, y = KEYMAP[key]
        events.extend([State(x=x, y=y)] * 3 + [State()])
    play()
    assert check() == 0
    m.write(RAM, b"pad_reset\0")
    assert m.run("run_test", RAM, RAM + 32) == 0 and check() == 127
    # Discrete taps must not pass as a continuous drag.
    for x in (40, 140, 280):
        events.extend((State(x=x, y=68), State()))
    play()
    assert check() == 127


def test_pretermination_signals_worker_before_join_and_retry(resident):
    m = resident
    m.word(m.symbols["preTerminationEvent"], 19)
    m.word(m.symbols["worker"], 23)
    m.stub("svcSignalEvent")
    attempts = iter([0xD8E007FF, 0])
    m.stub("svcWaitSynchronization", lambda *_: next(attempts))
    m.stub("svcCloseHandle")
    m.run("m3_stop")
    assert m.read(m.symbols["preTerminationRequested"], 1) == b"\1"
    assert m.read(m.symbols["menuShouldExit"], 1) == b"\1"
    assert [name for name, _ in m.calls] == ["svcSignalEvent", "svcWaitSynchronization"]
    assert m.calls[0][1][0] == 19 and m.calls[1][1][0] == 23
    assert m.calls[1][1][2:] == [300000000, 0]
    m.run("m3_stop")
    assert [name for name, _ in m.calls[2:]] == ["svcWaitSynchronization", "svcCloseHandle"]
    assert m.read(m.symbols["worker"], 4) == bytes(4)


def test_menu_restore_keeps_network_paused(resident):
    m = resident
    m.word(m.symbols["menuRefCount"], 1)
    m.run("m3_overlay", 1)
    states = []

    def paused(*_):
        states.append(m.read(m.symbols["overlay"], 1))

    for name in [
        "svcSleepThread",
        "Draw_Lock",
        "Draw_RestoreFramebuffer",
        "Draw_FreeFramebufferCache",
        "svcKernelSetState",
        "Draw_Unlock",
    ]:
        m.stub(name, paused)
    m.run("menuLeave")
    assert states == [b"\1"] * 5 + [b"\0"]
