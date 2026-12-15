"""Cooperative, application-owned development operations over the paired SD transport."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from typing import Literal

from .cancel import pause
from .protocol import Error
from .workspace import private_output

Control = Literal["pause", "resume", "step", "break", "clear"]


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", value):
        raise ValueError(
            "Use a 1..32 character ASCII identifier with letters, digits, dash or underscore"
        )
    return value


class Development:
    def _document(self, app, file):
        path = f"dev/{identifier(app)}/{file}"
        try:
            raw = self.read_bytes(path, length=4097)
        except Error as exc:
            # libctru may briefly remove the older destination while renaming a heartbeat.
            if file != "state.json" or exc.code != "MISSING":
                raise
            pause(0.025)
            raw = self.read_bytes(path, length=4097)
        if len(raw) > 4096:
            raise Error("PROTOCOL", "Oversized telemetry document")
        try:
            obj = json.loads(raw)
        except ValueError as exc:
            raise Error("PROTOCOL", "Invalid telemetry JSON") from exc
        if (
            not isinstance(obj, dict)
            or obj.get("v") != 1
            or not isinstance(obj.get("session"), str)
            or not re.fullmatch("[0-9a-f]{16}", obj["session"])
        ):
            raise Error("PROTOCOL", "Expected a lib3dsmcp v1 session")
        return obj

    def read_logs(self, app: str, tail_bytes: int = 16384, previous: bool = False) -> dict:
        """Read up to 64 KiB of untrusted log output from an instrumented application."""
        if not 1 <= tail_bytes <= 65536:
            raise ValueError("tail_bytes must be 1..65536")
        path = f"dev/{identifier(app)}/" + ("previous.log" if previous else "log.txt")
        size = self.sd_hash(path)["size"]
        offset = max(0, size - tail_bytes)
        text = self.read_bytes(path, offset, tail_bytes).decode("utf8", "replace")
        return {"app": app, "path": path, "offset": offset, "text": text}

    def debug_status(self, app: str) -> dict:
        """Read the last lib3dsmcp heartbeat, watch value, pause and breakpoint state. It may be stale."""
        try:
            obj = self._document(app, "state.json")
        except Error as exc:
            if exc.code == "MISSING":
                raise Error(
                    "TELEMETRY", f"No heartbeat for {app}. Start the instrumented application."
                ) from exc
            raise
        keys = ("frames", "work_us", "peak_us", "uptime_ms")
        if (
            "location" not in obj
            or "breakpoint" not in obj
            or any(type(obj.get(k)) is not int or obj[k] < 0 for k in keys)
            or type(obj.get("watch")) is not int
            or any(type(obj.get(k)) is not bool for k in ("paused", "running"))
        ):
            raise Error("PROTOCOL", "Malformed telemetry counters")
        return {
            "app": app,
            **{k: obj[k] for k in (*keys, "watch", "paused", "running", "session")},
            "location": identifier(obj["location"]),
            "breakpoint": identifier(obj["breakpoint"]) if obj["breakpoint"] else None,
        }

    def _command(self, app, verb, arg, timeout_ms):
        if not 200 <= timeout_ms <= 30000:
            raise ValueError("Use a timeout of 200..30000 ms")
        start = time.monotonic()
        state = self.debug_status(app)
        if not state["running"]:
            raise Error("TELEMETRY", "The last SDK session exited")
        if verb == "step" and not state["paused"]:
            raise Error("CONFLICT", "Pause simulation before single-step")
        session = state["session"]
        token = secrets.token_hex(8)
        path = f"dev/{identifier(app)}/request.txt"
        old = self._existing(path)
        self.sd_write(
            path,
            f"{session} {token} {verb} {identifier(arg)}\n",
            previous_hash=old and old["blake2b"],
        )
        while (time.monotonic() - start) * 1000 < timeout_ms:
            try:
                reply = self._document(app, "reply.json")
            except Error as exc:
                if exc.code != "MISSING":
                    raise
            else:
                if reply["session"] == session and reply.get("id") == token:
                    if (
                        type(reply.get("result")) is not int
                        or type(reply.get("paused")) is not bool
                        or type(reply.get("frame")) is not int
                    ):
                        raise Error("PROTOCOL", "Malformed SDK reply")
                    if reply["result"] < 0:
                        raise Error("UNSUPPORTED", "The application rejected this command or test")
                    return {
                        "app": app,
                        "command": verb,
                        "session": session,
                        "frame": reply["frame"],
                        "paused": reply["paused"],
                        "result": reply["result"],
                        "elapsed_ms": round((time.monotonic() - start) * 1000, 2),
                    }
            pause(0.05)
        raise Error(
            "TIMEOUT",
            "No matching SDK reply. Check foreground, heartbeat and session before retrying.",
        )

    def debug_control(
        self, app: str, command: Control, location: str | None = None, timeout_ms: int = 4000
    ) -> dict:
        """Cooperative pause, resume, single-step or one-shot named break/clear in your own SDK loop.
        A paused simulation auto-resumes after 15 seconds without a command.
        """
        if command not in ("pause", "resume", "step", "break", "clear") or (command == "break") != (
            location is not None
        ):
            raise ValueError("Only break requires a named location")
        return self._command(app, command, location if location is not None else "none", timeout_ms)

    def run_test(self, app: str, test: str, timeout_ms: int = 10000, collect: bool = False) -> dict:
        """Run a test registered by name in lib3dsmcp. Optionally collect logs and screenshots afterward."""
        result = self._command(app, "test", identifier(test), timeout_ms)
        result.update(test=test, passed=result["result"] == 0)
        if collect:
            result["artifacts"] = self.collect_artifacts(app)
        return result

    def performance(self, app: str, duration_ms: int = 2000) -> dict:
        """Measure frame counter changes over SDK heartbeat time, including last and peak work times."""
        if not 1100 <= duration_ms <= 30000:
            raise ValueError("Use 1100..30000 ms for 1-second heartbeats")
        before = self.debug_status(app)
        if not before["running"]:
            raise Error("TELEMETRY", "Last reported session has ended")
        pause(duration_ms / 1000)
        after = self.debug_status(app)
        elapsed = after["uptime_ms"] - before["uptime_ms"]
        frames = after["frames"] - before["frames"]
        if (
            elapsed <= 0
            or frames < 0
            or not after["running"]
            or before["session"] != after["session"]
        ):
            raise Error(
                "TELEMETRY",
                "Heartbeat stale or session changed. Start the application in foreground.",
            )
        return {
            "app": app,
            "elapsed_ms": elapsed,
            "frames": frames,
            "updates_per_second": round(frames * 1000 / elapsed, 3),
            "last_work_us": after["work_us"],
            "peak_work_us": after["peak_us"],
            "paused": after["paused"],
        }

    def benchmark(self, samples: int = 5, capture: bool = True) -> dict:
        """Measure individual authenticated round trips and optional full native screen transfer times."""
        if not 1 <= samples <= 50:
            raise ValueError("Use 1..50 samples")
        results = []
        for i in range(samples):
            row = {"sample": i + 1, "ping_ms": self.ping()["latency_ms"]}
            if capture:
                start = time.monotonic()
                view = self.observe()
                duration = time.monotonic() - start
                row.update(
                    capture_ms=round(duration * 1000, 3),
                    rgb_bytes=518400,
                    transfer=view.status["transfer"],
                    screen_hash=view.digest(),
                )
            results.append(row)
        return {"backend": self.link.caps["backend"], "samples": results}

    def collect_artifacts(
        self,
        app: str | None = None,
        name: str | None = None,
        crash: str | None = None,
        app_id: str | None = None,
        elf: str | None = None,
    ) -> dict:
        """Create a private artifact folder with native PNGs, status, optional SDK state, logs and crash report."""
        if app is not None:
            identifier(app)
        if bool(crash) != bool(app_id) or (elf and not crash):
            raise ValueError(
                "Provide both crash and app_id for an application dump. ELF is optional."
            )
        name = identifier(name) if name is not None else f"run-{time.time_ns()}"
        folder = self.output(name)
        folder.mkdir(mode=0o700)
        files = {}

        def put(filename, data):
            path = folder / filename
            with private_output(path) as f:
                f.write(data)
            files[filename] = hashlib.sha256(data).hexdigest()

        obs = self.observe()
        put("top.png", obs.png("top"))
        put("bottom.png", obs.png("bottom"))
        meta = {
            "status": obs.status,
            "firmware": self.firmware(),
            "created_unix_ns": time.time_ns(),
        }
        if app is not None:
            meta["sdk"] = self.debug_status(app)
            for filename in ("log.txt", "previous.log", "reply.json"):
                try:
                    data = self.read_bytes(f"dev/{app}/{filename}", length=132096)
                except Error as exc:
                    if exc.code == "MISSING":
                        continue
                    raise
                put(filename, data)
        if crash:
            data = self._crash(crash, app_id)
            meta["crash"] = self._report(data, app_id, elf)
            put(crash, data)
        meta["sha256"] = files.copy()
        put("manifest.json", (json.dumps(meta, indent=2) + "\n").encode())
        return {"directory": str(folder), "sha256": files}
