"""Record one read-only lifecycle checkpoint from an explicitly chosen pairing."""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from importlib.resources import files
from pathlib import Path

from three_ds_mcp import Error, from_config
from three_ds_mcp.packages import title_id
from three_ds_mcp.workspace import private_output

PROFILES = {
    p["version"]: p
    for p in json.loads(files("three_ds_mcp").joinpath("releases.json").read_bytes())
}


def sample(client, expected, release, reconnect_ms):
    start = time.monotonic()
    caps = client.reconnect(reconnect_ms)
    connect_ms = round((time.monotonic() - start) * 1000, 3)
    backend = "simulator" if release == "simulator" else "rosalina"
    if caps["backend"] != backend:
        raise ValueError(f"Expected backend {backend}. Observed {caps['backend']}.")
    firmware = client.firmware()
    if backend == "rosalina":
        p = PROFILES[release]
        if (
            firmware["luma"] != release
            or firmware["commit"] != p["commit"][:8]
            or firmware["config_format"] != ".".join(map(str, p["config"]))
        ):
            raise ValueError(f"Unexpected firmware {firmware}")
    ping = client.ping()
    before = client.device_status()
    start = time.monotonic()
    obs = client.observe()
    capture_ms = round((time.monotonic() - start) * 1000, 3)
    after = client.device_status()
    results = {
        "utc": datetime.now(timezone.utc).isoformat(),
        "backend": backend,
        "firmware": firmware,
        "protocol": caps["protocol"],
        "role": caps["role"],
        "expected": expected,
        "connection_ms": connect_ms,
        "ping_ms": ping["latency_ms"],
        "capture_ms": capture_ms,
        "status": obs.status,
        "top_dimensions": list(obs.top.size),
        "bottom_dimensions": list(obs.bottom.size),
        "before": before,
        "after": after,
        "checks": {
            "native_images": obs.top.size == (400, 240)
            and obs.bottom.size == (320, 240)
            and obs.top.mode == obs.bottom.mode == "RGB",
            "foreground": all(
                (
                    s["foreground"] == "HOME"
                    if expected == "HOME"
                    else s["foreground"] == "application"
                    and s["media"] == "SD"
                    and s["application_id"] == expected
                )
                for s in (before, obs.status, after)
            ),
            "consistent_application": len(
                {s["application_id"] for s in (before, obs.status, after)}
            )
            == 1,
        },
    }
    results["matched"] = all(results["checks"].values())
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path, help="Explicit private profile")
    parser.add_argument("--release", required=True, choices=[*PROFILES, "simulator"])
    parser.add_argument(
        "--expect", required=True, help="HOME or a full foreground SD application ID"
    )
    parser.add_argument("--name", required=True, help="New output name under 3ds-artifacts/")
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--reconnect-ms", type=int, default=15000)
    parser.add_argument("--ip", help="Optional private IPv4 override")
    args = parser.parse_args(argv)
    try:
        expected = "HOME" if args.expect == "HOME" else title_id(args.expect)
        client = from_config(args.config, ip=args.ip, workspace=args.workspace)
        backend = "simulator" if args.release == "simulator" else "rosalina"
        if client.link.expected[1] != backend:
            raise ValueError(f"Pairing does not match {backend}. No connection made.")
        if backend == "simulator" and client.link.host != "127.0.0.1":
            raise ValueError("Use a loopback simulator profile")
        if backend == "simulator":
            client.link.auto_discover = False
        out = client.output(args.name + ".json")
        if out.exists():
            raise FileExistsError("Use a new report name")
        try:
            result = sample(client, expected, args.release, args.reconnect_ms)
        finally:
            client.close()
        with private_output(out) as f:
            f.write((json.dumps(result, indent=2) + "\n").encode())
        print(json.dumps({"matched": result["matched"], "backend": backend, "report": str(out)}))
        return 0 if result["matched"] else 1
    except (OSError, ValueError, Error) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
