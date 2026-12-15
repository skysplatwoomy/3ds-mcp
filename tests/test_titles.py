import hashlib
import shutil
import struct
from pathlib import Path

import pytest

from three_ds_mcp import Error
from three_ds_mcp.packages import inspect_cia
from three_ds_mcp.protocol import Op
from three_ds_mcp.vision import Observation

ROOT = Path(__file__).resolve().parents[1]
DEMO = "000400000f73d100"
INSTALLED = "000400000f70aa00"


def fake_package(version, identity=DEMO, save=0):
    # Minimal section fixture exercises both validators without a cross-compiler.
    # Contains no executable code, certificate or signature. Never install it.
    header = bytearray(0x2040)
    struct.pack_into("<6IQ", header, 0, 0x2020, 0, 0, 0x200, 0xB34, 0, 4096)
    header[32] = 128
    ticket = bytearray(0x200)
    tmd = bytearray(0xB40)
    ncch = bytearray(4096)
    ticket[:4] = tmd[:4] = b"\0\1\0\4"
    ticket[0x1DC:0x1E4] = tmd[0x18C:0x194] = bytes.fromhex(identity)
    ticket[0x1E6:0x1E8] = tmd[0x1DC:0x1DE] = version.to_bytes(2, "big")
    tmd[0x1DF] = 1
    tmd[0x207] = 1
    ncch[0x100:0x104] = b"NCCH"
    ncch[0x104] = 8
    for offset in (0x108, 0x118, 0x400):
        ncch[offset : offset + 8] = bytes.fromhex(identity)[::-1]
    ncch[0x181] = 4
    ncch[0x18D] = 2
    ncch[0x18F] = 4
    struct.pack_into("<I", tmd, 0x19A, save)
    struct.pack_into("<Q", ncch, 0x3C0, save)
    ncch[0x160:0x180] = hashlib.sha256(ncch[0x200:0x600]).digest()
    tmd[0xB0C:0xB14] = len(ncch).to_bytes(8, "big")
    tmd[0xB14:0xB34] = hashlib.sha256(ncch).digest()
    tmd[0x208:0x228] = hashlib.sha256(tmd[0xB04:0xB34]).digest()
    tmd[0x1E4:0x204] = hashlib.sha256(tmd[0x204:0xB04]).digest()
    return header + ticket + tmd + ncch


def test_lifecycle(client):
    assert client.list_titles()[0]["title_id"] == INSTALLED
    assert client.launch(INSTALLED)["foreground"] == "application"
    client.press("HOME", 20)
    assert client.device_status()["foreground"] == "HOME"
    assert client.device_status()["application_id"] == INSTALLED
    client.press("HOME", 20)
    assert client.device_status()["foreground"] == "application"
    with pytest.raises(ValueError):
        client.close_title(INSTALLED, "ok")
    assert client.restart(INSTALLED, INSTALLED)["application_id"] == INSTALLED
    assert client.close_title(INSTALLED, INSTALLED)["application_id"] is None
    with pytest.raises(Error, match="CONSENT"):
        client.uninstall(INSTALLED, INSTALLED)
    with pytest.raises(Error, match="UNSAFE"):
        client.launch("000400000f73d000")
    with pytest.raises(ValueError):
        client.reboot("confirm")
    assert client.reboot("REBOOT")["request_accepted"] == "reboot"
    assert client.reconnect()["backend"] == "simulator"


@pytest.mark.parametrize("built", [False, True])
def test_install_update_remove(client, tmp_path, built):
    for version in (1, 2):
        name = f"sample-v{version}.cia"
        if built:
            src = ROOT / "build/console" / name
            if not src.is_file():
                pytest.skip("run make console to test actual ARM packages")
            shutil.copy2(src, tmp_path / name)
        else:
            (tmp_path / name).write_bytes(fake_package(version))
    with pytest.raises(Error, match="UNSAFE"):
        client.install_cia("sample-v1.cia", INSTALLED)
    deployed = client.deploy("sample-v1.cia", DEMO, wait_stable=False, settle_ms=0)
    assert deployed["deployment"]["installed"]["version"] == 1
    assert isinstance(deployed["observation"], Observation)
    assert deployed["observation"].status["application_id"] == DEMO
    with pytest.raises(Error, match="BUSY"):
        client.update_cia("sample-v2.cia", DEMO, 1)
    with pytest.raises(Error, match="CONFLICT"):
        client.install_cia("sample-v2.cia", DEMO)
    with pytest.raises(Error, match="BAD_VERSION"):
        client.update_cia("sample-v1.cia", DEMO, 1)
    with pytest.raises(Error, match="BAD_VERSION"):
        client.update_cia("sample-v2.cia", DEMO, 0)
    result = client.deploy("sample-v2.cia", DEMO, replace=True, close_running=DEMO, settle_ms=0)
    assert Path(result["backup"]["local"]).read_bytes() == (tmp_path / "sample-v1.cia").read_bytes()
    assert result["stable"] and client.get_title_info(DEMO)["version"] == 2
    with pytest.raises(Error, match="BUSY"):
        client.uninstall(DEMO, DEMO)
    client.close_title(DEMO, DEMO)
    client.uninstall(DEMO, DEMO)
    assert [t["title_id"] for t in client.list_titles()] == [INSTALLED]


def test_block_save_and_modified_content(client, tmp_path):
    base = fake_package(1)
    tmd = 0x2240
    ncch = tmd + 0xB40
    local = tmp_path / "test.cia"
    for offset in (
        0x2040 + 0x1DC,
        tmd + 0x19A,
        ncch + 0x118,
        ncch + 0x3C0,
        ncch + 0x400,
        tmd + 0x1DC,
    ):
        data = base.copy()
        data[offset] ^= 1
        local.write_bytes(data)
        with pytest.raises(Error, match="PACKAGE"):
            inspect_cia(local)
        info = client.upload("test.cia", "bad.cia")
        body = (
            struct.pack("<QHH", int(DEMO, 16), 1, 0) + bytes.fromhex(info["blake2b"]) + b"bad.cia"
        )
        with pytest.raises(Error, match="UNSAFE"):
            client.link.request(Op.INSTALL, body)
        client.sd_delete("bad.cia", info["blake2b"], "bad.cia")
    base[-1] ^= 1
    local.write_bytes(base)
    with pytest.raises(Error, match="SHA-256"):
        client.install_cia("test.cia", DEMO)


def test_homebrew(client, tmp_path):
    local = tmp_path / "demo.3dsx"
    local.write_bytes(b"3DSX" + bytes(512))
    with pytest.raises(Error, match="PACKAGE"):
        client.deploy(local.name)
    local.write_bytes(struct.pack("<4sHH6I", b"3DSX", 32, 8, 0, 0, 64, 0, 0, 0) + bytes(24 + 64))
    result = client.deploy(local.name, wait_stable=False, settle_ms=0)
    assert result["launched"]["host"]["application_id"] == "000400000d921e00"
    assert client.list_homebrew() == ["apps/demo.3dsx"]
    with pytest.raises(Error, match="CONFLICT"):
        client.deploy(local.name)
    assert client.deploy(local.name, replace=True, launch=False)["backup"]


def test_real_package_staging(client, tmp_path):
    folder = ROOT / "build/console"
    if not (folder / "sample-v1.3dsx").is_file():
        pytest.skip("run make console for built packages")
    for name in ("3ds-mcp.cia", "sample-v1.3dsx"):
        shutil.copy2(folder / name, tmp_path / name)
    with pytest.raises(Error, match="UNSAFE"):
        client.stage_service_update("3ds-mcp.cia", "0" * 64)
    sha = hashlib.sha256((tmp_path / "3ds-mcp.cia").read_bytes()).hexdigest()
    assert not client.stage_service_update("3ds-mcp.cia", sha)["installed"]
    assert client.deploy("sample-v1.3dsx", wait_stable=False, settle_ms=0)["launched"]


def test_product_change_disables_shortcut(client, tmp_path):
    def sample(version, product):
        data = fake_package(version)
        data[-4096 + 0x150 : -4096 + 0x150 + len(product)] = product
        pos = 0x2240
        data[pos + 0xB14 : pos + 0xB34] = hashlib.sha256(data[-4096:]).digest()
        data[pos + 0x208 : pos + 0x228] = hashlib.sha256(data[pos + 0xB04 : pos + 0xB34]).digest()
        data[pos + 0x1E4 : pos + 0x204] = hashlib.sha256(data[pos + 0x204 : pos + 0xB04]).digest()
        (tmp_path / f"{version}.cia").write_bytes(data)

    sample(1, b"CTR-P-OLD1")
    sample(2, b"CTR-P-NEW2")
    client.install_cia("1.cia", DEMO)
    assert client.get_title_info(DEMO)["product_code"] == "CTR-P-OLD1"
    plan = client.preview_cia("2.cia")
    assert plan["required_role"] == "admin" and plan["warnings"]
    with pytest.raises(Error, match="CONSENT"):
        client.update_cia("2.cia", DEMO, 1)
    client.upload("2.cia", "incoming.cia")
    with pytest.raises(Error, match="UNSAFE"):
        client.link.request(
            Op.UPDATE,
            struct.pack("<QHH", int(DEMO, 16), 2, 1)
            + bytes.fromhex(plan["package"]["blake2b"])
            + b"incoming.cia",
        )
    client.update_cia("2.cia", DEMO, 1, plan["confirm"])
    assert client.get_title_info(DEMO)["registration"] == "adopted"


def test_metadata_is_optional_and_never_an_id(client, tmp_path):
    assert client.get_title_info(INSTALLED)["labels"] is None
    assert "labels" not in client.list_titles(names=False)[0]
    data = fake_package(1, "0004000003241300")
    struct.pack_into("<I", data, 20, 0x3AC0)
    meta = bytearray(0x3AC0)
    meta[0x400:0x404] = b"SMDH"
    for language, name in ((1, "Example\n\u202eHomebrew"), (0, "テスト")):
        offset = 0x408 + 512 * language
        text = name.encode("utf-16le")
        meta[offset : offset + len(text)] = text
    (tmp_path / "app.cia").write_bytes(data + meta)
    plan = client.preview_cia("app.cia")
    assert plan["package"]["labels"]["display_name"] == "Example  Homebrew"
    app_id = plan["package"]["title_id"]
    client.install_cia("app.cia", app_id, confirm=plan["confirm"])
    assert client.get_title_info(app_id)["labels"] == plan["package"]["labels"]
    assert client.list_titles(language=0)[1]["labels"]["display_name"] == "テスト"
    assert client.get_title_info(app_id, language=2)["labels"] is None
    with pytest.raises(ValueError):
        client.list_titles(language=12)
    with pytest.raises(Error, match="UNSAFE"):
        client.link.request(Op.CATALOG, struct.pack("<BQ", 1, 0x0004001000021000))


def test_launch_requires_same_host_on_sd(client, monkeypatch):
    host = "000400000d921e00"

    def no_retry(*args):
        raise AssertionError("test must stop on first inspection")

    monkeypatch.setattr("three_ds_mcp.titles.pause", no_retry)
    for current, media in [("000400000f70aa00", "SD"), (host, "cartridge")]:
        monkeypatch.setattr(
            client,
            "device_status",
            lambda current=current, media=media: {
                "application_id": current,
                "foreground": "application",
                "media": media,
            },
        )
        with pytest.raises(Error, match="TIMEOUT"):
            client._wait_title(host, 0)
    monkeypatch.setattr(client.link, "request", lambda *args, **kwargs: [])
    with pytest.raises(Error, match="PROTOCOL"):
        client.run_3dsx("demo.3dsx")
