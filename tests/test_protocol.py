import secrets
import socket
import struct
import time

import pytest

from three_ds_mcp import Console, Error, discover
from three_ds_mcp.actions import State
from three_ds_mcp.protocol import Link, Op, encrypt


def test_directed_discovery_retries_only_the_selected_peer(monkeypatch):
    from unittest.mock import MagicMock

    peer = ("127.0.0.1", 17483)
    nonce = bytes(range(16))
    query = b"M3F?\1\0" + nonce
    reply = b"M3F!\1\0" + nonce
    sock = MagicMock()
    sock.__enter__.return_value = sock
    monkeypatch.setattr(socket, "socket", lambda *_: sock)
    monkeypatch.setattr(secrets, "token_bytes", lambda size: nonce)
    sock.recvfrom.side_effect = [
        (reply, ("127.0.0.2", peer[1])),
        (reply, (peer[0], peer[1] + 1)),
        (reply[:-1] + b"X", peer),
        TimeoutError(),
        (reply, peer),
    ]
    assert discover(address=peer[0]) == [peer[0]]
    assert [call.args for call in sock.sendto.call_args_list] == [(query, peer)] * 2
    sock.setsockopt.assert_not_called()
    sock.reset_mock()
    sock.recvfrom.side_effect = [TimeoutError(), TimeoutError()]
    assert discover(address=peer[0]) == []
    assert sock.sendto.call_count == 2
    sock.reset_mock()
    sock.recvfrom.side_effect = [
        (reply, peer),
        (reply, peer),
        (reply, ("8.8.8.8", peer[1])),
        (reply, ("127.0.0.2", peer[1])),
        TimeoutError(),
    ]
    assert discover() == ["127.0.0.1", "127.0.0.2"]
    sock.sendto.assert_called_once_with(query, ("255.255.255.255", peer[1]))


def test_discovery_and_pairing(sim):
    assert discover(sim.port, 0.05, "127.0.0.1") == ["127.0.0.1"]
    with pytest.raises(Error, match="AUTH"):
        Link("127.0.0.1", secrets.token_bytes(16), sim.port).connect()
    with Console("127.0.0.1", sim.keys["observer"], sim.port) as peer:
        assert peer.connect()["role"] == "observer"
        assert peer.observe().status["foreground"] == "HOME"
        for op in (Op.INPUT, Op.LIST, Op.PUT, Op.REBOOT, Op.SIM_TRACE):
            with pytest.raises(Error, match="DENIED"):
                peer.link.request(op)
    with Console("127.0.0.1", sim.keys["player"], sim.port) as peer:
        peer.press("A", 10)
        with pytest.raises(Error, match="DENIED"):
            peer.link.request(Op.MKDIR, b"test")
    with Console("127.0.0.1", sim.keys["developer"], sim.port) as peer:
        peer.link.request(Op.MKDIR, b"test")
        with pytest.raises(Error, match="DENIED"):
            peer.link.request(Op.SHUTDOWN, b"YES!")


def packet(link, data, seq=0):
    header = struct.pack("<H", len(data))
    return header + encrypt(data, header, seq.to_bytes(24, "little"), link._tx)


def test_tamper_fragmentation_replay_and_length(client):
    link = client.link
    sock = link.sock
    data = packet(link, bytes([Op.PING]))
    for byte in data:
        sock.sendall(bytes([byte]))
    assert link._receive(time.monotonic() + 2) == b"\0"
    sock.sendall(data)
    assert sock.recv(1) == b""
    client.reconnect()
    sock = link.sock
    data = packet(link, bytes([Op.INPUT]) + State(keys=1).pack())
    sock.sendall(data[:-1] + bytes([data[-1] ^ 1]))
    assert sock.recv(1) == b""
    client.reconnect()
    assert link.request(Op.SIM_TRACE) == []
    link.sock.sendall(b"\xff\xff")
    assert link.sock.recv(1) == b""
    client.reconnect()
    with pytest.raises(Error, match="UNSAFE"):
        link.request(Op.REBOOT, b"no")


def test_disconnect_during_tape(client):
    sock = client.link.sock
    sock.sendall(packet(client.link, bytes([Op.INPUT]) + State(keys=1).pack(5000) + State().pack()))
    time.sleep(0.06)
    sock.shutdown(socket.SHUT_RDWR)
    start = time.monotonic()
    client.reconnect()
    trace = client.link.request(Op.SIM_TRACE)
    assert time.monotonic() - start < 1
    assert [struct.unpack_from("<H", t, 4)[0] for t in trace] == [1, 0]


def test_half_open_lease_expiry(client):
    client.link.request(Op.INPUT, State(keys=2).pack())
    time.sleep(2.65)
    assert client.link.sock.recv(1) == b""
    client.reconnect()
    assert [t[4] for t in client.link.request(Op.SIM_TRACE)] == [2, 0]


def test_loss_does_not_replay(client, sim):
    client.hold("X")
    flag = sim.root / ".offline"
    flag.touch()
    time.sleep(0.08)
    with pytest.raises(Error):
        client.press("A", 10)
    flag.unlink()
    client.reconnect()
    assert [struct.unpack_from("<H", r, 4)[0] for r in client.link.request(Op.SIM_TRACE)] == [
        1024,
        0,
    ]
    assert client.press("B", 10)["held"] == []


def test_invalid_tape_is_atomic(client):
    link = client.link
    for invalid in [
        b"",
        b"foo",
        State(keys=1).pack(30) + State(x=400, y=99).pack(),
        State(keys=32768).pack(),
        State().pack(10),
        State(cx=1001).pack(),
        State().pack(10000) * 2 + State().pack(),
        State().pack() * 257,
    ]:
        with pytest.raises(Error, match="INVALID"):
            link.request(Op.INPUT, invalid)
    assert not link.request(Op.SIM_TRACE)


def test_authenticated_rediscovery_and_limits(sim, monkeypatch, tmp_path):
    from three_ds_mcp import from_config
    from three_ds_mcp.config import pair

    cfg = tmp_path / "pair.json"
    monkeypatch.setattr("three_ds_mcp.config.discover", lambda port: ["127.0.0.1"])
    pair(cfg, sim.keys["player"], port=sim.port)
    queried = []

    def only_loopback(port, timeout):
        queried.append(port)
        return ["127.0.0.1"]

    monkeypatch.setattr("three_ds_mcp.protocol.discover", only_loopback)
    with from_config(cfg) as client:
        assert client.link.auto_discover
        commands = client.connect()["commands"]
        assert "input" in commands and "read" not in commands and "manage" not in commands
        client.link.host = "127.0.0.2"
        assert client.reconnect(700)["role"] == "player"
        assert queried == [sim.port] and client.link.host == "127.0.0.1"
    client = from_config(cfg, ip="127.0.0.2")
    assert not client.link.auto_discover
    with pytest.raises(Error, match="CONNECT"):
        client.reconnect(50)
    assert queried == [sim.port]
    for addr in ["8.8.8.8", "0.0.0.0", "224.0.0.1", "localhost", "::1"]:
        with pytest.raises(Error, match="ADDRESS"):
            discover(sim.port, address=addr)


def test_workspace_key_and_hardlink_protected(sim, tmp_path):
    from three_ds_mcp import from_config
    from three_ds_mcp.config import pair

    cfg = tmp_path / "pair.json"
    pair(cfg, sim.keys["developer"], "127.0.0.1", sim.port)
    tree = tmp_path / "tree"
    tree.mkdir()
    with from_config(cfg, workspace=tmp_path) as client:
        # Loading already linked profiles is also blocked. Exercise a link
        # created after the client has loaded its private credentials.
        (tree / "notes").hardlink_to(cfg)
        for file in ("pair.json", "tree/notes"):
            with pytest.raises(ValueError, match="private pairing"):
                client.upload(file, "should-fail")
        with pytest.raises(ValueError, match="private pairing"):
            client.sync("tree", "notes")
        assert not client.sd_list()


def test_cancelled_work_does_not_continue(client):
    import threading

    from three_ds_mcp.cancel import signal

    flag = threading.Event()
    token = signal.set(flag)
    try:
        flag.set()
        with pytest.raises(InterruptedError):
            client.press("A", 15)
        client.close()
        with pytest.raises(InterruptedError):
            client.connect()
        assert client.link.sock is None
    finally:
        signal.reset(token)
    assert not client.link.request(Op.SIM_TRACE)


def test_protocol_documented_vector():
    from three_ds_mcp.protocol import MAGIC, derive

    key = bytes(range(16))
    message = MAGIC + bytes(range(16, 48))
    assert [derive(key, message, i).hex() for i in range(3)] == [
        "ce0b58f4c750c95cd196bcb787e53c07002c74a1c5fae508db30869c1cb6f809",
        "6304866e0aae5edf44758e030475072b4dd8b8fc290b0fe81d8f9e2c9905576b",
        "f35558b08a0a3a5218494b77cb9b306839bf6c67dfebb4bc31125a0549c1e2ab",
    ]
    assert (
        b"\1\0" + encrypt(b"\1", b"\1\0", bytes(24), derive(key, message, 1))
    ).hex() == "010013fb342e664dc2b7d5cb735f633697da73"


def test_progress_never_grants_permission_or_nests(sim):
    with Console("127.0.0.1", sim.keys["observer"], sim.port) as c:
        with pytest.raises(Error, match="DENIED"):
            c.link.request(Op.MANAGE, b"\x18YES!" + bytes(64), timeout=360)
        for body in (b"", bytes([Op.PROGRESS, Op.PING])):
            with pytest.raises(Error, match="INVALID"):
                c.link.request(Op.PROGRESS, body)
        assert c.ping()["latency_ms"] >= 0


def test_authenticated_progress_leaves_request_and_counters_intact(client, monkeypatch):
    received = []
    receive = client.link._receive

    def record(deadline):
        data = receive(deadline)
        received.append(data)
        return data

    monkeypatch.setattr(client.link, "_receive", record)
    tape = State(keys=1).pack(2050) + State(keys=2).pack(20) + State().pack()
    assert client.link.request(Op.INPUT, tape, timeout=240) == []
    assert received == [b"\x10", b"\0"]
    assert [entry[4] for entry in client.link.request(Op.SIM_TRACE)] == [1, 2, 0]
    assert client.ping()["latency_ms"] >= 0
