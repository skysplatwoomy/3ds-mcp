"""Cancellation shared by the MCP worker and synchronous SDK operations."""

from __future__ import annotations

import threading
import time
from contextvars import ContextVar

signal: ContextVar[threading.Event | None] = ContextVar("m3_cancel", default=None)


def checkpoint():
    flag = signal.get()
    if flag is not None and flag.is_set():
        raise InterruptedError("MCP request cancelled")


def pause(seconds: float):
    flag = signal.get()
    if flag is None:
        time.sleep(seconds)
    elif flag.wait(seconds):
        checkpoint()
