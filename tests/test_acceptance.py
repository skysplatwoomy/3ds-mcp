import json

from scripts.hardware_acceptance import main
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
