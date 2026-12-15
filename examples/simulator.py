"""Self-contained loopback smoke test. Requires make sim in this checkout."""

import json
import tempfile
from pathlib import Path

from three_ds_mcp import Console
from three_ds_mcp.simulator import Simulator


def main():
    binary = Path(__file__).resolve().parents[1] / "build/3ds-mcp-sim"
    with (
        tempfile.TemporaryDirectory(prefix="3ds-mcp-demo-") as folder,
        Simulator(Path(folder) / "sd", binary=binary) as sim,
        Console("127.0.0.1", sim.keys["admin"], sim.port, workspace=folder) as console,
    ):
        assert console.connect()["backend"] == "simulator"
        start = console.observe()
        view = console.execute_sequence(
            [
                {"action": "press", "buttons": "L+A", "duration_ms": 80},
                {"action": "wait", "duration_ms": 80},
                {
                    "action": "swipe",
                    "x": 40,
                    "y": 30,
                    "end_x": 150,
                    "end_y": 220,
                    "duration_ms": 120,
                },
            ],
            observe_after=True,
            settle_ms=40,
        )
        assert start.digest() != view.digest()
        console.release_all()
        console.sd_write("demo.txt", "hello")
        assert console.read_bytes("demo.txt") == b"hello"
        print(
            json.dumps(
                {
                    "backend": view.status["backend"],
                    "top": view.top.size,
                    "bottom": view.bottom.size,
                    "changed": True,
                    "sd_verified": True,
                    "installed": console.list_titles(),
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
