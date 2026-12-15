import hashlib
import json
import shutil
import struct
import subprocess
import time
from pathlib import Path

import pytest
from elftools.elf.elffile import ELFFile
from PIL import Image

from three_ds_mcp import Error
from three_ds_mcp.crashes import decode_dump
from three_ds_mcp.protocol import Op

ROOT = Path(__file__).resolve().parents[1]
DEMO = "000400000f73d100"
CRASH = "crash_dump_00000005.dmp"


def wait_for(check, timeout=2):
    stop = time.monotonic() + timeout
    while time.monotonic() < stop:
        if result := check():
            return result
        time.sleep(0.02)
    pytest.fail("Timed out waiting for SDK state")


@pytest.fixture
def program(sim):
    subprocess.run(["make", "build/telemetry-test"], cwd=ROOT, check=True)
    proc = subprocess.Popen([ROOT / "build/telemetry-test"], cwd=sim.root)
    try:
        wait_for((sim.root / "dev/sample/state.json").exists)
        yield proc
    finally:
        proc.terminate()
        assert proc.wait(3) == 0


def test_cooperative_debug_and_artifacts(client, program):
    assert client.debug_status("sample")["running"]
    with pytest.raises(Error, match="CONFLICT"):
        client.debug_control("sample", "step")
    with pytest.raises(ValueError):
        client.debug_control("sample", "break")
    with pytest.raises(ValueError):
        client.run_test("sample", "name with spaces")
    assert client.debug_control("sample", "break", "update")["result"] == 0
    wait_for(lambda: client.debug_status("sample")["paused"])
    first = client.debug_status("sample")
    assert first["breakpoint"] is None and first["location"] == "update"
    client.debug_control("sample", "step")
    wait_for(lambda: client.debug_status("sample")["frames"] == first["frames"] + 1)
    state = client.debug_status("sample")
    assert state["paused"] and state["watch"] == first["watch"] + 1
    client.debug_control("sample", "clear")
    client.debug_control("sample", "resume")
    measurement = client.performance("sample", 1200)
    assert measurement["updates_per_second"] > 0 and not measurement["paused"]
    assert client.debug_control("sample", "pause")["paused"]
    with pytest.raises(Error, match="UNSUPPORTED"):
        client.run_test("sample", "missing")
    assert not client.run_test("sample", "intentional_failure")["passed"]
    result = client.run_test("sample", "counter", collect=True)
    assert result["passed"]
    folder = Path(result["artifacts"]["directory"])
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["sdk"]["app"] == "sample"
    assert manifest["firmware"] == {"luma": None, "backend": "simulator"}
    for name, digest in result["artifacts"]["sha256"].items():
        assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == digest
    with Image.open(folder / "top.png") as top:
        assert top.size == (400, 240)
    with Image.open(folder / "bottom.png") as bottom:
        assert bottom.size == (320, 240)
    assert "step" in client.read_logs("sample")["text"]
    program.terminate()
    program.wait(3)
    with pytest.raises(Error, match="exited"):
        client.run_test("sample", "counter")


def test_telemetry_timeouts(client, sim):
    with pytest.raises(Error, match="TELEMETRY"):
        client.debug_status("sample")
    with pytest.raises(ValueError):
        client.read_logs("../sample")
    client.sd_mkdir("dev/sample")
    client.sd_write(
        "dev/sample/state.json",
        json.dumps(
            {
                "v": 1,
                "session": "a" * 16,
                "frames": 10,
                "location": "main",
                "watch": 1,
                "running": True,
                "paused": False,
                "work_us": 0,
                "peak_us": 5,
                "uptime_ms": 100,
                "breakpoint": "",
            }
        ),
    )
    client.sd_write(
        "dev/sample/reply.json",
        json.dumps({"v": 1, "session": "b" * 16, "id": "1" * 16, "result": 0}),
    )
    with pytest.raises(Error, match="TIMEOUT"):
        client.run_test("sample", "counter", timeout_ms=250)
    bench = client.benchmark(samples=2)
    assert bench["backend"] == "simulator" and len(bench["samples"]) == 2
    for row in bench["samples"]:
        assert row["ping_ms"] >= 0 and row["rgb_bytes"] == 518400


def dump(pc=0x101000, lr=0x102000, identity=DEMO):
    regs = [0] * 23
    regs[13:17] = [0x08000200, lr, pc, 0x10]
    regs[17] = 2048
    data = struct.pack("<23I", *regs) + bytes(96) + struct.pack("<4I", 0, lr, pc, 0xDEADBEEF)
    data += b"sample\0\0" + int(identity, 16).to_bytes(8, "little")
    header = struct.pack(
        "<IIHHHH6I", 0xDEADC0DE, 0xDEADCAFE, 3, 1, 11, 1, 3, 40 + len(data), 92, 96, 16, 16
    )
    return header + data


def test_dump_gates(client, sim, tmp_path):
    assert not client.list_crashes()
    folder = sim.root / ".dumps"
    folder.mkdir()
    path = folder / CRASH
    path.write_bytes(dump())
    assert client.list_crashes()[0]["name"] == CRASH
    report = client.crash_report(CRASH, DEMO)
    assert report["exception"] == "data abort" and report["access"] == "write"
    assert report["registers"]["pc"] == "0x00101000"
    with pytest.raises(Error, match="UNSAFE"):
        client.crash_report(CRASH, "000400000f73d200")
    with pytest.raises(ValueError):
        client.crash_report("../" + CRASH, DEMO)
    with pytest.raises(Error, match="UNSAFE"):
        client.crash_report(CRASH, "000400000f73d000")
    for off in (0, 8, 12, 16, 20, 24, 28, 32, 36, -8):
        bad = bytearray(dump())
        bad[off] ^= 127
        path.write_bytes(bad)
        with pytest.raises(Error):
            decode_dump(bad, DEMO)
        with pytest.raises(Error, match="UNSAFE"):
            client.crash_report(CRASH, DEMO)
    for tid in ("000400000f73d000", "0004013000006902"):
        path.write_bytes(dump(identity=tid))
        with pytest.raises(Error, match="UNSAFE"):
            client.link.request(Op.CRASH_READ, struct.pack("<Q", int(tid, 16)) + CRASH.encode())


def test_actual_elf_with_generated_dump(client, tmp_path, sim):
    source = ROOT / "build/console/sample-v1.elf"
    if not source.is_file():
        pytest.skip("make console to exercise an actual ARM ELF")
    (sim.root / ".dumps").mkdir()
    shutil.copy2(source, tmp_path / source.name)
    with source.open("rb") as f:
        table = ELFFile(f).get_section_by_name(".symtab")
        main, poll = [table.get_symbol_by_name(n)[0]["st_value"] for n in ("main", "m3sdk_poll")]
    data = dump(main, poll | 1)
    (tmp_path / CRASH).write_bytes(data)
    (sim.root / ".dumps" / CRASH).write_bytes(data)
    report = client.analyze_dump(CRASH, DEMO, source.name)
    symbols = report["symbols"]["locations"]
    assert (
        symbols[0]["function"] == "main"
        and symbols[0]["file"] == "main.c"
        and symbols[0]["line"] > 0
    )
    assert symbols[1]["function"] == "m3sdk_poll" and symbols[1]["file"] == "3dsmcp.c"
    assert symbols[2]["source"] == "possible return address"
    assert client.symbolicate(source.name, [main])["locations"][0]["function"] == "main"
    assert report == client.crash_report(CRASH, DEMO, source.name)
    artifacts = client.collect_artifacts(name="crash", app_id=DEMO, crash=CRASH, elf=source.name)
    folder = Path(artifacts["directory"])
    assert (folder / CRASH).read_bytes() == data
    assert json.loads((folder / "manifest.json").read_bytes())["crash"] == report
    with pytest.raises(FileExistsError):
        client.collect_artifacts(name="crash")


def test_unpaired_local_dump_and_elf_inspection(tmp_path):
    from test_clients import cli

    (tmp_path / CRASH).write_bytes(dump())
    options = ["--workspace", str(tmp_path)]
    profile = tmp_path / "absent.json"
    assert (
        json.loads(cli(profile, "analyze_dump", CRASH, DEMO, *options))
        == decode_dump(dump(), DEMO)[0]
    )
    assert "workspace" in cli(profile, "analyze_dump", "../dump.dmp", DEMO, *options, ok=False)
    source = ROOT / "build/console/sample-v1.elf"
    if source.is_file():
        shutil.copyfile(source, tmp_path / "app.elf")
        with source.open("rb") as f:
            main = (
                ELFFile(f).get_section_by_name(".symtab").get_symbol_by_name("main")[0]["st_value"]
            )
        info = json.loads(cli(profile, "symbolicate", "app.elf", json.dumps([main]), *options))
        assert info["locations"][0]["function"] == "main"
    assert not profile.exists()


def test_sdk_heartbeat_publish_gap(client, program, monkeypatch):
    real_read = client.read_bytes
    calls = []

    def read(*args, **kwargs):
        calls.append(args[0])
        if len(calls) == 1:
            raise Error("MISSING", "rename in progress")
        return real_read(*args, **kwargs)

    monkeypatch.setattr(client, "read_bytes", read)
    assert client.debug_status("sample")["running"]
    assert calls == ["dev/sample/state.json"] * 2
