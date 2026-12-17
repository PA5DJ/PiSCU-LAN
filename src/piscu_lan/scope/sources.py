"""Scope sources. Each delivers 4096-byte bodies in the network format."""

from __future__ import annotations

import asyncio
import logging
import math
import random
import threading
import time
from collections.abc import Callable
from typing import Protocol

from ..pacing import run_paced
from ..protocol.constants import SCOPE_BODY_LEN

log = logging.getLogger(__name__)

FrameCallback = Callable[[bytes], None]

#: Bins per receiver in the radio's frame, per the FT-710 write-up.
BINS_PER_RX = 850


class ScopeSource(Protocol):
    async def start(self, on_frame: FrameCallback) -> None: ...
    async def stop(self) -> None: ...


# ----------------------------------------------------------------- transform


def usb_to_network(frame: bytes, mode: str = "passthrough") -> bytes:
    """Turn a radio (FT4222) frame into a network scope body.

    UNVERIFIED hypothesis: the SCU-LAN10 forwards the USB frame unchanged.
    Both are 4096 bytes and inverted (0 = strong); the USB frame has
    2 x 850 bins and the network marker sits near byte 1700, where clients
    use ``marker // 2 = 850`` bins. ``invert`` is there in case the
    polarity turns out to differ.
    """
    if len(frame) != SCOPE_BODY_LEN:
        raise ValueError(f"scope frame must be {SCOPE_BODY_LEN} bytes, got {len(frame)}")
    if mode == "passthrough":
        return frame
    if mode == "invert":
        return bytes(255 - b for b in frame)
    raise ValueError(f"unknown scope transform {mode!r}")


class RateLimiter:
    """Drops frames so that on average at most ``max_fps`` pass (0 = no limit).

    Keeps a schedule rather than the time of the last frame, so 30 fps in
    gives 25 fps out, not every other frame.

    The radio's clock is never exactly ours: an FTDX10 sends 25.002 fps. The
    margin keeps that from costing a frame, a visible hitch, every few minutes.
    """

    MARGIN = 1.02

    def __init__(self, max_fps: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.interval = 1.0 / (max_fps * self.MARGIN) if max_fps > 0 else 0.0
        self.clock = clock
        self._next = -math.inf

    def allow(self) -> bool:
        if self.interval == 0:
            return True
        now = self.clock()
        if now < self._next:
            return False
        # No credit for long gaps: at most one interval of catch-up.
        self._next = max(self._next, now - self.interval) + self.interval
        return True


class ScopeHealth:
    """How the scope is doing, for the status LED on the HAT: "good" while frames come in,
    "bad" when bits come in but frames go wrong or are not found, "none" when nothing comes in."""

    BAD_HOLD = 3.0  # a frame that went wrong shows this long
    QUIET = 1.0  # no frames for this long: no longer good

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.last_good = self.last_bad = self.last_data = -math.inf

    def good(self) -> None:
        self.last_good = self.last_data = self.clock()

    def bad(self) -> None:
        self.last_bad = self.last_data = self.clock()

    def data(self) -> None:
        self.last_data = self.clock()

    def state(self) -> str:
        now = self.clock()
        if now - self.last_bad < self.BAD_HOLD:
            return "bad"
        if now - self.last_good < self.QUIET:
            return "good"
        if now - self.last_data < self.QUIET:
            return "bad"  # bits, but no frame in them
        return "none"


#: The one scope of this program; its sources report here.
HEALTH = ScopeHealth()


# ----------------------------------------------------------------- simulated


class SimulatedScope:
    """Noise floor with a few drifting signals, laid out like the real frames:
    2 x 850 bins, a ``0x01`` marker at 1700, then a flat reference block."""

    def __init__(self, fps: float = 25.0, seed: int | None = None) -> None:
        self.fps = fps
        self._rng = random.Random(seed)
        self._t = 0
        self._task: asyncio.Task | None = None
        self._on_frame: FrameCallback | None = None

    def next_frame(self) -> bytes:
        rng = self._rng
        self._t += 1
        rx = []
        for i in range(BINS_PER_RX):
            v = 215 + rng.randint(-12, 12)
            for center, strength, width in (
                (200, 150, 3),
                (425 + int(40 * math.sin(self._t / 50)), 120, 6),
                (700, 90 + int(40 * math.sin(self._t / 13)), 2),
            ):
                d = abs(i - center)
                if d <= width * 3:
                    v -= int(strength * math.exp(-(d / width) ** 2))
            rx.append(max(2, min(255, v)))
        frame = bytes(rx) + bytes(rx[::-1]) + b"\x01" + bytes([233]) * (SCOPE_BODY_LEN - 2 * BINS_PER_RX - 1)
        return frame

    def _tick(self) -> None:
        if self._on_frame is not None:
            HEALTH.good()
            self._on_frame(self.next_frame())

    async def start(self, on_frame: FrameCallback) -> None:
        self._on_frame = on_frame
        self._task = asyncio.create_task(run_paced(1.0 / self.fps, self._tick), name="scope-source")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None


# -------------------------------------------------------------------- FT4222


class FT4222Scope:
    """Reads frames from the radio's FT4222 in a thread.

    ``device_factory`` returns an object with ``open()``, ``read_frame()``
    and ``close()`` (see :class:`~piscu_lan.scope.ft4222.FT4222Device`).
    If the device is missing or fails, it is reopened every ``retry`` seconds.
    """

    def __init__(
        self,
        device_factory: Callable[[], object],
        transform: str = "passthrough",
        max_fps: float = 25.0,
        retry: float = 2.0,
    ) -> None:
        usb_to_network(bytes(SCOPE_BODY_LEN), transform)  # validate the mode early
        self.device_factory = device_factory
        self.transform = transform
        self.limiter = RateLimiter(max_fps)
        self.retry = retry
        self.paused = threading.Event()  # set while transmitting (phase 4)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._on_frame: FrameCallback | None = None

    async def start(self, on_frame: FrameCallback) -> None:
        self._loop = asyncio.get_running_loop()
        self._on_frame = on_frame
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="ft4222", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            dev = self.device_factory()
            try:
                dev.open()
            except OSError as exc:
                log.warning("scope device: %s", exc)
                self._stop.wait(self.retry)
                continue
            log.info("scope reading from FT4222")
            try:
                while not self._stop.is_set():
                    frame = dev.read_frame()
                    HEALTH.good()
                    if self.paused.is_set() or not self.limiter.allow():
                        continue
                    body = usb_to_network(frame, self.transform)
                    if self._loop is not None and self._on_frame is not None:
                        self._loop.call_soon_threadsafe(self._on_frame, body)
            except (OSError, ValueError) as exc:
                log.warning("scope read failed: %s", exc)
                self._stop.wait(self.retry)
            finally:
                try:
                    dev.close()
                except OSError:
                    pass

    async def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            await asyncio.get_running_loop().run_in_executor(None, self._thread.join, 3.0)
            self._thread = None
