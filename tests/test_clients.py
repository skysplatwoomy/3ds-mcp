import asyncio
import base64
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import tomlkit
from PIL import Image

from three_ds_mcp import Error, from_config
from three_ds_mcp.config import client_entry, configure, pair
from three_ds_mcp.tools import TOOLS


def cli(path, *args, input=None, ok=True):
    res = subprocess.run(
        [sys.executable, "-m", "three_ds_mcp.cli", "--config", str(path), *args],
        input=input,
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert (res.returncode == 0) == ok, res.stderr or res.stdout[:200]
    return res.stdout if ok else res.stderr


def test_pair_and_use(sim, tmp_path):
    profile = tmp_path / "pair.json"
    options = ("--ip", "127.0.0.1", "--port", str(sim.port), "--key-stdin")
    assert "AUTH" in cli(profile, "pair", *options, input="11" * 16, ok=False)
    assert not profile.exists()
    result = cli(profile, "pair", *options, input=sim.keys["player"].hex())
    assert sim.keys["player"].hex() not in result
    assert json.loads(result)["role"] == "player"
    assert profile.stat().st_mode & 0o077 == 0
    assert json.loads(cli(profile, "doctor"))["capture"]["bottom"] == [320, 240]
    assert json.loads(cli(profile, "press", "A+B", "duration_ms=20"))["duration_ms"] == 20
    assert json.loads(cli(profile, "call", "touch", '{"x":120,"y":40}'))["states"] == 2
    assert "DENIED" in cli(profile, "sd_list", ok=False)
    assert "Unexpected" in cli(profile, "ping", "stuff", ok=False)
    commands = [
        {"name": "hold", "arguments": {"buttons": "R"}},
        {"name": "press", "arguments": {"buttons": "A"}},
        {"name": "release_all"},
    ]
    replies = cli(profile, "session", input="\n".join(map(json.dumps, commands)))
    assert [json.loads(l)["held"] for l in replies.splitlines()] == [["R"], ["R"], []]
    profile.chmod(0o644)
    if os.name == "posix":
        with pytest.raises(Error, match="0600"):
            from_config(profile)


def test_doctor_distinguishes_directed_udp_from_paired_connection(sim, tmp_path, monkeypatch):
    from unittest.mock import Mock, call

    from three_ds_mcp import cli as commands

    profile = tmp_path / "observer.json"
    pair(profile, sim.keys["observer"], "127.0.0.1", sim.port)
    before = profile.read_bytes()
    assert "directed_udp" not in json.loads(cli(profile, "doctor"))
    result = json.loads(cli(profile, "doctor", "--check-discovery"))
    assert result["directed_udp"] == {"status": "reply"}
    assert "online doctor" in cli(profile, "doctor", "--offline", "--check-discovery", ok=False)
    assert "online doctor" in cli(profile, "ping", "--check-discovery", ok=False)

    monkeypatch.setattr(
        sys, "argv", ["3ds-mcp", "doctor", "--config", str(profile), "--check-discovery"]
    )
    args = commands.parse_args()
    blocked = Mock(side_effect=[[], OSError("UDP blocked")])
    monkeypatch.setattr(commands, "discover", blocked)
    for status in ("no_reply", "socket_error"):
        result = commands.run(args)
        assert result["device"]["role"] == "observer"
        assert result["capture"]["top"] == (400, 240)
        assert result["directed_udp"]["status"] == status
        assert "--ip" in result["directed_udp"]["advice"]
    assert blocked.call_args_list == [call(sim.port, address="127.0.0.1")] * 2
    assert profile.read_bytes() == before


@pytest.mark.parametrize("suffix", [".json", ".toml"])
def test_client_config(tmp_path, suffix):
    path = tmp_path / ("client" + suffix)
    cfg = tmp_path / "console.json"
    text = (
        '{"mcpServers":{"other":{}},"key":"value"}'
        if suffix == ".json"
        else '# original\nkey="value"\n[mcp_servers.other]\n'
    )
    path.write_text(text)
    result = configure(path, cfg, tmp_path)
    assert Path(result["backup"]).read_text() == text
    current = path.read_text()
    if suffix == ".json":
        parsed = json.loads(current)
        servers = parsed["mcpServers"]
    else:
        assert "# original" in current
        parsed = tomlkit.parse(current)
        servers = parsed["mcp_servers"]
    assert parsed["key"] == "value" and "other" in servers
    assert servers["3ds-mcp"] == client_entry(cfg, tmp_path)
    assert configure(path, cfg, tmp_path)["changed"] is False


@pytest.mark.parametrize("role", ["observer", "admin"])
def test_real_stdio(sim, tmp_path, role):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    cfg = tmp_path / "pair.json"
    pair(cfg, sim.keys[role], "127.0.0.1", sim.port)

    async def exercise():
        params = StdioServerParameters(**client_entry(cfg, tmp_path))
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            visible = {t.name for t in tools.tools}
            if role == "observer":
                assert "press" not in visible and "sd_read" not in visible
            else:
                assert visible == set(TOOLS)
            obs = await session.call_tool("observe", {})
            assert not obs.isError
            assert json.loads(obs.content[0].text)["backend"] == "simulator"
            assert [
                Image.open(io.BytesIO(base64.b64decode(img.data))).size for img in obs.content[1:]
            ] == [(400, 240), (320, 240)]
            assert (await session.call_tool("ping", {"extra": 1})).isError
            assert (await session.call_tool("_local", {"relative": "key"})).isError
            action = await session.call_tool("press", {"buttons": "HOME", "observe_after": True})
            assert action.isError == (role == "observer")
            if role == "admin":
                assert len(action.content) == 3
                assert not (await session.call_tool("hold", {"buttons": "A"})).isError

    asyncio.run(asyncio.wait_for(exercise(), timeout=15))
    with from_config(cfg) as c:
        assert c.ping()["latency_ms"] >= 0


def test_offline_checks(tmp_path):
    from test_titles import DEMO, fake_package

    profile = tmp_path / "not-paired.json"
    cia = tmp_path / "sample.cia"
    cia.write_bytes(fake_package(7))
    result = json.loads(cli(profile, "inspect_cia", cia.name, "--workspace", str(tmp_path)))
    assert result["title_id"] == DEMO and result["version"] == 7
    assert "private pairing file" in cli(
        cia, "inspect_cia", cia.name, "--workspace", str(tmp_path), ok=False
    )
    assert "Missing boot.firm" in cli(profile, "check_sd", str(tmp_path), ok=False)
    (tmp_path / "boot.firm").write_bytes(b"wrong")
    res = subprocess.run(
        [sys.executable, "-m", "three_ds_mcp.cli", "check_sd", str(tmp_path)],
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert res.returncode == 2 and json.loads(res.stdout)["blockers"]
    assert not profile.exists()


def test_mcp_cancellation_interrupts_device_tape(sim, tmp_path):
    from test_actions import trace

    profile = tmp_path / "cancel.json"
    pair(profile, sim.keys["admin"], "127.0.0.1", sim.port)

    async def exercise():
        entry = client_entry(profile, tmp_path)
        process = await asyncio.create_subprocess_exec(
            entry["command"],
            *entry["args"],
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )

        async def send(method, params, req=None):
            data = {"jsonrpc": "2.0", "method": method, "params": params}
            if req is not None:
                data["id"] = req
            process.stdin.write(json.dumps(data).encode() + b"\n")
            await process.stdin.drain()

        async def read(req):
            while True:
                raw = await asyncio.wait_for(process.stdout.readline(), timeout=4)
                assert raw
                obj = json.loads(raw)
                if obj.get("id") == req:
                    assert "result" in obj and not obj["result"].get("isError")
                    return obj["result"]

        try:
            await send(
                "initialize",
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "m3-test", "version": "1"},
                },
                1,
            )
            await read(1)
            await send("notifications/initialized", {})
            await send("tools/call", {"name": "hold", "arguments": {"buttons": "L"}}, 2)
            await read(2)
            await send(
                "tools/call",
                {"name": "press", "arguments": {"buttons": "A", "duration_ms": 10000}},
                3,
            )
            await asyncio.sleep(0.25)
            await send("notifications/cancelled", {"requestId": 3, "reason": "operator stop"})
            await send(
                "tools/call", {"name": "press", "arguments": {"buttons": "B", "duration_ms": 30}}, 4
            )
            assert json.loads((await read(4))["content"][0]["text"])["held"] == []
        finally:
            process.stdin.close()
            try:
                await asyncio.wait_for(process.wait(), timeout=3)
            except TimeoutError:
                process.kill()
                await process.wait()
                raise
            assert process.returncode == 0

    asyncio.run(exercise())
    with from_config(profile) as client:
        events = trace(client)
        assert [e[1] for e in events] == [0x200, 0x201, 0, 2, 0]
        assert events[2][0] - events[1][0] < 2500


@pytest.mark.skipif(os.name != "posix", reason="POSIX signals")
@pytest.mark.parametrize("replace_profile", [False, True])
def test_sim_cli_signal_cleanup(tmp_path, replace_profile):
    path = tmp_path / "temporary.json"
    with subprocess.Popen(
        [sys.executable, "-m", "three_ds_mcp.cli", "simulate", "--config", str(path)],
        stdout=subprocess.PIPE,
        text=True,
    ) as child:
        try:
            assert json.loads(child.stdout.readline())["backend"] == "simulator"
            with from_config(path) as c:
                assert c.ping()["latency_ms"] >= 0
            if replace_profile:
                path.rename(tmp_path / "old")
                path.write_text("user replacement")
        finally:
            child.terminate()
            assert child.wait(timeout=5) == 130
    if replace_profile:
        assert path.read_text() == "user replacement"
    else:
        assert not path.exists()


@pytest.mark.parametrize(
    "raw",
    ['{"mcpServers":{},"mcpServers":{"old":{}}}', '{"other":{"key":1,"key":2}}', '{"temp":NaN}'],
)
def test_config_refuses_lossy_json_edits(tmp_path, raw):
    path = tmp_path / "client.json"
    path.write_text(raw)
    with pytest.raises(ValueError):
        configure(path, tmp_path / "pairing.json", tmp_path)
    assert path.read_text() == raw and list(tmp_path.iterdir()) == [path]


def test_config_detects_competing_edits(tmp_path, monkeypatch):
    path = tmp_path / "client.json"
    path.write_text("{}")

    def competing(config, workspace):
        path.write_text('{"new":1}')
        return client_entry(config, workspace)

    monkeypatch.setattr("three_ds_mcp.config.client_entry", competing)
    with pytest.raises(ValueError, match="changed during setup"):
        configure(path, tmp_path / "pairing.json", tmp_path)
    assert path.read_text() == '{"new":1}' and list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("suffix", [".json", ".toml"])
def test_config_preserves_scoped_client_preferences(tmp_path, suffix):
    path = tmp_path / ("client" + suffix)
    profile = tmp_path / "profile"
    toml = suffix == ".toml"
    name = "mcp_servers" if toml else "mcpServers"
    for settings in [
        {"type": "stdio", "command": "old", "disabled": True, "env": {"KEY": "value"}},
        {"url": "https://example.invalid"},
    ]:
        content = {name: {"3ds-mcp": settings}}
        raw = tomlkit.dumps(content) if toml else json.dumps(content)
        path.write_text(raw)
        if "url" in settings:
            with pytest.raises(ValueError, match="stdio"):
                configure(path, profile, tmp_path)
            assert path.read_text() == raw
        else:
            result = configure(path, profile, tmp_path)
            assert Path(result["backup"]).read_text() == raw
            parsed = (tomlkit.parse if toml else json.loads)(path.read_text())
            assert parsed[name]["3ds-mcp"] == {**settings, **client_entry(profile, tmp_path)}
            assert not configure(path, profile, tmp_path)["changed"]


def test_config_and_pairing_reject_links(tmp_path, sim):
    profile = tmp_path / "pair.json"
    pair(profile, sim.keys["player"], "127.0.0.1", sim.port)
    alias = tmp_path / "alias.json"
    os.link(profile, alias)
    with pytest.raises(Error):
        from_config(profile)
    with pytest.raises(ValueError):
        configure(alias, profile, tmp_path)
    with pytest.raises(ValueError):
        pair(alias, sim.keys["observer"], "127.0.0.1", sim.port, replace=True)
    alias.unlink()
    alias.symlink_to(profile)
    with pytest.raises(ValueError):
        configure(alias, tmp_path / "other", tmp_path)
    with from_config(profile) as client:
        assert client.connect()["role"] == "player"
