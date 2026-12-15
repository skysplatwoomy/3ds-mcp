import hashlib
import os
import struct
import time

import pytest

from three_ds_mcp import Console, Error
from three_ds_mcp.protocol import Op


def test_files(client, sim, tmp_path):
    client.sd_mkdir("Homebrew/data")
    client.sd_mkdir("Homebrew/data")
    data = os.urandom(155353)
    (tmp_path / "app.bin").write_bytes(data)
    assert client.sd_free_space()["free_bytes"] > len(data)
    path = "Homebrew/data/thing.bin"
    info = client.upload("app.bin", path)
    assert info["blake2b"] == hashlib.blake2b(data, digest_size=32).hexdigest()
    assert (sim.root / path).read_bytes() == data
    assert client.sd_list("Homebrew/data") == [
        {"name": "thing.bin", "size": len(data), "directory": False}
    ]
    assert client.read_bytes(path, 8190, 20000) == data[8190:28190]
    client.download(path, "copy.dat")
    assert (tmp_path / "3ds-artifacts/copy.dat").read_bytes() == data
    with pytest.raises(FileExistsError):
        client.download(path, "copy.dat")
    with pytest.raises(Error, match="CONFLICT"):
        client.sd_write(path, "oops")
    with pytest.raises(Error, match="CONFLICT"):
        client.sd_write(path, "oops", previous_hash="f" * 64)
    info2 = client.sd_write(path, "💚", previous_hash=info["blake2b"])
    assert client.sd_read(path)["data"] == "💚"
    client.sd_write("empty", "")
    assert client.sd_read("empty")["data"] == ""
    with pytest.raises(Error, match="CONFLICT"):
        client.sd_move(path, "empty")
    client.sd_move(path, "new")
    with pytest.raises(ValueError):
        client.sd_delete("new", info2["blake2b"], "yes")
    with pytest.raises(Error, match="CONFLICT"):
        client.sd_delete("new", info["blake2b"], "new")
    client.sd_delete("new", info2["blake2b"], "new")
    assert not (sim.root / "new").exists()


def test_path_escapes_and_permissions(sim, tmp_path):
    (tmp_path / "other").write_text("private")
    (sim.root / "bad").symlink_to(tmp_path / "other")
    (sim.root / "bad-directory").symlink_to(tmp_path)
    (tmp_path / "bad-source").symlink_to(tmp_path / "other")
    with (
        Console("127.0.0.1", sim.keys["player"], sim.port) as c,
        pytest.raises(Error, match="DENIED"),
    ):
        c.sd_list()
    with Console("127.0.0.1", sim.keys["developer"], sim.port, workspace=tmp_path) as c:
        for path in (
            "../peers.bin",
            "/etc/passwd",
            "bad//nested",
            "a/..",
            "x/./file",
            "..",
            "sdmc:/",
            "folder/ .",
            "ab\x00c",
            ".m3-title-00",
            "a/" + "x" * 97,
            "a/b.",
        ):
            with pytest.raises(ValueError):
                c.sd_hash(path)
            with pytest.raises(Error, match="INVALID"):
                c.link.request(Op.HASH, path.encode())
        for path in ("bad", "bad-directory/other"):
            with pytest.raises(Error):
                c.sd_read(path)
        with pytest.raises(ValueError):
            c.upload("bad-source", "name")
        with pytest.raises(ValueError):
            c.output("../bad")
        assert (tmp_path / "other").read_text() == "private"


def test_incremental_and_link_drop(client, tmp_path, sim):
    source = tmp_path / "bundle"
    source.mkdir()
    (source / "child").mkdir()
    (source / "child/example").write_text("1")
    (source / ".hidden").write_text("never")
    assert client.sync("bundle", "demo", dry_run=True)["bytes"] == 1
    assert client.sd_list() == []
    assert client.sync("bundle", "demo")["changed"] == ["demo/child/example"]
    assert not client.sync("bundle", "demo")["changed"]
    (source / "child/example").write_text("123")
    with pytest.raises(Error, match="CONFLICT"):
        client.sync("bundle", "demo")
    assert client.sync("bundle", "demo", replace=True)["bytes"] == 3
    info = client.sd_hash("demo/child/example")
    req = struct.pack("<I", 4) + bytes(32) + bytes.fromhex(info["blake2b"]) + b"demo/child/example"
    client.link.request(Op.PUT, req)
    client.link.request(Op.CHUNK, b"oops")
    with pytest.raises(Error, match="INTEGRITY"):
        client.link.request(Op.COMMIT)
    client.link.request(Op.PUT, req)
    client.link.request(Op.CHUNK, b"oo")
    client.close()
    for _ in range(50):
        if not (sim.root / ".m3-part").exists():
            break
        time.sleep(0.01)
    assert not (sim.root / ".m3-part").exists()
    assert client.sd_read("demo/child/example")["data"] == "123"


def test_output_privacy_and_special_files(client, tmp_path):
    for bad in ["foo\nbar", "name?", "a*/b", "a<b", "a|b", "a\x01.png"]:
        with pytest.raises(ValueError):
            client.output(bad)
    if os.name == "posix":
        os.mkfifo(tmp_path / "stream")
        with pytest.raises(ValueError, match="regular"):
            client.upload("stream", "blocked")
        client.screenshot("nested/first")
        directory = tmp_path / "3ds-artifacts"
        for path in (directory, *directory.rglob("*")):
            assert path.stat().st_mode & 0o077 == 0
