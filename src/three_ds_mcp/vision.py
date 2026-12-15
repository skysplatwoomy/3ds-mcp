"""Dual-screen observations, comparisons and bounded capture sessions."""

from __future__ import annotations

import hashlib
import io
import struct
import time
from dataclasses import dataclass
from typing import Literal

from PIL import Image, ImageChops, ImageStat

from .cancel import pause
from .protocol import Error, Op
from .workspace import private_output

Screen = Literal["top", "bottom", "both"]
PIXELS = 720 * 240 * 3


def unpack_rgb(records: list[bytes], expected: int = PIXELS) -> bytes:
    """Decode authenticated RGB runs without permitting unbounded expansion."""
    out = bytearray()
    for record in records:
        if len(record) < 4:
            raise Error("PROTOCOL", "Truncated RGB packet")
        if record[0] == 0 and (len(record) - 1) % 3 == 0:
            if len(out) + len(record) - 1 > expected:
                raise Error("PROTOCOL", "Oversized raw RGB packet")
            out.extend(record[1:])
        elif record[0] == 1 and (len(record) - 1) % 4 == 0:
            for count, rgb in struct.iter_unpack("B3s", memoryview(record)[1:]):
                if not count or len(out) + 3 * count > expected:
                    raise Error("PROTOCOL", "Invalid RGB run length")
                out.extend(rgb * count)
        else:
            raise Error("PROTOCOL", "Unknown RGB packet")
    if len(out) != expected:
        raise Error("PROTOCOL", "Incomplete RGB frame")
    return bytes(out)


def decode_status(data: bytes) -> dict:
    if len(data) != 32:
        raise Error("PROTOCOL", "Expected a 32-byte status record.")
    title, pid, applet, ticks, kernel, mv, media, battery, flags, model, _ = struct.unpack(
        "<QIIIIHBBBBH", data
    )
    return {
        "application_id": f"{title:016x}" if title else None,
        "pid": pid or None,
        "foreground": {0x101: "HOME", 0x300: "application", 0: "unknown"}.get(applet, "applet"),
        "applet_id": f"{applet:04x}",
        "media": {0: "NAND", 1: "SD", 2: "cartridge"}.get(media) if title else None,
        "tick_ms": ticks,
        "kernel": f"{kernel >> 24}.{(kernel >> 16) & 255}.{(kernel >> 8) & 255}"
        if kernel
        else None,
        "battery_mv": mv or None,
        "battery_level": battery or None,
        "charging": bool(flags & 2) if battery else None,
        "wifi": bool(flags & 1),
        "model": {2: "New 3DS", 4: "New 3DS XL", 5: "New 2DS XL"}.get(model, "New 3DS family"),
    }


@dataclass
class Observation:
    status: dict
    top: Image.Image
    bottom: Image.Image

    def png(self, screen: Literal["top", "bottom"]) -> bytes:
        stream = io.BytesIO()
        getattr(self, screen).save(stream, "PNG", compress_level=2)
        return stream.getvalue()

    def composite(self) -> Image.Image:
        image = Image.new("RGB", (400, 484), "#141b24")
        image.paste(self.top)
        image.paste(self.bottom, (40, 244))
        return image

    def digest(self, screen: Screen = "both") -> str:
        h = hashlib.blake2b(digest_size=16)
        for image in self.images(screen):
            h.update(image.tobytes())
        return h.hexdigest()

    def images(self, screen: Screen):
        if screen not in ("top", "bottom", "both"):
            raise ValueError("Choose top, bottom or both")
        return (self.top, self.bottom) if screen == "both" else (getattr(self, screen),)

    def difference(self, other: Observation, screen: Screen) -> float:
        """Largest screen's mean absolute RGB difference, normalized to 0..1."""
        return max(
            sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 765
            for a, b in zip(self.images(screen), other.images(screen))
        )


class Vision:
    def device_status(self) -> dict:
        """Read the running application, foreground applet, battery and system clock tick."""
        data = self.link.request(Op.STATUS)
        return {**decode_status(b"".join(data)), "backend": self.link.caps["backend"]}

    def observe(self) -> Observation:
        """Capture top (400×240, left eye) and bottom (320×240) RGB screens with device state."""
        packed = "packed" in self.link.ensure()["commands"]
        records = self.link.request(Op.PACKED if packed else Op.CAPTURE, limit=PIXELS + 32 + 64)
        if not records:
            raise Error("PROTOCOL", "Missing observation.")
        status = decode_status(records[0])
        pixels = unpack_rgb(records[1:]) if packed else b"".join(records[1:])
        status["transfer"] = {
            "encoding": "rgb-runs" if packed else "rgb",
            "image_bytes": sum(map(len, records[1:])),
        }
        if len(pixels) != PIXELS:
            raise Error("PROTOCOL", "Truncated screen pair.")
        obs = Observation(
            {**status, "backend": self.link.caps["backend"]},
            Image.frombytes("RGB", (400, 240), pixels[: 400 * 240 * 3]),
            Image.frombytes("RGB", (320, 240), pixels[400 * 240 * 3 :]),
        )
        obs.status["screen_hash"] = obs.digest()
        obs.status["screen_hashes"] = {name: obs.digest(name) for name in ("top", "bottom")}
        return obs

    def screenshot(self, name: str = "screen") -> dict:
        """Save both native PNGs under the local artifact directory using a new name."""
        obs = self.observe()
        paths = {screen: self.output(f"{name}-{screen}.png") for screen in ("top", "bottom")}
        if any(p.exists() for p in paths.values()):
            raise FileExistsError("Choose an unused screenshot name")
        for screen, path in paths.items():
            with private_output(path) as stream:
                stream.write(obs.png(screen))
        return {**obs.status, "paths": {s: str(p) for s, p in paths.items()}}

    def _wait(self, stable_ms, screen, timeout_ms, interval_ms, threshold, baseline):
        if (
            not 0 <= threshold <= 1
            or not 10 <= interval_ms <= 5000
            or not 1 <= timeout_ms <= 120000
        ):
            raise ValueError("Invalid threshold, polling interval or timeout")
        if screen not in ("top", "bottom", "both"):
            raise ValueError("Choose top, bottom or both")
        if baseline is not None and (
            len(baseline) != 32 or any(c not in "0123456789abcdef" for c in baseline)
        ):
            raise ValueError("Use the exact 32-digit hash for the selected screen from observe")
        start = time.monotonic()
        finish = start + timeout_ms / 1000
        anchor = self.observe()
        first = time.monotonic()
        while True:
            remaining = finish - time.monotonic()
            if remaining <= 0:
                raise Error("TIMEOUT", "Screen condition did not occur before timeout.")
            if baseline and anchor.digest(screen) != baseline:
                return anchor
            pause(min(remaining, interval_ms / 1000))
            if time.monotonic() >= finish:
                continue
            obs = self.observe()
            now = time.monotonic()
            if now > finish:
                continue
            changed = obs.difference(anchor, screen) > threshold
            if stable_ms is None:
                if changed or (baseline and obs.digest(screen) != baseline):
                    return obs
            elif changed:
                first = now
                anchor = obs
            elif (now - first) * 1000 >= stable_ms:
                return obs

    def wait_for_change(
        self,
        screen: Screen = "both",
        timeout_ms: int = 5000,
        interval_ms: int = 100,
        threshold: float = 0.0,
        baseline_hash: str | None = None,
    ) -> Observation:
        """Wait for a visual change. Optionally compare against an earlier exact screen hash."""
        return self._wait(None, screen, timeout_ms, interval_ms, threshold, baseline_hash)

    def wait_for_stable(
        self,
        stable_ms: int = 400,
        screen: Screen = "both",
        timeout_ms: int = 8000,
        interval_ms: int = 100,
        threshold: float = 0.002,
    ) -> Observation:
        """Require a stable interval relative to its first frame. Threshold is mean RGB delta / 255."""
        if not 1 <= stable_ms < timeout_ms:
            raise ValueError("stable_ms must be positive and below timeout_ms")
        return self._wait(stable_ms, screen, timeout_ms, interval_ms, threshold, None)

    def record(self, name: str = "clip.gif", duration_ms: int = 2000, fps: int = 5) -> dict:
        """Save a short vertically stacked dual-screen GIF with measured timing, up to 100 samples."""
        if (
            not name.lower().endswith(".gif")
            or not 100 <= duration_ms <= 15000
            or not 1 <= fps <= 15
        ):
            raise ValueError("Use .gif, 100..15000 ms and 1..15 fps")
        path = self.output(name)
        if path.exists():
            raise FileExistsError(path)
        frames, times = [], []
        start = time.monotonic()
        while len(frames) < 100 and time.monotonic() - start < duration_ms / 1000:
            frames.append(self.observe().composite())
            times.append(time.monotonic())
            target = min(start + duration_ms / 1000, start + len(frames) / fps)
            pause(max(0.0, target - time.monotonic()))
        end = time.monotonic()
        delays = [max(10, round((b - a) * 1000)) for a, b in zip(times, times[1:] + [end])]
        with private_output(path) as stream:
            frames[0].save(
                stream, "GIF", save_all=True, append_images=frames[1:], duration=delays, loop=0
            )
        return {
            "path": str(path),
            "samples": len(frames),
            "elapsed_ms": round((end - start) * 1000),
            "frame_times_ms": [round((t - start) * 1000) for t in times],
        }
