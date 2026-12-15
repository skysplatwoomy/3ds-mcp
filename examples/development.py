"""Exercise the native telemetry SDK with a disposable loopback session."""

import json
import subprocess
import tempfile
import time
from pathlib import Path

from three_ds_mcp import Console
from three_ds_mcp.simulator import Simulator

BUILD = Path(__file__).resolve().parents[1] / "build"


def main():
    if not all((BUILD / name).is_file() for name in ("3ds-mcp-sim", "telemetry-test")):
        raise SystemExit("From the source root run make sim build/telemetry-test first")
    with (
        tempfile.TemporaryDirectory(prefix="3ds-mcp-dev-") as folder,
        Simulator(Path(folder) / "sd", binary=BUILD / "3ds-mcp-sim") as sim,
        Console("127.0.0.1", sim.keys["admin"], sim.port, workspace=folder) as client,
    ):
        app = subprocess.Popen([BUILD / "telemetry-test"], cwd=sim.root)
        try:
            for _ in range(100):
                if (sim.root / "dev/sample/state.json").exists():
                    break
                time.sleep(0.02)
            client.debug_control("sample", "pause")
            client.debug_control("sample", "step")
            client.debug_control("sample", "resume")
            metrics = client.performance("sample", duration_ms=2000)
            good = client.run_test("sample", "counter", collect=True)
            bad = client.run_test("sample", "intentional_failure")
            if not good["passed"] or bad["passed"]:
                raise RuntimeError("Unexpected test result")
            print(
                json.dumps(
                    {
                        "backend": client.connect()["backend"],
                        "performance": metrics,
                        "passed": good["passed"],
                        "negative_control": bad["passed"],
                        "temporary_artifacts": good["artifacts"]["sha256"],
                    },
                    indent=2,
                )
            )
        finally:
            app.terminate()
            app.wait(timeout=5)


if __name__ == "__main__":
    main()
