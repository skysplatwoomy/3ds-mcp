from __future__ import annotations

import struct
import time
from pathlib import Path

from .actions import Actions, State
from .cancel import pause
from .crashes import Crashes
from .development import Development
from .protocol import PORT, Error, Link, Op
from .saves import Saves
from .storage import Storage
from .titles import Titles
from .vision import Vision
from .workspace import local_path


class Console(Actions, Vision, Storage, Titles, Saves, Development, Crashes):
    """A synchronous client. Keep it open across tool calls and close to release all input."""

    def __init__(
        self,
        host: str,
        key: bytes,
        port: int = PORT,
        *,
        workspace: Path | str = ".",
        timeout: float = 8,
    ):
        self.link = Link(host, key, port, timeout)
        self.workspace = Path(workspace).expanduser().resolve(strict=True)
        if not self.workspace.is_dir():
            raise NotADirectoryError(self.workspace)
        self._credential_path = None
        self._init_pad()

    def _local(self, relative: str, output: bool = False) -> Path:
        return local_path(self.workspace, relative, self._credential_path, output)

    def output(self, name):
        return self._local(name, True)

    def connect(self) -> dict:
        """Authenticate or reuse the paired connection and return negotiated capabilities."""
        return self.link.ensure()

    def close(self):
        self._heartbeat_stop.set()
        with self.link.lock:
            self.link.close()
            self._state = State()
        if self._heartbeat_thread:
            self._heartbeat_thread.join(timeout=2)
            self._heartbeat_thread = None

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *exc):
        self.close()

    def reconnect(self, timeout_ms: int = 10000) -> dict:
        """Drop held input and retry authentication after sleep or network loss."""
        if not 0 <= timeout_ms <= 120000:
            raise ValueError("timeout_ms must be 0..120000")
        self.close()
        deadline = time.monotonic() + timeout_ms / 1000
        while True:
            try:
                # A zero retry window still permits a single ordinary connection attempt.
                return self.link.connect(
                    max(0, deadline - time.monotonic()) if timeout_ms else None
                )
            except Error as exc:
                if exc.code != "CONNECT" or time.monotonic() >= deadline:
                    raise
                pause(min(0.5, max(0, deadline - time.monotonic())))

    def ping(self) -> dict:
        """Measure one authenticated round trip after connection setup."""
        self.link.ensure()
        start = time.monotonic()
        self.link.request(Op.PING)
        return {"latency_ms": round(1000 * (time.monotonic() - start), 3)}

    def firmware(self) -> dict:
        """Identify the release, upstream commit and configuration format checked by the resident."""
        data = b"".join(self.link.request(Op.SYSTEM, limit=12))
        if len(data) != 12:
            raise Error("PROTOCOL", "Missing firmware profile")
        version, commit, fmt = struct.unpack("<III", data)
        if self.link.caps["backend"] == "simulator":
            return {"backend": "simulator", "luma": None}
        label = f"{version >> 24}.{version >> 16 & 255}"
        if version >> 8 & 255:
            label += f".{version >> 8 & 255}"
        return {
            "backend": "rosalina",
            "luma": label,
            "commit": f"{commit:08x}",
            "config_format": f"{fmt >> 16}.{fmt & 65535}",
        }

    def diagnostics(self) -> dict:
        """Return negotiated features, system state and round-trip latency without secrets."""
        return {
            **self.connect(),
            **self.ping(),
            "firmware": self.firmware(),
            "status": self.device_status(),
        }
