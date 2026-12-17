import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts.hardware_acceptance import check_state, main, watch_cycle
from three_ds_mcp import Console
from three_ds_mcp.config import pair

APP = "000400000f70aa00"


def test_read_only_lifecycle_reports(sim, tmp_path):
    profile = tmp_path / "profile"
    pair(profile, sim.keys["observer"], "127.0.0.1", sim.port)
    args = ["--config", str(profile), "--workspace", str(tmp_path)]
    assert main(args + ["--release", "13.5", "--expect", "HOME", "--name", "wrong"]) == 2
    args += ["--release", "simulator"]
    assert main(args + ["--expect", "HOME", "--name", "first"]) == 0
    folder = tmp_path / "3ds-artifacts"
    assert not (folder / "wrong.json").exists()
    raw = (folder / "first.json").read_text()
    data = json.loads(raw)
    assert sim.keys["observer"].hex() not in raw
    assert data["backend"] == "simulator" and data["matched"] and data["role"] == "observer"
    assert data["top_dimensions"] == [400, 240] and data["bottom_dimensions"] == [320, 240]
    assert main(args + ["--expect", "HOME", "--name", "first"]) == 2
    assert main(args + ["--expect", APP, "--name", "inactive"]) == 1
    assert not json.loads((folder / "inactive.json").read_text())["checks"]["foreground"]
    with Console("127.0.0.1", sim.keys["player"], sim.port) as c:
        c.launch(APP)
    assert main(args + ["--expect", APP, "--name", "in-app"]) == 0
    with Console("127.0.0.1", sim.keys["player"], sim.port) as c:
        c.press("HOME")
    assert main(args + ["--expect", "HOME", "--name", "suspended"]) == 0
    assert json.loads((folder / "suspended.json").read_text())["status"]["application_id"] == APP
    assert sorted(p.name for p in folder.iterdir()) == [
        "first.json",
        "in-app.json",
        "inactive.json",
        "suspended.json",
    ]


def test_home_check_distinguishes_closed_and_suspended(sim, tmp_path):
    profile = tmp_path / "observer"
    pair(profile, sim.keys["observer"], "127.0.0.1", sim.port)
    args = ["--config", str(profile), "--workspace", str(tmp_path), "--release", "simulator"]

    def home(name, title, code):
        assert main(args + ["--expect", "HOME", "--home-title", title, "--name", name]) == code
        report = json.loads((tmp_path / "3ds-artifacts" / f"{name}.json").read_text())
        assert report["expected_home_title"] == title.lower()
        assert report["checks"]["foreground"]
        assert report["checks"]["home_title"] == report["matched"] == (code == 0)

    assert main(args + ["--expect", APP, "--home-title", "none", "--name", "conflict"]) == 2
    assert main(args + ["--expect", "HOME", "--home-title", "bad", "--name", "bad"]) == 2
    assert not (tmp_path / "3ds-artifacts").exists()
    home("idle", "none", 0)
    home("missing", APP, 1)
    with Console("127.0.0.1", sim.keys["player"], sim.port) as c:
        c.launch(APP)
        c.press("HOME")
    home("suspended", APP.upper(), 0)
    home("still-open", "none", 1)
    home("wrong-title", "000400000f73d100", 1)
    with Console("127.0.0.1", sim.keys["player"], sim.port) as c:
        c.close_title(APP, APP)
    home("closed", "none", 0)


def test_home_check_rejects_transition_during_capture():
    state = {"foreground": "HOME", "application_id": APP, "media": "SD", "pid": 7}
    changed = {**state, "pid": 8}
    assert not check_state([state, changed, state], "HOME", APP)["consistent_application"]
    for change in ({"pid": None}, {"application_id": None}, {"media": "cartridge"}):
        assert not check_state([state, {**state, **change}, state], "HOME", APP)["home_title"]
        active = {**state, "foreground": "application", **change}
        assert not check_state([active] * 3, APP)["foreground"]


def test_manual_cycle_report(sim, tmp_path, monkeypatch):
    profile = tmp_path / "observer"
    pair(profile, sim.keys["observer"], "127.0.0.1", sim.port)
    args = [
        "--config",
        str(profile),
        "--workspace",
        str(tmp_path),
        "--release",
        "simulator",
        "--expect",
        "HOME",
        "--name",
        "cycle",
        "--watch-cycle",
        "30",
    ]
    assert main(args) == 2
    assert main(args + ["--home-title", "none"]) == 2
    assert main(args[:-1] + ["301", "--home-title", APP]) == 2
    with Console("127.0.0.1", sim.keys["player"], sim.port) as c:
        c.launch(APP)
        c.press("HOME")
    # Authenticate and capture on loopback. Supply the operator's later
    # transitions as status records because the simulator has no physical pad.
    original = Console.device_status
    states = iter([None, None, "application", "HOME", "closed"])

    def physical(client):
        state = original(client)
        assert client.link.caps["role"] == "observer"
        phase = next(states)
        if phase == "closed":
            state.update(application_id=None, pid=None, media=None)
        elif phase:
            state["foreground"] = phase
        return state

    monkeypatch.setattr(Console, "device_status", physical)
    assert main(args + ["--home-title", APP]) == 0
    report = json.loads((tmp_path / "3ds-artifacts" / "cycle.json").read_text())
    assert report["matched"] and all(report["checks"].values())
    assert [e["phase"] for e in report["cycle"]["events"]] == [
        "suspended",
        "resumed",
        "suspended",
        "closed",
    ]
    assert report["cycle"]["failure"] is None and report["backend"] == "simulator"


@pytest.mark.parametrize(
    "change, failure",
    [
        ({"pid": 14}, "application_changed"),
        ({"application_id": "000400000f73d100"}, "application_changed"),
        ({"media": "cartridge"}, "application_changed"),
        ({"application_id": None, "media": None, "pid": None}, "out_of_order"),
        ({"application_id": None}, "inconsistent_close"),
        ({"foreground": "applet"}, "timeout"),
        ({"foreground": "application"}, "reconnected"),
    ],
)
def test_cycle_stops_on_missing_or_wrong_transition(monkeypatch, change, failure):
    suspended = {"foreground": "HOME", "application_id": APP, "media": "SD", "pid": 7}
    link = SimpleNamespace(generation=1)
    clock = Mock()
    clock.monotonic.side_effect = iter(range(20))
    monkeypatch.setattr("scripts.hardware_acceptance.time", clock)

    def status():
        if failure == "reconnected":
            link.generation += 1
        return {**suspended, **change}

    client = SimpleNamespace(device_status=status, link=link)
    assert watch_cycle(client, suspended, 5)["failure"] == failure


def test_controller_exercise_limits_and_cleanup(sim, tmp_path):
    from examples.controller import SAMPLE, exercise
    from examples.controller import main as controller

    cfg = tmp_path / "dev.json"
    pair(cfg, sim.keys["developer"], "127.0.0.1", sim.port)
    assert controller(["--config", str(cfg), "--exercise", "--workspace", str(tmp_path)]) == 2
    assert not (tmp_path / "3ds-artifacts").exists()
    client = Mock()
    client.connect.return_value = {"backend": "rosalina", "role": "developer"}
    running = {"application_id": SAMPLE, "foreground": "application", "media": "SD", "pid": 37}
    client.device_status.return_value = running
    client.get_title_info.return_value = {"product_code": "other"}
    with pytest.raises(ValueError, match="product code"):
        exercise(client)
    client.run_test.assert_not_called()
    client.get_title_info.return_value = {"product_code": "CTR-P-M3SP"}
    client.run_test.return_value = {"session": "first", "passed": True, "result": 0}
    for changed in (
        {"pid": 38},
        {"application_id": APP},
        {"foreground": "HOME"},
        {"media": "cartridge"},
    ):
        client.device_status.side_effect = [running, running, {**running, **changed}]
        with pytest.raises(ValueError, match="foreground"):
            exercise(client)
        client.type_text.assert_not_called()
    assert client.release_all.call_count == 4
    client.device_status.side_effect = None
    client.run_test.side_effect = [
        {"session": "first", "passed": True},
        {"session": "first", "passed": False, "result": 0b0100100},
    ]
    assert exercise(client)["missing"] == ["Circle right", "Swipe"]
