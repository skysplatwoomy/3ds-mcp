import asyncio
import hashlib
import json
import os
import shutil
import struct
from pathlib import Path

import pytest
from test_clients import cli
from test_titles import DEMO, INSTALLED, ROOT, fake_package

from three_ds_mcp import Console, Error
from three_ds_mcp.config import client_entry, pair
from three_ds_mcp.protocol import Op
from three_ds_mcp.saves import parse_save

ARCHIVE = "000400000e735a00"
CAPACITY = 512 << 10
SYSTEM = "0004001000021000"
MANAGER = "000400000f73d000"


def seed(sim, app=INSTALLED, existing=False):
    root = sim.root / f".save-{app}"
    if not existing:
        root.mkdir()
        (root / ".capacity").write_bytes(struct.pack("<I", CAPACITY))
    (root / "slots").mkdir()
    (root / "slots" / "empty").touch()
    (root / "settings.ini").write_bytes(b"music=3")
    save = root / "slots" / "one.dat"
    save.write_bytes(os.urandom(35021))
    return save


@pytest.mark.parametrize("built", [False, True])
def test_general_install_with_save_then_update(client, tmp_path, sim, built):
    for v in (1, 2):
        name = f"archive-v{v}.cia"
        if built:
            source = ROOT / "build/console" / name
            if not source.exists():
                pytest.skip("make console for cross-compiled packages")
            shutil.copy2(source, tmp_path / name)
        else:
            (tmp_path / name).write_bytes(fake_package(v, ARCHIVE, CAPACITY))
    preview = client.preview_cia("archive-v1.cia")
    assert preview["required_role"] == "admin" and not preview["current"]
    assert preview["package"]["save_size"] == CAPACITY and not preview["blockers"]
    with pytest.raises(Error, match="CONSENT"):
        client.install_cia("archive-v1.cia", ARCHIVE)
    assert not client.sd_list()
    client.install_cia("archive-v1.cia", ARCHIVE, preview["confirm"])
    data = seed(sim, ARCHIVE, True)
    expected = data.read_bytes()
    preview = client.preview_cia("archive-v2.cia")
    assert preview["verified_backup_required"] and not preview["blockers"]
    result = client.update_cia("archive-v2.cia", ARCHIVE, 1, preview["confirm"])
    assert result["installed"]["version"] == 2
    assert result["save_preservation_verified"] and result["save_backup"]["verified"]
    assert expected == data.read_bytes()
    assert expected in Path(result["save_backup"]["local"]).read_bytes()
    assert client.list_saves(ARCHIVE)[0]["present"]
    preview = client.preview_title(ARCHIVE)
    with pytest.raises(Error, match="CONSENT"):
        client.uninstall(ARCHIVE, ARCHIVE)
    assert client.launch(ARCHIVE)["application_id"] == ARCHIVE
    with pytest.raises(Error, match="BUSY"):
        client.uninstall(ARCHIVE, preview["uninstall_confirm"])
    client.close_title(ARCHIVE, ARCHIVE)
    result = client.uninstall(ARCHIVE, preview["uninstall_confirm"])
    assert result["save_backup"]["verified"] and not data.exists()
    with pytest.raises(Error, match="MISSING"):
        client.get_title_info(ARCHIVE)
    assert expected in Path(result["save_backup"]["local"]).read_bytes()


@pytest.mark.parametrize("adopt", [True, False])
def test_external_update_and_failures(sim, client, tmp_path, adopt):
    save = seed(sim)
    previous = save.read_bytes()
    package = tmp_path / "incoming.cia"
    package.write_bytes(fake_package(2, INSTALLED, CAPACITY))
    info = client.get_title_info(INSTALLED)
    assert info["registration"] == "external" and info["product_code"] == "CTR-P-SIMU"
    if adopt:
        with pytest.raises(Error, match="CONSENT"):
            client.adopt_title(INSTALLED, INSTALLED)
        info = client.adopt_title(INSTALLED, client.preview_title(INSTALLED)["adopt_confirm"])
        assert info["registration"] == "adopted"
    p = client.preview_cia("incoming.cia")
    assert p["action"] == "update" and p["required_role"] == "admin" and not p["blockers"]
    for prior, confirm, code in ((0, p["confirm"], "BAD_VERSION"), (1, "YES", "CONSENT")):
        with pytest.raises(Error, match=code):
            client.update_cia("incoming.cia", INSTALLED, prior, confirm)
    package.write_bytes(fake_package(3, INSTALLED, CAPACITY))
    with pytest.raises(Error, match="CONSENT"):
        client.update_cia("incoming.cia", INSTALLED, 1, p["confirm"])
    package.write_bytes(fake_package(2, INSTALLED, CAPACITY))
    (sim.root / ".fail-install").touch()
    with pytest.raises(Error, match="Verified backup"):
        client.update_cia("incoming.cia", INSTALLED, 1, p["confirm"])
    assert save.read_bytes() == previous and client.get_title_info(INSTALLED)["version"] == 1
    (sim.root / ".fail-install").unlink()
    result = client.deploy(
        "incoming.cia", INSTALLED, replace=True, confirm=p["confirm"], launch=False
    )
    assert result["deployment"]["save_preservation_verified"] and save.read_bytes() == previous
    (sim.root / ".fail-uninstall").touch()
    with pytest.raises(Error, match="Verified backup"):
        client.uninstall(INSTALLED, client.preview_title(INSTALLED)["uninstall_confirm"])
    assert save.read_bytes() == previous and client.get_title_info(INSTALLED)["version"] == 2


def test_export_import_and_failure_policy(client, sim, tmp_path):
    save = seed(sim)
    original = save.read_bytes()
    local = "3ds-artifacts/archive.m3save"
    export = client.export_save(INSTALLED, "archive.m3save")
    archive = Path(export["local"])
    data = archive.read_bytes()
    assert export["verified"] and len(export["entries"]) == 4
    assert not archive.stat().st_mode & 0o077
    with pytest.raises(FileExistsError):
        client.backup_save(INSTALLED, "archive.m3save")
    with pytest.raises(Error, match="UNSAFE"):
        parse_save(data, ARCHIVE)
    with pytest.raises(Error, match="INTEGRITY"):
        parse_save(data[:-1] + bytes([data[-1] ^ 1]), INSTALLED)
    save.write_bytes(original[:15])
    with pytest.raises(Error, match="shape"):
        client.preview_restore(INSTALLED, local)
    save.write_bytes(b"z" * len(original))
    plan = client.preview_restore(INSTALLED, local)
    with pytest.raises(Error, match="CONSENT"):
        client.import_save(INSTALLED, local, "yes")
    restored = client.restore_save(INSTALLED, local, plan["confirm"])
    assert restored["verified"] and save.read_bytes() == original
    assert b"z" * len(original) in Path(restored["backup"]["local"]).read_bytes()
    assert not (sim.root / ".m3-part").exists()
    assert not client.sd_list()
    with pytest.raises(Error, match="CONSENT"):
        client.import_save(INSTALLED, local, plan["confirm"])
    save.unlink()
    save.symlink_to(archive)
    with pytest.raises(Error, match="UNSAFE"):
        client.backup_save(INSTALLED)


def test_save_and_version_gates_on_wire(client, sim, tmp_path):
    save = seed(sim)
    original = save.read_bytes()
    path = sim.root / f".save-{INSTALLED}"
    package = tmp_path / "update.cia"
    package.write_bytes(fake_package(2, INSTALLED, CAPACITY * 2))
    plan = client.preview_cia("update.cia")
    assert "Save capacity differs" in plan["blockers"]
    with pytest.raises(Error, match="UNSAFE"):
        client.update_cia("update.cia", INSTALLED, 1, plan["confirm"])
    body = struct.pack("<QHH", int(INSTALLED, 16), 0, 1)

    def remove(digest):
        client.link.request(Op.MANAGE, bytes([Op.UNINSTALL]) + b"YES!" + digest + body)

    with pytest.raises(Error, match="UNSAFE"):
        remove(bytes(32))
    with pytest.raises(Error, match="CONFLICT"):
        remove(b"c" * 32)
    good = bytes.fromhex(client.backup_save(INSTALLED)["blake2b"])
    save.write_bytes(b"x" * len(original))
    with pytest.raises(Error, match="CONFLICT"):
        remove(good)
    save.write_bytes(original)
    for marker in (".secure", ".capacity"):
        if marker == ".secure":
            (path / marker).touch()
        else:
            (path / marker).unlink()
        plan = client.preview_title(INSTALLED)
        assert plan["uninstall_blocked"]
        backup = client.backup_save(INSTALLED)
        assert backup["secure_value"] or backup["uncertain"]
        with pytest.raises(Error, match="UNSAFE"):
            client.uninstall(INSTALLED, plan["uninstall_confirm"])
        with pytest.raises(Error, match="UNSAFE"):
            remove(bytes.fromhex(backup["blake2b"]))
        (path / marker).unlink(missing_ok=True)
    assert original == save.read_bytes()


def test_general_permission_and_no_fast_adoption(sim, tmp_path):
    package = tmp_path / "demo.cia"
    package.write_bytes(fake_package(1, DEMO))
    with Console("127.0.0.1", sim.keys["admin"], sim.port, workspace=tmp_path) as c:
        c.install_cia(package.name, DEMO)
        c.adopt_title(DEMO, c.preview_title(DEMO)["adopt_confirm"])
        for app in (SYSTEM, MANAGER):
            for op in (Op.ADOPT, Op.UNINSTALL, Op.SAVE_EXPORT, Op.CLOSE, Op.LAUNCH):
                with pytest.raises(Error, match="UNSAFE"):
                    c.link.request(op, struct.pack("<Q", int(app, 16)))
        with pytest.raises(ValueError):
            c.preview_title(SYSTEM)
    package.write_bytes(fake_package(2, DEMO))
    with Console("127.0.0.1", sim.keys["developer"], sim.port, workspace=tmp_path) as c:
        plan = c.preview_cia(package.name)
        assert plan["required_role"] == "admin"
        with pytest.raises(Error, match="DENIED"):
            c.update_cia(package.name, DEMO, 1, plan["confirm"])
        for op in (Op.ADOPT, Op.MANAGE, Op.SAVE_EXPORT, Op.SAVE_RESTORE, Op.UNINSTALL):
            with pytest.raises(Error, match="DENIED"):
                c.link.request(op)
        with pytest.raises(Error, match="UNSAFE"):
            c.link.request(Op.UPDATE, struct.pack("<QHH", int(DEMO, 16), 2, 1))
        with pytest.raises(Error, match="INVALID"):
            c.link.request(Op.PUT, bytes(68))


def test_existing_through_cli_and_stdio(sim, tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    cfg = tmp_path / "console.json"
    pair(cfg, sim.keys["admin"], "127.0.0.1", sim.port)
    save = seed(sim)
    (tmp_path / "new.cia").write_bytes(fake_package(2, INSTALLED, CAPACITY))

    def call(cmd, **args):
        return json.loads(cli(cfg, cmd, "--workspace", str(tmp_path), json.dumps(args)))

    review = call("preview_title", app_id=INSTALLED)
    assert (
        call("adopt_title", app_id=INSTALLED, confirm=review["adopt_confirm"])["registration"]
        == "adopted"
    )
    plan = call("preview_cia", local="new.cia")

    async def lifecycle():
        params = StdioServerParameters(**client_entry(cfg, tmp_path))
        async with stdio_client(params) as (rd, wr), ClientSession(rd, wr) as session:
            await session.initialize()

            async def run(name, **args):
                r = await session.call_tool(name, args)
                assert not r.isError, r.content
                return json.loads(r.content[0].text)

            r = await run(
                "update_cia",
                local="new.cia",
                app_id=INSTALLED,
                current_version=1,
                confirm=plan["confirm"],
            )
            assert r["save_preservation_verified"]
            assert (await run("list_titles"))[0]["version"] == 2
            assert (await run("launch", app_id=INSTALLED))["application_id"] == INSTALLED
            assert (await run("restart", app_id=INSTALLED, confirm=INSTALLED))[
                "application_id"
            ] == INSTALLED
            await run("close_title", app_id=INSTALLED, confirm=INSTALLED)
            preview = await run("preview_title", app_id=INSTALLED)
            result = await run("uninstall", app_id=INSTALLED, confirm=preview["uninstall_confirm"])
            assert result["save_backup"]["verified"] and not save.exists()

    asyncio.run(asyncio.wait_for(lifecycle(), timeout=15))


def multi_package(index=1):
    """One primary CXI plus an unencrypted, non-executable CFA test fixture."""
    original = fake_package(4, ARCHIVE, CAPACITY)
    data = bytearray(1024)
    data[0x100:0x104] = b"NCCH"
    data[0x104] = 2
    data[0x118:0x120] = bytes.fromhex(ARCHIVE)[::-1]
    data[0x18D] = 9 if index == 1 else 13
    data[0x18F] = 4
    header = original[:0x2240]
    struct.pack_into("<I", header, 16, 0xB64)
    struct.pack_into("<Q", header, 24, 4096 + len(data))
    header[32] = 128 | (128 >> index)
    tmd = original[0x2240:0x2D80] + bytes(64)
    tmd[0x1DF] = tmd[0x207] = 2
    struct.pack_into(">IHHQ32s", tmd, 0xB34, 2, index, 0, len(data), hashlib.sha256(data).digest())
    tmd[0x208:0x228] = hashlib.sha256(tmd[0xB04:0xB64]).digest()
    tmd[0x1E4:0x204] = hashlib.sha256(tmd[0x204:0xB04]).digest()
    return header + tmd + original[-4096:] + data


@pytest.mark.parametrize("kind", ["manual", "download_play", "makerom"])
def test_multi_content(client, tmp_path, kind):
    file = tmp_path / "multi.cia"
    if kind == "makerom":
        built = ROOT / "build/parser-test/multi.cia"
        if not built.is_file():
            pytest.skip("Run make console to generate the manual fixture")
        shutil.copy2(built, file)
        kind = "manual"
    else:
        file.write_bytes(multi_package(1 if kind == "manual" else 2))
    plan = client.preview_cia(file.name)
    assert [c["type"] for c in plan["package"]["contents"]] == ["executable", kind]
    assert (
        client.install_cia(file.name, ARCHIVE, plan["confirm"])["installed"]["title_id"] == ARCHIVE
    )


def test_extra_archive_failed_checks(client, sim, tmp_path):
    for i, pos in enumerate(
        [32, 0x2240 + 0xB39, 0x2240 + 0xB3B, -1024 + 0x118, -1024 + 0x18D, -1024 + 0x18F]
    ):
        content = multi_package()
        content[pos] ^= 4
        (tmp_path / "bad.cia").write_bytes(content)
        with pytest.raises(Error, match="PACKAGE"):
            client.preview_cia("bad.cia")
        # Bypass client parsing to ensure the device independently checks structure.
        path = f"bad-{i}.cia"
        (sim.root / path).write_bytes(content)
        msg = (
            bytes([Op.INSTALL])
            + b"YES!"
            + bytes(32)
            + struct.pack("<QHH", int(ARCHIVE, 16), 4, 0)
            + hashlib.blake2b(content, digest_size=32).digest()
            + path.encode()
        )
        with pytest.raises(Error, match="UNSAFE"):
            client.link.request(Op.MANAGE, msg)
    content = multi_package()
    content[-1] ^= 1
    (tmp_path / "bad.cia").write_bytes(content)
    with pytest.raises(Error, match="SHA-256"):
        client.preview_cia("bad.cia")
    assert [t["title_id"] for t in client.list_titles()] == [INSTALLED]


def test_insufficient_space_before_and_after_staging(client, sim, tmp_path):
    raw = fake_package(4, ARCHIVE, CAPACITY)
    (tmp_path / "not-enough.cia").write_bytes(raw)
    (sim.root / ".full").touch()
    p = client.preview_cia("not-enough.cia")
    assert p["available_bytes"] == 0 and p["blockers"]
    with pytest.raises(Error, match="Insufficient"):
        client.install_cia("not-enough.cia", ARCHIVE, p["confirm"])
    assert not client.sd_list()
    with pytest.raises(Error, match="NO_SPACE"):
        client.upload("not-enough.cia", "test.cia")
    (sim.root / "test.cia").write_bytes(raw)
    msg = (
        bytes([Op.INSTALL])
        + b"YES!"
        + bytes(32)
        + struct.pack("<QHH", int(ARCHIVE, 16), 4, 0)
        + hashlib.blake2b(raw, digest_size=32).digest()
        + b"test.cia"
    )
    with pytest.raises(Error, match="NO_SPACE"):
        client.link.request(Op.MANAGE, msg)
    assert [t["title_id"] for t in client.list_titles()] == [INSTALLED]


def test_general_deploy_requires_backup_when_requested_and_keeps_saves(client, tmp_path, sim):
    app = ARCHIVE
    for v in (1, 2, 3):
        (tmp_path / f"app{v}.cia").write_bytes(fake_package(v, app, CAPACITY))
    plan = client.preview_cia("app1.cia")
    client.install_cia("app1.cia", app, plan["confirm"])
    save = seed(sim, app, existing=True)
    original = save.read_bytes()
    update = client.preview_cia("app2.cia")
    assert update["prior_package_candidate"] == plan["stage_path"]
    result = client.deploy(
        "app2.cia",
        app,
        replace=True,
        backup=True,
        launch=False,
        observe_after=False,
        confirm=update["confirm"],
    )
    assert Path(result["backup"]["local"]).read_bytes() == (tmp_path / "app1.cia").read_bytes()
    assert result["deployment"]["save_preservation_verified"]
    assert save.read_bytes() == original
    (sim.root / update["stage_path"]).unlink()
    plan = client.preview_cia("app3.cia")
    with pytest.raises(Error, match="prior staged"):
        client.deploy(
            "app3.cia", app, replace=True, backup=True, launch=False, confirm=plan["confirm"]
        )
    assert client.get_title_info(app)["version"] == 2
    result = client.deploy(
        "app3.cia", app, replace=True, backup=False, launch=False, confirm=plan["confirm"]
    )
    assert result["deployment"]["save_preservation_verified"] and save.read_bytes() == original
    assert result["artifact_backup"] == "skipped"


def test_deploy_does_not_close_for_known_blocker(client, tmp_path, sim):
    file = tmp_path / "app.cia"
    file.write_bytes(fake_package(1))
    client.launch(INSTALLED)
    (sim.root / ".full").touch()
    with pytest.raises(Error, match="Insufficient"):
        client.deploy(file.name, DEMO, close_running=INSTALLED)
    assert client.device_status()["application_id"] == INSTALLED
    (sim.root / ".full").unlink()
    plan = client.preview_cia(file.name)
    dest = sim.root / plan["stage_path"]
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"changed")
    with pytest.raises(Error, match="unexpected"):
        client.deploy(file.name, DEMO, close_running=INSTALLED)
    assert client.device_status()["application_id"] == INSTALLED


def test_verify_export_without_pairing(client, sim, tmp_path):
    seed(sim)
    client.export_save(INSTALLED, "first.m3save")
    file = "3ds-artifacts/first.m3save"
    args = [tmp_path / "no-key.json", "verify_save", file, INSTALLED, "--workspace", str(tmp_path)]
    assert json.loads(cli(*args)) == client.verify_save(file, INSTALLED)
    data = bytearray((tmp_path / file).read_bytes())
    data[-1] ^= 255
    (tmp_path / file).write_bytes(data)
    assert "INTEGRITY" in cli(*args, ok=False)


def test_offline_save_refuses_invalid_tree_even_with_correct_hash():
    def parse(entries, capacity=CAPACITY, flags=1, app_id=ARCHIVE):
        data = struct.pack("<4sBBHQI", b"M3SV", 1, flags, 0, int(app_id, 16), capacity)
        for kind, path in entries:
            data += struct.pack("<BBI", kind, len(path), 0) + path.encode("ascii")
        data += b"\0"
        return parse_save(data + hashlib.blake2b(data, digest_size=32).digest(), app_id)

    dirs = [(1, "/".join("a" * i)) for i in range(1, 10)]
    assert len(parse(dirs[:-1] + [(2, dirs[-1][1])])["entries"]) == 9
    assert parse([], 0, 5)["uncertain"]
    for items in [
        [(2, "a/x")],
        [(2, "a"), (2, "a/x")],
        [(1, "a"), (1, "b"), (2, "a/f")],
        [(1, "A"), (2, "a/f")],
        dirs,
        [(2, "../unsafe")],
    ]:
        with pytest.raises(Error, match="UNSAFE"):
            parse(items)
    with pytest.raises(Error):
        parse([], 0)
    with pytest.raises(Error):
        parse([], CAPACITY, 0)
    with pytest.raises(Error):
        parse([], app_id=MANAGER)
