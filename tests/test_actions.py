import struct
import time
from pathlib import Path

import pytest
from PIL import Image

from three_ds_mcp import Error
from three_ds_mcp.protocol import Op


def trace(client):
    return [struct.unpack("<IHhhhhhhH4I", r) for r in client.link.request(Op.SIM_TRACE)]


def test_action_words_and_timing(client):
    client.hold("L")
    client.press(["A", "ZL", "ZR", "HOME"], 60)
    client.release("L")
    client.touch(160, 120, 10)
    client.circle_pad(1, -1, 10)
    client.c_stick(1, 0, 10)
    t = trace(client)
    assert t[1][1] == 0x7201
    assert t[1][-4:] == (0xDFE, 0x2000000, 0x7FF7FF, 0x80800681)
    assert 55 <= t[2][0] - t[1][0] < 500
    assert t[2][1] == 0x200 and t[3][1] == 0
    assert t[4][-3] == 0x017FF7FF
    assert t[6][-2] == 0x230DD0
    assert t[8][-1] == 0x27D90081
    assert t[-1][-4:] == (0xFFF, 0x2000000, 0x7FF7FF, 0x80800081)


def test_sequence_swipe_text(client):
    client.swipe(0, 0, 319, 239, 96)
    t = trace(client)
    assert t[0][2:4] == (0, 0) and t[-2][2:4] == (319, 239) and t[-1][2:4] == (-1, -1)
    assert sum(f[8] for f in t) == 96
    client.type_text("aba", {"a": [20, 33], "b": [70, 33]}, 10, 10)
    assert [f[2] for f in trace(client)] == [20, -1, 70, -1, 20, -1, -1]
    client.execute_sequence(
        [
            {
                "action": "state",
                "buttons": "X",
                "touch": [15, 17],
                "circle_pad": [1, 0.25],
                "c_stick": [-0.5, 0],
                "duration_ms": 25,
            }
        ]
    )
    assert trace(client)[0][1:8] == (1024, 15, 17, 1000, 250, -500, 0)
    with pytest.raises(ValueError):
        client.type_text("abc", {"a": [10, 10]})
    for step in [
        {"action": "press", "buttons": "POWER"},
        {"action": "touch", "x": 320, "y": 20},
        {"action": "circle_pad", "x": -2, "y": 1},
        {"action": "wait", "duration_ms": -1},
        {"action": "reboot"},
    ]:
        with pytest.raises(ValueError):
            client.execute_sequence([{"action": "hold", "buttons": "L"}, step])
    assert not trace(client)


def test_observe_wait_record(client):
    initial = client.observe()
    assert initial.top.size == (400, 240) and initial.bottom.size == (320, 240)
    new = client.press("A", 10, observe_after=True, settle_ms=10)
    assert new.digest() != initial.digest()
    assert client.wait_for_change(baseline_hash=initial.digest()).digest() == new.digest()
    assert client.wait_for_stable(50, interval_ms=15).digest() == new.digest()
    with pytest.raises(Error, match="TIMEOUT"):
        client.wait_for_change(timeout_ms=70, interval_ms=20)
    paths = client.screenshot()["paths"]
    assert Image.open(paths["bottom"]).size == (320, 240)
    with pytest.raises(FileExistsError):
        client.screenshot()
    recording = client.record(duration_ms=220, fps=10)
    assert recording["samples"] >= 2 and Image.open(recording["path"]).size == (400, 484)
    assert Path(recording["path"]).parent == client.workspace / "3ds-artifacts"


def test_heartbeat(client):
    client.hold("B")
    time.sleep(2.7)
    assert client.press("A", 10)["held"] == ["B"]
    assert client.release_all()["held"] == []


def test_lossless_observe_and_raw_fallback(client):
    from three_ds_mcp.vision import PIXELS, unpack_rgb

    obs = client.observe()
    raw = b"".join(client.link.request(Op.CAPTURE)[1:])
    assert raw == obs.top.tobytes() + obs.bottom.tobytes()
    assert obs.status["transfer"]["image_bytes"] < PIXELS // 3
    client.link.caps["commands"].remove("packed")
    assert client.observe().digest() == obs.digest()
    for packet in (b"", b"\2RGB", b"\0bad!", b"\1\0abc", b"\1\xfexyz", b"\1\1xy", b"\0RGB"):
        with pytest.raises(Error, match="PROTOCOL"):
            unpack_rgb([packet], 6)
    assert unpack_rgb([b"\0RGB", b"\1\2xyz"], 9) == b"RGBxyzxyz"
