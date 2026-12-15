"""Exercise only the running sample CIA and ask it which HID inputs actually arrived."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from three_ds_mcp import Error, from_config

SAMPLE = "000400000f73d100"
TESTS = ("A+B", "ZL+ZR", "Circle right", "C-stick up", "Tap", "Swipe", "Text")
KEYMAP = {key: [40 + i * 80, 172] for i, key in enumerate("M3DS")}
STEPS = [
    {"action": "press", "buttons": "A+B", "duration_ms": 220},
    {"action": "wait"},
    {"action": "press", "buttons": "ZL+ZR", "duration_ms": 220},
    {"action": "wait"},
    {"action": "circle_pad", "x": 0.8, "y": 0, "duration_ms": 260},
    {"action": "wait"},
    {"action": "c_stick", "x": 0, "y": 0.8, "duration_ms": 260},
    {"action": "wait"},
    {"action": "touch", "x": 40, "y": 32, "duration_ms": 160},
    {"action": "wait"},
    {"action": "swipe", "x": 40, "y": 68, "end_x": 280, "end_y": 68, "duration_ms": 500},
]


def require_sample(client, pid=None):
    status = client.device_status()
    if (
        status["application_id"] != SAMPLE
        or status["foreground"] != "application"
        or status["media"] != "SD"
        or not status["pid"]
        or (pid is not None and status["pid"] != pid)
    ):
        raise ValueError("Keep the sample CIA (000400000f73d100) in the foreground")
    return status["pid"]


def exercise(client):
    caps = client.connect()
    if caps["backend"] != "rosalina" or caps["role"] not in ("developer", "admin"):
        raise ValueError("This exercise requires a developer or admin hardware profile")
    pid = require_sample(client)
    if client.get_title_info(SAMPLE)["product_code"] != "CTR-P-M3SP":
        raise ValueError("Unexpected application product code")
    reset = client.run_test("sample", "pad_reset")
    if not reset["passed"]:
        raise ValueError("The sample did not clear its input state")
    require_sample(client, pid)
    try:
        client.execute_sequence(STEPS, settle_ms=150)
        require_sample(client, pid)
        client.type_text("M3DS", KEYMAP, tap_ms=120, gap_ms=120, settle_ms=200)
    finally:
        client.release_all()
    require_sample(client, pid)
    result = client.run_test("sample", "pad_check")
    if result["session"] != reset["session"] or not 0 <= result["result"] < 128:
        raise ValueError("Sample session changed or incompatible response")
    require_sample(client, pid)
    return {
        "passed": result["passed"],
        "missing": [name for i, name in enumerate(TESTS) if result["result"] & (1 << i)],
        "result": result,
        "artifacts": client.collect_artifacts("sample"),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument(
        "--exercise",
        action="store_true",
        required=True,
        help="Send test inputs and collect local screenshots and logs",
    )
    args = parser.parse_args(argv)
    try:
        with from_config(args.config, workspace=args.workspace) as client:
            report = exercise(client)
        print(json.dumps(report, indent=2))
        return 0 if report["passed"] else 1
    except (Error, OSError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
