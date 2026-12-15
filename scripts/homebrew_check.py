"""Optional compatibility run with public CIAs. Never execute packages or contact a console."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import tempfile
import urllib.request
from collections import defaultdict
from pathlib import Path

from three_ds_mcp import Console
from three_ds_mcp.packages import inspect_cia
from three_ds_mcp.simulator import Simulator

ROOT = Path(__file__).resolve().parents[1]


def check(value, message):
    if not value:
        raise RuntimeError(message)


def load(entry, cache, fetch):
    repo = entry["repository"]
    path = cache / (repo.split("/")[1] + "-" + entry["tag"] + ".cia")
    if not path.is_file():
        if not fetch:
            raise FileNotFoundError(
                f"{path} unavailable. Use --fetch to download pinned test fixtures."
            )
        check(
            entry["url"].startswith("https://api.github.com/repos/" + repo + "/releases/assets/"),
            "Unexpected release URL",
        )
        req = urllib.request.Request(entry["url"], headers={"Accept": "application/octet-stream"})
        with urllib.request.urlopen(req, timeout=30) as response:
            raw = response.read(entry["size"] + 1)
        check(
            len(raw) == entry["size"] and hashlib.sha256(raw).hexdigest() == entry["sha256"],
            f"Unexpected asset for {path.name}",
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as out:
            out.write(raw)
    info = inspect_cia(path)
    for field in ("sha256", "size", "title_id", "version", "save_size"):
        check(info[field] == entry[field], f"Mismatched {field} for {path.name}")
    return path


def lifecycle(old, new, paths):
    # Supplying confirmation here is only safe for the process this test starts.
    # The test deliberately has no option to specify an IP or a pairing profile.
    with (
        tempfile.TemporaryDirectory() as temp,
        Simulator(Path(temp) / "simulation", binary=ROOT / "build/3ds-mcp-sim") as sim,
        Console("127.0.0.1", sim.keys["admin"], sim.port, workspace=temp) as dev,
    ):
        for path in paths:
            shutil.copyfile(path, Path(temp) / path.name)
        app = old["title_id"]
        first, second = (p.name for p in paths)
        check(dev.connect()["backend"] == "simulator", "Expected loopback simulator")
        plan = dev.preview_cia(first)
        check(
            plan["required_role"] == "admin"
            and plan["action"] == "install"
            and not plan["blockers"],
            str(plan),
        )
        dev.install_cia(first, app, plan["confirm"])
        check(dev.launch(app)["application_id"] == app, "Wrong simulated foreground")
        check(dev.restart(app, app)["application_id"] == app, "Simulated restart failed")
        dev.close_title(app, app)
        if old["save_size"]:
            marker = sim.root / (".save-" + app) / "marker"
            marker.write_bytes(b"same save")
        plan = dev.preview_cia(second)
        check(plan["action"] == "update" and not plan["blockers"], str(plan))
        result = dev.update_cia(second, app, old["version"], plan["confirm"])
        if old["save_size"]:
            check(
                result["save_preservation_verified"] and marker.read_bytes() == b"same save",
                "Save mismatch",
            )
        check(dev.get_title_info(app)["version"] == new["version"], "Simulated update failed")
        check(bool(dev.preview_cia(first)["blockers"]), "Downgrade accepted")
        preview = dev.preview_title(app)
        dev.uninstall(app, preview["uninstall_confirm"])
        check(app not in [t["title_id"] for t in dev.list_titles()], "Simulated removal failed")
        print(
            f"PASS  {old['repository']}  {app}  {old['version']} -> {new['version']}  save {old['save_size']} B"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="Download missing pinned samples from their GitHub releases",
    )
    parser.add_argument("--cache", type=Path, default=ROOT / "build/homebrew-tests")
    options = parser.parse_args()
    groups = defaultdict(list)
    for entry in json.loads((ROOT / "tests/homebrew.json").read_text()):
        groups[entry["title_id"]].append(entry)
    for group in groups.values():
        old, new = sorted(group, key=lambda v: v["version"])
        lifecycle(old, new, [load(entry, options.cache, options.fetch) for entry in (old, new)])


if __name__ == "__main__":
    main()
