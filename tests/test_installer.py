import hashlib
import struct
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INI = b"[meta]\r\nconfig_version_major = 3\r\nconfig_version_minor=16\n[boot]\nenable_external_firm_and_modules = 0 ; keep\n[other]\nother=1\n"


def image(value):
    data = bytearray(4096)
    data[0x100:0x104] = b"NCCH"
    struct.pack_into("<I", data, 0x104, len(data) // 512)
    data[0x200:0x208] = b"rosalina"
    struct.pack_into("<I", data, 0x210, 0x14000000)
    data[-1] = value
    return bytes(data)


@pytest.fixture(scope="module", autouse=True)
def compile_installer():
    subprocess.run(["make", "build/installer-test"], cwd=ROOT, check=True)


@pytest.fixture
def sd(tmp_path):
    (tmp_path / ".test-only").touch()
    (tmp_path / "boot.firm").write_bytes(b"test")

    def run(op, expect=0):
        res = subprocess.run(
            [ROOT / "build/installer-test", op],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == expect, res.stdout + res.stderr

    run("prepare")
    cfg = tmp_path / "luma/config.ini"
    cfg.write_bytes(INI)
    peers = tmp_path / "luma/3ds-mcp/peers.bin"
    peers.write_bytes(bytes(range(64)))

    def payload(data):
        (tmp_path / "module").write_bytes(data)
        (tmp_path / "expected").write_bytes(hashlib.blake2b(data, digest_size=32).digest())

    payload(image(1))
    return run, cfg, peers, tmp_path / "luma/sysmodules/rosalina.cxi", payload


def test_install_update_rollback_uninstall(sd):
    run, cfg, peers, module, payload = sd
    run("install")
    run("install")
    enabled = peers.parent / "enabled"
    assert enabled.read_bytes() == b"\1"
    assert module.read_bytes() == image(1)
    assert cfg.read_bytes() == INI.replace(b" = 0 ;", b" = 1 ;")
    assert (peers.parent / "config.original").read_bytes() == INI
    payload(image(2))
    run("install")
    assert module.read_bytes() == image(2)
    run("rollback")
    assert module.read_bytes() == image(1) and not enabled.exists()
    run("resume")
    assert module.read_bytes() == image(1) and enabled.read_bytes() == b"\1"
    cfg.write_bytes(cfg.read_bytes().replace(b"other=1", b"other=2"))
    run("uninstall")
    assert cfg.read_bytes() == INI.replace(b"other=1", b"other=2")
    assert not peers.exists() and not module.exists()


def test_refuse_unknown_and_misconfigured(sd):
    run, cfg, peers, module, payload = sd
    peers.write_bytes(bytes(64))
    run("install", 8)
    peers.write_bytes(bytes(range(64)))
    for malformed in (
        b"",
        INI.replace(b"16", b"15"),
        INI.replace(b"0 ;", b"00 ;"),
        INI + b"[boot]\nenable_external_firm_and_modules=0\n",
        INI + b"\0\0",
    ):
        cfg.write_bytes(malformed)
        run("install", 4)
        assert cfg.read_bytes() == malformed
    cfg.write_bytes(INI)
    module.write_bytes(b"unrelated")
    run("install", 3)
    run("uninstall", 3)
    assert module.read_bytes() == b"unrelated"
    module.unlink()
    for conflict in (cfg.parent / "native.firm", module.parent / "another.CXI"):
        conflict.touch()
        run("install", 6)
        conflict.unlink()
    for invalid in (bytes(4096), image(1) + bytes(110000)):
        payload(invalid)
        run("install", 2)
    payload(image(1))
    (cfg.parent.parent / "module").write_bytes(image(2))
    run("install", 2)
    assert cfg.read_bytes() == INI and not module.exists()


def test_interrupted_writes_and_user_settings(sd):
    run, cfg, peers, module, _payload = sd
    cfg.write_bytes(INI.replace(b" = 0 ;", b" = 1 ;"))
    run("install")
    for path in (cfg, module, peers):
        path.rename(path.with_name(path.name + ".m3old"))
        path.with_name(path.name + ".m3new").write_bytes(b"interrupted")
    run("install", 9)
    run("recover")
    assert not (peers.parent / "enabled").exists()
    assert module.read_bytes() == image(1) and peers.read_bytes() == bytes(range(64))
    run("uninstall")
    assert b" = 1 ;" in cfg.read_bytes()


def test_real_cxi_when_built(sd):
    path = ROOT / "build/manager-romfs/rosalina-13.5.cxi"
    if not path.exists():
        pytest.skip("run make console to test the actual module too")
    run, _, _, module, payload = sd
    payload(path.read_bytes())
    run("install")
    assert module.read_bytes() == path.read_bytes()


def test_no_cross_boot_recovery(sd):
    run, cfg, peers, module, _payload = sd
    run("install")
    old = module.with_name(module.name + ".m3old")
    module.rename(old)
    boot = cfg.parent.parent / "boot.firm"
    boot.write_bytes(b"wrong")
    run("recover", 13)
    assert not module.exists() and old.read_bytes() == image(1)
    assert not (peers.parent / "enabled").exists()
    boot.write_bytes(b"test")
    old.write_bytes(b"unrelated")
    run("recover", 3)
    assert old.read_bytes() == b"unrelated" and not module.exists()


def test_resume_preserves_verified_module_only(sd):
    run, cfg, peers, module, _payload = sd
    run("install")
    run("disable")
    module.write_bytes(image(3))
    run("resume", 3)
    module.write_bytes(image(1))
    cfg.write_bytes(INI)
    run("resume", 4)
    assert not (peers.parent / "enabled").exists()


def test_missing_module_keeps_original_config(sd):
    run, cfg, peers, module, _payload = sd
    run("install")
    cfg.write_bytes(cfg.read_bytes().replace(b"other=1", b"other=3"))
    module.unlink()
    run("install")
    assert (peers.parent / "config.original").read_bytes() == INI
    assert module.read_bytes() == image(1)
    run("uninstall")
    assert cfg.read_bytes() == INI.replace(b"other=1", b"other=3")


@pytest.mark.parametrize("filename", ["owner.bin", "peers.bin", "config.original"])
def test_bad_recovery_candidate_keeps_last_copy(sd, filename):
    run, _cfg, peers, _module, _payload = sd
    run("install")
    path = peers.parent / filename
    old = peers.parent / (filename + ".m3old")
    original = path.read_bytes()
    path.rename(old)
    path.write_bytes(b"incomplete")
    run("recover", 4 if filename == "config.original" else 9)
    assert old.read_bytes() == original and not (peers.parent / "enabled").exists()
    path.unlink()
    run("recover")
    assert not old.exists() and path.read_bytes() == original
    assert not (peers.parent / "enabled").exists()
