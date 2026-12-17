"""Connect the real SDK to one complete linked ARM session through loopback.

The sockets, SDK, crypto, dispatch, scheduling, frame conversion, hash checks,
archive traversal, CIA parser and service wrappers run as built. The OS, SD
and AM below are in-memory test doubles. No hardware timing is inferred.
"""

from __future__ import annotations

import os
import select
import socket
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import pytest
from test_arm import END, GPU, RAM, ROOT, VERSIONS, VRAM, arm, load_resident, prepare_worker

from three_ds_mcp import Console, Error
from three_ds_mcp.protocol import PORT, discover

SAVE_BYTES = b"sample save" * 875
APP = 0x000400000E735A00
TITLE = f"{APP:016x}"
SAVE = 17
SD = 19
CIA = 99
MISSING = 0xC8804478


def stack(m, n):
    return struct.unpack(f"<{n}I", m.read(m.cpu.reg_read(arm.UC_ARM_REG_SP), 4 * n))


@pytest.mark.parametrize("version", VERSIONS)
def test_sdk_discovery_through_arm_worker(version):
    """Bridge UDP service calls from the linked worker to a loopback-only socket."""
    m = load_resident(version)
    prepare_worker(m)
    tls = RAM + 0x4000
    m.cpu.cpr_write(15, 0, 13, 0, 3, 0, False, tls)
    m.word(m.symbols["miniSocHandle"], 42)
    ipc = tls + 0x80
    waits = iter([0x09401BFE, 0])  # One worker iteration then termination.
    m.stub("svcWaitSynchronization", lambda *_: next(waits))
    m.stub("allowed", 1)
    m.stub("srvIsServiceRegistered", lambda out, *_: m.write(out, b"\1"))
    m.stub("m3_sd_open", 1)
    m.stub("m3_sd_close")
    m.stub("miniSocInit")
    m.stub("miniSocExit")
    m.stub("socGethostid", 0x0100007F)
    m.stub("socSetsockopt")
    m.stub("socListen")
    m.stub("socClose")
    received = []
    sent = []
    bound = {}
    bad = [b"M3F?\2\0" + bytes(16), b"M3F?\1\0" + bytes(15), b"M3F?\1\0" + bytes(17)]
    m.stub("platform_ready", lambda *_: int(len(received) <= len(bad)))

    def sync(handle, *_):
        assert handle == 42
        words = struct.unpack("<11I", m.read(ipc, 44))
        cmd, first, n = words[:3]
        desc, data, addr_desc, addr = struct.unpack("<4I", m.read(ipc + 0x100, 16))
        if cmd == 0x200C2:  # socket
            assert first == 2 and n in (1, 2) and words[3] == 0
            result = 9 + n
        elif cmd == 0x50084:  # bind
            assert n == 8 and words[5] == n << 14 | 2
            bound[first] = m.read(words[6], n)
            result = 0
        elif cmd == 0x140084:  # poll with both descriptors
            assert (first, n, desc, data) == (2, 150, 24 << 14 | 2, words[6])
            assert struct.unpack("<6I", m.read(data, 24)) == (10, 1, 0, 11, 1, 0)
            assert select.select([udp], [], [], 1)[0]
            m.word(data + 20, 1)
            result = 1
        elif cmd == 0x80102:  # recvfrom
            assert first == 11 and n == 23 and words[3:6] == (4, 28, 0x20)
            assert desc == n << 14 | 2 and addr_desc == 28 << 14 | 2
            packet, (host, port) = udp.recvfrom(n)
            m.write(data, packet)
            m.write(addr, struct.pack("!BBH4s", 8, 2, port, socket.inet_aton(host)))
            received.append(packet)
            result = len(packet)
        else:  # sendto
            assert cmd == 0xA0106 and first == 11 and n == 22 and words[3:6] == (4, 8, 0x20)
            assert words[7] == n << 14 | 0x802 and words[9] == 8 << 14 | 0x402
            size, family, port, ip = struct.unpack("!BBH4s", m.read(words[10], 8))
            assert (size, family, ip) == (8, 2, socket.inet_aton("127.0.0.1"))
            reply = m.read(words[8], n)
            sent.append(reply)
            result = udp.sendto(reply, ("127.0.0.1", port))
        m.write(ipc + 4, struct.pack("<II", 0, result))

    m.stub("svcSendSyncRequest", sync)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp, ThreadPoolExecutor(1) as pool:
        udp.bind(("127.0.0.1", 0))
        udp.settimeout(1)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            for packet in bad:
                sender.sendto(packet, udp.getsockname())
            peers = pool.submit(discover, udp.getsockname()[1], 0.5, "127.0.0.1")
            m.run("run")
            assert peers.result(timeout=2) == ["127.0.0.1"]
    prefix = struct.pack("!BBH", 8, 2, PORT)
    assert bound == {10: prefix + socket.inet_aton("127.0.0.1"), 11: prefix + bytes(4)}
    assert received[:-1] == bad
    assert sent == [b"M3F!\1\0" + received[-1][6:]]


class Services:
    def __init__(self, m, package):
        self.m = m
        self.package = package
        self.version = 1
        self.running = 0
        self.live = bytearray(SAVE_BYTES)
        self.files = {}
        self.open = {}
        self.commits = 0
        self.secure = False
        self.pad = []
        self.tamper = True
        self.cancelled = False
        m.cpu.mem_map(0x1FF80000, 0x2000)
        m.cpu.mem_map(0x90146000, 4096)
        m.word(0x90146000, 0xFFF)
        m.cpu.mem_map(0x0C000000, 0x80000)
        for bank, offset, width, bgr in [
            (GPU + 0x400, 0, 400, b"\x11\x22\x33"),
            (GPU + 0x500, 0x50000, 320, b"\x44\x55\x66"),
        ]:
            m.word(bank + 0x68, 0x18000000 + offset)
            m.word(bank + 0x70, 65)
            m.word(bank + 0x90, 720)
            m.write(VRAM + offset, bgr * (width * 240))
        m.stub("svcControlMemoryEx", lambda out, addr, *_: m.word(out, addr))
        m.stub("svcControlMemory")
        m.stub("PMDBG_GetCurrentAppInfo", self.app)
        m.stub(
            "APT_GetAppletManInfo",
            lambda *_: m.word(stack(m, 1)[0], 0x300 if self.running else 0x101),
        )
        m.stub("APT_PrepareToDoApplicationJump")
        m.stub("APT_DoApplicationJump", lambda *_: setattr(self, "running", APP))
        m.stub("PMAPP_TerminateTitle", lambda *_: setattr(self, "running", 0))
        m.stub("ptmuInit", 0xD9000001)
        m.stub("InputRedirection_DoOrUndoPatches")
        m.stub(
            "m3_redirect", lambda ptr, *_: self.pad.append(struct.unpack("<4I", m.read(ptr, 16)))
        )
        m.stub("amInit")
        m.stub("amExit")
        m.stub("AM_GetTitleCount", lambda _, out, *args: m.word(out, int(bool(self.version))))
        m.stub("AM_GetTitleList", lambda count, media, n, ptr: m.write(ptr, struct.pack("<Q", APP)))
        m.stub("AM_GetTitleInfo", self.title)
        m.stub(
            "AM_GetTitleProductCode",
            lambda *_: m.write(stack(m, 1)[0], b"CTR-P-M3SV".ljust(16, b"\0")),
        )
        m.stub("AM_GetCiaFileInfo", self.cia)
        m.stub(
            "AM_GetCiaRequiredSpace", lambda ptr, *_: m.write(ptr, struct.pack("<Q", len(package)))
        )
        m.stub("AM_StartCiaInstallOverwrite", self.start)
        m.stub("AM_FinishCiaInstall", self.finish)
        m.stub("AM_CancelCIAInstall", self.cancel)
        m.stub("AM_DeleteUserTitle", self.remove)
        m.write(m.symbols["sd"], struct.pack("<Q", SD))
        m.stub(
            "FSUSER_GetSdmcArchiveResource",
            lambda out, *_: m.write(out, struct.pack("<4I", 512, 4096, 512000, 256000)),
        )
        m.stub("FSUSER_GetSaveDataSecureValue", lambda out, *_: m.write(out, bytes([self.secure])))
        m.stub("FSUSER_GetFormatInfo", lambda ptr, *_: m.word(ptr, 512 << 10))
        m.stub("FSUSER_OpenArchive", lambda ptr, *_: m.write(ptr, struct.pack("<Q", SAVE)))
        m.stub("FSUSER_ControlArchive", self.commit)
        m.stub("FSUSER_CloseArchive")
        m.stub("FSUSER_OpenDirectory", self.directory)
        m.stub("FSDIR_Read", self.next_entry)
        m.stub("FSDIR_Close")
        m.stub("FSUSER_OpenFileDirectly", MISSING)  # Optional SMDH absent.
        m.stub("FSUSER_CreateFile", self.create)
        m.stub("FSUSER_OpenFile", self.open_file)
        m.stub(
            "FSFILE_GetSize",
            lambda handle, ptr, *_: m.write(ptr, struct.pack("<Q", len(self.open[handle]))),
        )
        m.stub("FSFILE_Close", self.close)
        m.stub("FSFILE_Read", self.read)
        m.stub("FSFILE_Write", self.write)
        m.stub("disk_delete", self.delete)
        m.stub("disk_rename", self.rename)
        m.stub("disk_mkdir")

    def app(self, out, pid, flags, _):
        self.m.write(out, struct.pack("<QB7x", self.running, 1))
        self.m.word(pid, 31)
        self.m.word(flags, 0)

    def descriptor(self, out, version):
        self.m.write(out, struct.pack("<QQH6x", APP, len(self.package), version))

    def title(self, media, count, ids, out):
        assert media == count == 1 and self.m.read(ids, 8) == struct.pack("<Q", APP)
        if not self.version:
            return MISSING
        self.descriptor(out, self.version)

    def cia(self, media, out, file, _):
        assert media == 1 and self.open[file] == self.package
        self.descriptor(out, 2)
        self.staged = self.open[file]

    def start(self, out, media, *_):
        assert self.version == 1 and media == 1 and not self.running
        if self.tamper:
            self.staged[-1] ^= 1  # Simulate a different local writer after the preflight.
        self.open[CIA] = bytearray()
        self.m.word(out, CIA)

    def cancel(self, handle, *_):
        assert handle == CIA and self.open.pop(handle) != self.package
        self.cancelled = True

    def finish(self, handle, *_):
        assert handle == CIA and self.open.pop(handle) == self.package
        self.version = 2

    def remove(self, media, _, lo, hi):
        assert media == 1 and lo | hi << 32 == APP and not self.running
        self.version = 0
        self.live.clear()

    def name(self, ptr):
        return self.m.read(ptr, 192).split(b"\0", 1)[0]

    def relative(self, ptr):
        path = self.name(ptr)
        prefix = b"/3ds/3ds-mcp/"
        assert path.startswith(prefix)
        return path[len(prefix) :]

    def create(self, lo, hi, kind, n):
        assert (lo, hi, kind & 255) == (SD, 0, 3)
        key = self.relative(stack(self.m, 1)[0])
        assert key not in self.files
        self.files[key] = bytearray()

    def open_file(self, out, _, lo, hi):
        kind, n, ptr, flags, attrs = stack(self.m, 5)
        assert hi == attrs == 0 and kind & 255 == 3
        assert n == len(self.name(ptr)) + 1 and flags in (1, 2, 3)
        if lo == SAVE:
            assert self.name(ptr) == b"/example.dat"
            data = self.live
        else:
            assert lo == SD
            key = self.relative(ptr)
            if key not in self.files:
                return MISSING
            data = self.files[key]
        handle = next(h for h in range(40, 90) if h not in self.open)
        self.open[handle] = data
        self.m.word(out, handle)

    def close(self, handle, *_):
        del self.open[handle]

    def read(self, handle, out, lo, hi):
        assert not hi
        ptr, n = stack(self.m, 2)
        data = self.open[handle][lo : lo + n]
        self.m.write(ptr, bytes(data))
        self.m.word(out, len(data))

    def write(self, handle, out, lo, hi):
        ptr, n, flags = stack(self.m, 3)
        assert not hi and flags == 1
        content = self.open[handle]
        assert lo <= len(content)
        content[lo : lo + n] = self.m.read(ptr, n)
        self.m.word(out, n)

    def rename(self, old, new, *_):
        assert self.name(new) not in self.files
        self.files[self.name(new)] = self.files.pop(self.name(old))

    def delete(self, key, *_):
        del self.files[self.name(key)]

    def directory(self, ptr, _, lo, hi):
        if lo == SD:
            return MISSING  # No prior staged package for the external app.
        assert lo == SAVE and not hi
        self.cursor = 0
        self.m.word(ptr, 74)

    def next_entry(self, h, count, maximum, ptr):
        assert h == 74 and maximum == 1
        self.m.word(count, 1 - self.cursor)
        self.cursor = 1
        data = "example.dat".encode("utf-16le").ljust(544, b"\0") + struct.pack(
            "<Q", len(self.live)
        )
        self.m.write(ptr, data)

    def commit(self, lo, hi, action, _):
        assert (lo, hi, action) == (SAVE, 0, 0)
        self.commits += 1


@contextmanager
def session(m, folder):
    operations = set()
    key = os.urandom(16)
    m.write(RAM + 48, key)
    m.stub("platform_random", lambda dst, n, *_: m.write(dst, os.urandom(n)) or 1)
    m.stub("platform_ms", lambda *_: (time.monotonic_ns() // 1_000_000) & 0xFFFFFFFF)

    def run():
        with listener.accept()[0] as sock:
            sock.settimeout(4)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

            # Exercise the release's real miniSoc wrappers, including their two
            # buffer forms at 0x2000. Only the SOC service is bridged to POSIX.
            tls = RAM + 0x4000
            m.cpu.cpr_write(15, 0, 13, 0, 3, 0, False, tls)
            m.word(m.symbols["miniSocHandle"], 42)
            ipc = tls + 0x80

            def sync(handle, *_):
                assert handle == 42
                words = struct.unpack("<11I", m.read(ipc, 44))
                command, first, n = words[:3]
                operations.add(command)
                receive, output = struct.unpack("<II", m.read(ipc + 0x100, 8))
                if command == 0x140084:
                    assert first == 1 and receive == 12 << 14 | 2 and output == words[6]
                    fd, events, returned = struct.unpack("<III", m.read(output, 12))
                    assert fd == 7 and events in (1, 16) and not returned
                    reads, writes, _ = select.select(
                        [sock] if events == 1 else [], [sock] if events == 16 else [], [], n / 1000
                    )
                    result = int(bool(reads or writes))
                    m.word(output + 8, events if result else 0)
                else:
                    assert first == 7 and words[3:6] == (4, 0, 0x20)
                    # Fragment transfers to test the resident's exact-length loops.
                    limit = min(3500, n)
                    if command in (0x70104, 0x80102):
                        if command == 0x70104:
                            assert words[7] == n << 4 | 12
                            output = words[8]
                        else:
                            assert receive == n << 14 | 2
                        block = sock.recv(limit)
                        if block:
                            m.write(output, block)
                        result = len(block)
                    elif command == 0x90106:
                        assert words[9] == n << 4 | 10
                        result = sock.send(m.read(words[10], limit))
                    else:
                        assert command == 0xA0106 and words[7] == n << 14 | 0x802
                        result = sock.send(m.read(words[8], limit))
                m.write(ipc + 4, struct.pack("<II", 0, result))

            m.stub("svcSendSyncRequest", sync)
            sp = END - 1024
            m.write(sp - 0x5000, b"\xa7" * 0x5000)
            for reg, value in [
                (arm.UC_ARM_REG_SP, sp),
                (arm.UC_ARM_REG_LR, END),
                (arm.UC_ARM_REG_R0, 7),
                (arm.UC_ARM_REG_R1, RAM),
            ]:
                m.cpu.reg_write(reg, value)
            m.cpu.emu_start(m.symbols["m3_serve"], END, timeout=45_000_000)
            assert m.cpu.reg_read(arm.UC_ARM_REG_PC) == END
            assert m.read(sp - 0x5000, 4096) == b"\xa7" * 4096

    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as pool:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(5)
        worker = pool.submit(run)
        try:
            with Console(
                "127.0.0.1", key, listener.getsockname()[1], workspace=folder, timeout=15
            ) as client:
                yield client
        finally:
            worker.result(timeout=50)
    assert operations == {0x140084, 0x70104, 0x80102, 0x90106, 0xA0106}


@pytest.mark.parametrize("version", VERSIONS)
@pytest.mark.parametrize("adopt", [False, True], ids=["external", "adopted"])
def test_sdk_to_arm_encrypted_session_and_save_update(version, adopt, tmp_path):
    m = load_resident(version)
    package = (ROOT / "build/console/archive-v2.cia").read_bytes()
    (tmp_path / "update.cia").write_bytes(package)
    services = Services(m, package)
    with session(m, tmp_path) as client:
        assert client.connect()["backend"] == "rosalina"
        assert client.firmware()["luma"] == m.profile["version"]
        view = client.observe()
        assert view.status["foreground"] == "HOME"
        assert view.top.getpixel((0, 0)) == (51, 34, 17)
        assert view.bottom.getpixel((319, 239)) == (102, 85, 68)
        assert client.list_titles()[0]["title_id"] == TITLE
        assert client.launch(TITLE)["foreground"] == "application"
        client.press("A+B", 25)
        assert client.restart(TITLE, TITLE)["application_id"] == TITLE
        client.close_title(TITLE, TITLE)
        assert services.pad[0][0] == 0xFFC
        assert client.get_title_info(TITLE)["registration"] == "external"
        plan = client.preview_cia("update.cia")
        assert plan["verified_backup_required"] and not plan["blockers"]
        with pytest.raises(Error, match="CONSENT"):
            client.update_cia("update.cia", TITLE, 1, "bad")
        assert not services.files
        with pytest.raises(Error, match="INTEGRITY"):
            client.update_cia("update.cia", TITLE, 1, plan["confirm"])
        assert services.cancelled and services.version == 1 and services.live == SAVE_BYTES
        assert client.get_title_info(TITLE)["registration"] == "external"
        services.tamper = False
        services.staged[:] = package
        if adopt:
            adoption = client.preview_title(TITLE)
            assert client.adopt_title(TITLE, adoption["adopt_confirm"])["registration"] == "adopted"
            assert services.live == SAVE_BYTES and services.version == 1
        outcome = client.update_cia("update.cia", TITLE, 1, plan["confirm"])
        assert outcome["save_preservation_verified"] and services.version == 2
        backup = Path(outcome["save_backup"]["local"]).relative_to(tmp_path).as_posix()
        assert client.verify_save(backup, TITLE)["entries"][0]["path"] == "example.dat"
        services.live[0] = 0
        restore = client.preview_restore(TITLE, backup)
        assert client.restore_save(TITLE, backup, restore["confirm"])["verified"]
        assert services.live == SAVE_BYTES and services.commits == 1
        services.secure = True
        plan = client.preview_title(TITLE)
        assert plan["uninstall_blocked"]
        with pytest.raises(Error, match="UNSAFE"):
            client.uninstall(TITLE, plan["uninstall_confirm"])
        assert services.version == 2 and services.live
        services.secure = False
        removed = client.uninstall(TITLE, plan["uninstall_confirm"])
        assert removed["save_backup"]["verified"] and not services.version
        assert not services.open
    assert services.pad[-1] == (0xFFF, 0x2000000, 0x7FF7FF, 0x80800081)
    assert m.read(m.symbols["m3_data"], 8192 + 18) == bytes(8192 + 18)
