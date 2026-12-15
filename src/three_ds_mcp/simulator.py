"""Loopback driver for the same C protocol engine linked into the KIP."""

from __future__ import annotations

import secrets
import subprocess
from pathlib import Path

from .protocol import ROLES


class Simulator:
    def __init__(
        self,
        root: Path,
        port: int = 0,
        keys: dict[str, bytes] | None = None,
        binary: Path | None = None,
    ):
        self.keys = keys or {"admin": secrets.token_bytes(16)}
        self.root = Path(root).resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        binary = binary or Path(__file__).resolve().parents[2] / "build" / "3ds-mcp-sim"
        if not binary.is_file():
            raise RuntimeError("Run make sim in the source checkout first.")
        if not 0 <= port <= 65535 or any(
            k not in ROLES or len(v) != 16 or not any(v) for k, v in self.keys.items()
        ):
            raise ValueError("Invalid port, role or key")
        self.process = subprocess.Popen(
            [str(binary.resolve()), str(self.root), str(port)],
            stdout=subprocess.PIPE,
            stdin=subprocess.PIPE,
        )
        assert self.process.stdin and self.process.stdout
        try:
            self.process.stdin.write(b"".join(self.keys.get(r, bytes(16)) for r in ROLES))
            self.process.stdin.close()
            self.port = int(self.process.stdout.readline())
        except BaseException:
            self.close()
            raise

    def close(self):
        self.process.terminate()
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=3)
        finally:
            self.process.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
