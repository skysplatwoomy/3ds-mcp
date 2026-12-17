"""Record a read-only checkpoint or watch a manual title cycle on one pairing."""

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


def check_state(states, expected, home_title=None):
    """Check the same application instance before, during and after the capture."""
    instances = {(s["application_id"], s["media"], s["pid"]) for s in states}

    def has_title(title):
        return all(
            app == title and media == "SD" and pid is not None for app, media, pid in instances
        )

    checks = {"consistent_application": len(instances) == 1}
    if expected == "HOME":
        checks["foreground"] = all(s["foreground"] == "HOME" for s in states)
        if home_title == "none":
            checks["home_title"] = instances == {(None, None, None)}
        elif home_title is not None:
            checks["home_title"] = has_title(home_title)
    else:
        checks["foreground"] = has_title(expected) and all(
            s["foreground"] == "application" for s in states
        )
    return checks


def sample(client, expected, release, reconnect_ms, *, home_title=None):
    start = time.monotonic()
    caps = client.reconnect(reconnect_ms)
    generation = client.link.generation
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
        "expected_home_title": home_title,
        "connection_ms": connect_ms,
        "ping_ms": ping["latency_ms"],
        "capture_ms": capture_ms,
        "status": obs.status,
        "top_dimensions": list(obs.top.size),
        "bottom_dimensions": list(obs.bottom.size),
        "before": before,
        "after": after,
        "checks": {
            "single_session": generation == client.link.generation,
            "native_images": obs.top.size == (400, 240)
            and obs.bottom.size == (320, 240)
            and obs.top.mode == obs.bottom.mode == "RGB",
            **check_state((before, obs.status, after), expected, home_title),
        },
    }
    results["matched"] = all(results["checks"].values())
    return results


def watch_cycle(client, suspended, seconds):
    """Follow physical resume, HOME and close without issuing any control requests."""
    generation = client.link.generation
    start = time.monotonic()
    events = [{"phase": "suspended", "elapsed_ms": 0}]
    for expected, prompt in (
        ("resumed", "Resume the title."),
        ("suspended", "Press HOME."),
        ("closed", "Close the suspended title."),
    ):
        print(prompt, file=sys.stderr, flush=True)
        while time.monotonic() - start < seconds:
            state = client.device_status()
            if client.link.generation != generation:
                return {"events": events, "failure": "reconnected"}
            if state["application_id"] is None:
                if state["pid"] is not None or state["media"] is not None:
                    return {"events": events, "failure": "inconsistent_close"}
                phase = "closed" if state["foreground"] == "HOME" else None
            elif any(state[key] != suspended[key] for key in ("application_id", "media", "pid")):
                return {"events": events, "failure": "application_changed"}
            else:
                # Transitional applets do not establish a checkpoint.
                phase = {"HOME": "suspended", "application": "resumed"}.get(state["foreground"])
            if phase and phase != events[-1]["phase"]:
                events.append(
                    {"phase": phase, "elapsed_ms": round((time.monotonic() - start) * 1000)}
                )
                if phase != expected:
                    return {"events": events, "failure": "out_of_order"}
                break
            time.sleep(0.5)
        else:
            return {"events": events, "failure": "timeout"}
    return {"events": events, "failure": None}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path, help="Explicit private profile")
    parser.add_argument("--release", required=True, choices=[*PROFILES, "simulator"])
    parser.add_argument(
        "--expect", required=True, help="HOME or a full foreground SD application ID"
    )
    parser.add_argument(
        "--home-title", help="With --expect HOME, require 'none' or a suspended SD title ID"
    )
    parser.add_argument(
        "--watch-cycle",
        type=int,
        metavar="SECONDS",
        help="Starting with a suspended SD title, watch manual resume, HOME and close (1..300 s)",
    )
    parser.add_argument("--name", required=True, help="New output name under 3ds-artifacts/")
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--reconnect-ms", type=int, default=15000)
    parser.add_argument("--ip", help="Optional private IPv4 override")
    args = parser.parse_args(argv)
    try:
        expected = "HOME" if args.expect == "HOME" else title_id(args.expect)
        home_title = args.home_title
        if home_title is not None:
            if expected != "HOME":
                raise ValueError("--home-title requires --expect HOME")
            if home_title != "none":
                home_title = title_id(home_title)
        if args.watch_cycle is not None and (
            home_title in (None, "none") or not 1 <= args.watch_cycle <= 300
        ):
            raise ValueError(
                "--watch-cycle requires a suspended --home-title ID and 1..300 seconds"
            )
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
            result = sample(
                client, expected, args.release, args.reconnect_ms, home_title=home_title
            )
            if args.watch_cycle and result["matched"]:
                cycle = watch_cycle(client, result["after"], args.watch_cycle)
                result["cycle"] = cycle
                result["checks"]["single_session"] = cycle["failure"] != "reconnected"
                result["checks"]["cycle"] = cycle["failure"] is None
                result["matched"] = all(result["checks"].values())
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
