"""Compile atomic actions into validated, device-timed pad states."""

from __future__ import annotations

import struct
import threading
import time
from dataclasses import dataclass, replace

from .cancel import pause
from .protocol import Error, Op

BUTTONS = (
    "A",
    "B",
    "SELECT",
    "START",
    "RIGHT",
    "LEFT",
    "UP",
    "DOWN",
    "R",
    "L",
    "X",
    "Y",
    "ZL",
    "ZR",
    "HOME",
)
PAD = struct.Struct("<HhhhhhhH")
Buttons = str | list[str]


def buttons(names: Buttons) -> int:
    if isinstance(names, str):
        names = names.upper().replace("+", ",").split(",")
    if not names:
        raise ValueError("Provide at least one button")
    bits = 0
    for name in names:
        try:
            bits |= 1 << BUTTONS.index(name.strip().upper())
        except (AttributeError, ValueError) as exc:
            raise ValueError(f"Unknown button {name!r}. Use {', '.join(BUTTONS)}") from exc
    return bits


def point(x, y):
    if type(x) is not int or type(y) is not int or not (0 <= x < 320 and 0 <= y < 240):
        raise ValueError("Touch coordinates must be integers in 0..319, 0..239")
    return x, y


def axis(value):
    if type(value) not in (int, float) or not -1 <= value <= 1:
        raise ValueError("Analog values must be in [-1,1]")
    return round(value * 1000)


@dataclass(frozen=True)
class State:
    keys: int = 0
    x: int = -1
    y: int = -1
    cx: int = 0
    cy: int = 0
    rx: int = 0
    ry: int = 0

    def pack(self, ms=0) -> bytes:
        if type(ms) is not int or not 0 <= ms <= 15000:
            raise ValueError("Duration outside 0..15000 ms")
        return PAD.pack(self.keys, self.x, self.y, self.cx, self.cy, self.rx, self.ry, ms)


def compile_sequence(steps: list[dict], initial: State) -> tuple[bytes, State, int]:
    """Lower high-level steps to a tape ending with one explicit untimed state."""
    state = initial
    pieces = []
    total = 0
    if not 1 <= len(steps) <= 255:
        raise ValueError("Expected 1..255 steps")
    for original in steps:
        if not isinstance(original, dict):
            raise TypeError("Each step must be an object")
        step = original.copy()
        kind = step.pop("action", None)
        ms = step.pop(
            "duration_ms",
            {"hold": 0, "release": 0, "release_all": 0, "swipe": 300, "wait": 100}.get(kind, 80),
        )
        if (
            type(ms) is not int
            or not 0 <= ms <= 15000
            or (ms == 0 and kind not in ("hold", "release", "release_all"))
        ):
            raise ValueError("Use a positive duration in milliseconds")
        total += ms
        if total > 15000:
            raise ValueError("Sequences are limited to 15 seconds")
        active = state
        if kind in ("press", "hold", "release"):
            keys = buttons(step.pop("buttons", []))
            active = replace(
                state, keys=state.keys & ~keys if kind == "release" else state.keys | keys
            )
            if kind != "press":
                state = active
        elif kind == "release_all":
            state = active = State()
        elif kind == "touch":
            x, y = point(step.pop("x", None), step.pop("y", None))
            active = replace(state, x=x, y=y)
        elif kind == "swipe":
            x, y = point(step.pop("x", None), step.pop("y", None))
            end_x, end_y = point(step.pop("end_x", None), step.pop("end_y", None))
            if ms < 32:
                raise ValueError("Swipes require at least 32 ms")
            count = min(120, max(2, ms // 16))
            for i in range(count):
                xx = round(x + (end_x - x) * i / (count - 1))
                yy = round(y + (end_y - y) * i / (count - 1))
                pieces.append(
                    replace(state, x=xx, y=yy).pack(ms * (i + 1) // count - ms * i // count)
                )
            ms = 0
        elif kind in ("circle_pad", "c_stick"):
            x, y = axis(step.pop("x", None)), axis(step.pop("y", None))
            active = (
                replace(state, cx=x, cy=y) if kind == "circle_pad" else replace(state, rx=x, ry=y)
            )
        elif kind == "state":
            # Explicit simultaneous input, e.g. hold UP while dragging and turning.
            if "buttons" in step:
                active = replace(active, keys=active.keys | buttons(step.pop("buttons")))
            for key in ("touch", "circle_pad", "c_stick"):
                if key not in step:
                    continue
                coords = step.pop(key)
                if not isinstance(coords, (list, tuple)) or len(coords) != 2:
                    raise ValueError(f"{key} must be a two-number array")
                if key == "touch":
                    x, y = point(*coords)
                    active = replace(active, x=x, y=y)
                elif key == "circle_pad":
                    active = replace(active, cx=axis(coords[0]), cy=axis(coords[1]))
                else:
                    active = replace(active, rx=axis(coords[0]), ry=axis(coords[1]))
        elif kind != "wait":
            raise ValueError(f"Unknown sequence action {kind!r}")
        if step:
            raise ValueError(f"Unexpected fields for {kind}: {', '.join(step)}")
        if ms:
            pieces.append(active.pack(ms))
        if len(pieces) > 255:
            raise ValueError("Sequence expands beyond 255 timed states")
    return b"".join(pieces) + state.pack(), state, total


class Actions:
    def _init_pad(self):
        self._state = State()
        self._held_generation = -1
        self._heartbeat_stop = threading.Event()
        self._heartbeat_thread = None
        self._expiry = 0.0

    def _heartbeat(self):
        while not self._heartbeat_stop.wait(0.55):
            with self.link.lock:
                if self._state == State():
                    continue
                if not self.link.sock or self._held_generation != self.link.generation:
                    self._state = State()
                    continue
                try:
                    if time.monotonic() >= self._expiry:
                        self.release_all()
                    elif time.monotonic() - self.link.last_use > 0.4:
                        self.link.request(Op.PING, timeout=1)
                except Error:
                    self._state = State()
                    self.link.close()

    @staticmethod
    def _validate_settle(settle_ms):
        if type(settle_ms) is not int or not 0 <= settle_ms <= 15000:
            raise ValueError("settle_ms must be 0..15000")

    def _after(self, summary, observe_after, settle_ms):
        if settle_ms:
            pause(settle_ms / 1000)
        return self.observe() if observe_after else summary

    def execute_sequence(self, steps: list[dict], observe_after: bool = False, settle_ms: int = 0):
        """Run a tape on the device. Steps have action, duration_ms, and buttons or coordinates.
        Actions: press, hold, release, release_all, wait, touch, swipe, circle_pad, c_stick, state.
        Use wait between repeated taps. State accepts simultaneous buttons, touch, circle_pad and c_stick arrays.
        """
        self._validate_settle(settle_ms)
        with self.link.lock:
            self.link.ensure()
            if self._held_generation != self.link.generation:
                self._state = State()
            raw, final, total = compile_sequence(steps, self._state)
            try:
                self.link.request(Op.INPUT, raw, timeout=self.link.timeout + total / 1000)
            except Error:
                self._state = State()
                self.link.close()
                raise
            self._state = final
            self._held_generation = self.link.generation
            if final != State():
                self._expiry = time.monotonic() + 60
                if not self._heartbeat_thread or not self._heartbeat_thread.is_alive():
                    self._heartbeat_stop.clear()
                    self._heartbeat_thread = threading.Thread(target=self._heartbeat, daemon=True)
                    self._heartbeat_thread.start()
            summary = {
                "states": len(raw) // PAD.size,
                "duration_ms": total,
                "held": [b for i, b in enumerate(BUTTONS) if final.keys & 1 << i],
            }
        return self._after(summary, observe_after, settle_ms)

    def press(
        self,
        buttons: Buttons,
        duration_ms: int = 80,
        observe_after: bool = False,
        settle_ms: int = 0,
    ):
        """Press one button or a chord, including HOME. Example: A or L+R+A."""
        return self.execute_sequence(
            [{"action": "press", "buttons": buttons, "duration_ms": duration_ms}],
            observe_after,
            settle_ms,
        )

    def hold(self, buttons: Buttons, observe_after: bool = False, settle_ms: int = 0):
        """Keep buttons held in this session. Auto-release after 60 s without another input."""
        return self.execute_sequence(
            [{"action": "hold", "buttons": buttons}], observe_after, settle_ms
        )

    def release(self, buttons: Buttons, observe_after: bool = False, settle_ms: int = 0):
        """Release part of a held chord."""
        return self.execute_sequence(
            [{"action": "release", "buttons": buttons}], observe_after, settle_ms
        )

    def release_all(self, observe_after: bool = False, settle_ms: int = 0):
        """Return all redirected controls to neutral."""
        return self.execute_sequence([{"action": "release_all"}], observe_after, settle_ms)

    def touch(
        self, x: int, y: int, duration_ms: int = 80, observe_after: bool = False, settle_ms: int = 0
    ):
        """Tap the 320×240 touch screen, with (0,0) at the top left."""
        return self.execute_sequence(
            [{"action": "touch", "x": x, "y": y, "duration_ms": duration_ms}],
            observe_after,
            settle_ms,
        )

    def swipe(
        self,
        x: int,
        y: int,
        end_x: int,
        end_y: int,
        duration_ms: int = 300,
        observe_after: bool = False,
        settle_ms: int = 0,
    ):
        """Drag between two touch-screen coordinates, including both endpoints."""
        return self.execute_sequence(
            [
                {
                    "action": "swipe",
                    "x": x,
                    "y": y,
                    "end_x": end_x,
                    "end_y": end_y,
                    "duration_ms": duration_ms,
                }
            ],
            observe_after,
            settle_ms,
        )

    def circle_pad(
        self,
        x: float,
        y: float,
        duration_ms: int = 150,
        observe_after: bool = False,
        settle_ms: int = 0,
    ):
        """Move the Circle Pad. Values range from -1 to 1, positive right and up."""
        return self.execute_sequence(
            [{"action": "circle_pad", "x": x, "y": y, "duration_ms": duration_ms}],
            observe_after,
            settle_ms,
        )

    def c_stick(
        self,
        x: float,
        y: float,
        duration_ms: int = 150,
        observe_after: bool = False,
        settle_ms: int = 0,
    ):
        """Move the New 3DS C-stick. Values range from -1 to 1, positive right and up."""
        return self.execute_sequence(
            [{"action": "c_stick", "x": x, "y": y, "duration_ms": duration_ms}],
            observe_after,
            settle_ms,
        )

    def type_text(
        self,
        text: str,
        keymap: dict[str, list[int]],
        tap_ms: int = 55,
        gap_ms: int = 55,
        observe_after: bool = False,
        settle_ms: int = 0,
    ):
        """Tap a visible keyboard using a character-to-[x,y] map. No clipboard or implicit submit."""
        if not text or len(text) > 120 or not 1 <= tap_ms <= 1000 or not 1 <= gap_ms <= 1000:
            raise ValueError("Use 1..120 mapped characters and 1..1000 ms timing")
        missing = set(text) - keymap.keys()
        if missing:
            raise ValueError(f"Missing coordinates for {len(missing)} character(s)")
        steps = []
        for char in text:
            x, y = keymap[char]
            steps.extend(
                [
                    {"action": "touch", "x": x, "y": y, "duration_ms": tap_ms},
                    {"action": "wait", "duration_ms": gap_ms},
                ]
            )
        return self.execute_sequence(steps, observe_after, settle_ms)
