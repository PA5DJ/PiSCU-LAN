"""FT8 and FT4, receiving only (a trial): the Pi decodes the radio's sound itself, with WSJT-X's jt9.

No sound leaves the Pi for this: the browser gets the decoded messages. Recording goes in slots of 15 s
(FT8) or 7.5 s (FT4) on the Pi's own clock. Each slot becomes a WAV file for jt9, which runs as programs of
its own at the lowest priority, so the radio link and the scope go first. FT8 is split over three
processor cores, each with a part of the band.

Only for a Pi 4 or later: measured there, a busy FT8 slot takes about 7 s this way, FT4 about 1.4 s.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import re
import shutil
import tempfile
import time
import wave
from array import array
from collections import deque
from collections.abc import Callable
from operator import mul
from pathlib import Path

from .. import detect
from ..server.udp import ScuLanServer

log = logging.getLogger(__name__)

#: Where the installer unpacks jt9 and the libraries it needs.
FOLDER = Path("/opt/piscu-lan/ft8")
#: systemd-timesyncd makes this file once the clock was set over the network.
CLOCK_SET = Path("/run/systemd/timesync/synchronized")
RATE = 12000  # what jt9 takes
CHUNK = 0.01  # s of sound per call from the server
#: The band that is searched (Hz), and how far the parts overlap: a signal is 50 (FT8) or 83 Hz (FT4) wide.
LOW, HIGH, OVERLAP = 200, 3000, 50
#: Slot (s), how much of it is decoded (s, as WSJT-X does), jt9's options, parts of the band.
MODES = {
    "FT8": (15.0, 14.4, ("-8", "-d", "2"), 3),
    "FT4": (7.5, 6.1, ("-5", "-d", "3"), 1),
}
#: Messages kept for a page that opens later.
KEEP = 300
#: Without sound for this long (s) the page is told.
SILENCE = 2.0
LINE = re.compile(r"^\d{4,6}\s+(-?\d+)\s+(-?[\d.]+)\s+(\d+)\s+[~+]\s+(.*\S)")


def fast_enough(model: str) -> bool:
    """A Pi 4 or later: "Raspberry Pi 4 Model B", "Raspberry Pi 500", "Raspberry Pi Compute Module 5"."""
    match = re.match(r"Raspberry Pi (?:Compute Module )?(\d+)", model)
    return match is not None and int(match[1]) >= 4


def parse_line(line: str) -> dict | None:
    """One line of jt9: SNR (dB), time offset (s), audio frequency (Hz) and the message. None for other lines."""
    match = LINE.match(line)
    if match is None:
        return None
    # At the end WSJT-X remarks how it found a weak one ("a1") and that it is not sure ("?").
    text = re.sub(r"(\s+\?)?(\s+a\d+)?$", "", match[4])
    return {"snr": int(match[1]), "dt": float(match[2]), "hz": int(match[3]), "text": " ".join(text.split())}


def _filter() -> list[list[float]]:
    """A low-pass of 36 taps at 48 kHz (6 kHz), as three phases with the newest sample last.
    Above 9 kHz it has to be silent; what folds back between 3 and 6 kHz is outside the band searched."""
    taps = []
    for n in range(36):
        x = (n - 17.5) * 0.25  # 2 * 6000 / 48000
        window = 0.42 - 0.5 * math.cos(2 * math.pi * (n + 0.5) / 36) + 0.08 * math.cos(4 * math.pi * (n + 0.5) / 36)
        taps.append(math.sin(math.pi * x) / (math.pi * x) * window)
    phases = [taps[p::3][::-1] for p in range(3)]
    return [[t / sum(phase) for t in phase] for phase in phases]


class To12k:
    """16 to 12 kHz mono, in blocks of a multiple of four samples."""

    PHASES = _filter()

    def __init__(self) -> None:
        self._past = array("h", bytes(22))

    def __call__(self, samples: array) -> array:
        x = self._past + samples
        out = array("h", bytes(len(samples) * 3 // 2))
        for m in range(len(out)):
            base, phase = divmod(4 * m, 3)
            value = round(sum(map(mul, self.PHASES[phase], x[base : base + 12])))
            out[m] = max(-32768, min(32767, value))
        self._past = x[-11:]
        return out


class Recorder:
    """Cuts the sound into slots on the clock. A slot that was joined halfway is left out."""

    def __init__(self, mode: str) -> None:
        self.slot, length, *_ = MODES[mode]
        self.length = round(length * RATE)
        self._number: int | None = None
        self._sound: array | None = None
        self._convert = To12k()

    def feed(self, samples: array, now: float) -> tuple[float, array] | None:
        """``now`` is when these samples were complete. Returns (start of the slot, sound) when one is full."""
        converted = self._convert(samples)
        begin = now - len(samples) / 16000
        number = int(begin // self.slot)
        into = begin - number * self.slot
        if number != self._number:
            self._number = number
            self._sound = array("h") if into < 0.5 else None
        if self._sound is None:
            return None
        behind = round(into * RATE) - len(self._sound)
        if behind > RATE // 10:  # sound got lost: silence keeps the rest in its place
            self._sound.extend(array("h", bytes(2 * behind)))
        self._sound.extend(converted)
        if len(self._sound) < self.length:
            return None
        sound, self._sound = self._sound[: self.length], None
        return number * self.slot, sound


class Digi:
    def __init__(
        self, server: Callable[[], ScuLanServer | None], folder: Path = FOLDER, model: Callable[[], str] | None = None
    ) -> None:
        self._server = server
        self._folder = folder
        self._model = model or (lambda: detect.pi_model())
        self.mode = ""  # "FT8", "FT4" or "" when it does not run
        self.messages: deque[dict] = deque(maxlen=KEEP)
        self.pages: set[asyncio.Queue[dict]] = set()
        self._recorder: Recorder | None = None
        self._attached: ScuLanServer | None = None
        self._heard = 0.0
        self._running: asyncio.Task | None = None
        self._decoding: asyncio.Task | None = None

    @property
    def supported(self) -> bool:
        return fast_enough(self._model())

    @property
    def jt9(self) -> Path:
        return self._folder / "usr/bin/jt9"

    def problem(self) -> str:
        """Why it cannot run on this Pi; "" when it can."""
        if not self.supported:
            return "FT8 and FT4 need a Raspberry Pi 4 or later."
        return "" if self.jt9.exists() else "The decoder is not installed: run the installer again."

    def state(self) -> dict:
        """What the page shows besides the messages."""
        return {
            "type": "state",
            "mode": self.mode,
            "problem": self.problem(),
            "clock": CLOCK_SET.exists(),
            "sound": time.monotonic() - self._heard < SILENCE,
        }

    def join(self) -> asyncio.Queue[dict]:
        page: asyncio.Queue[dict] = asyncio.Queue()
        self.pages.add(page)
        return page

    def leave(self, page: asyncio.Queue[dict]) -> None:
        self.pages.discard(page)

    def _tell(self, message: dict) -> None:
        for page in self.pages:
            if page.qsize() < KEEP:  # a page that does not read misses some
                page.put_nowait(message)

    # ------------------------------------------------------------- start, stop

    async def set_mode(self, mode: str) -> None:
        if mode not in ("", *MODES):
            raise ValueError("no such mode")
        if mode and (problem := self.problem()):
            raise ValueError(problem)
        if mode == self.mode:
            return
        await self.stop()
        if mode:
            self.mode = mode
            self._recorder = Recorder(mode)
            self._running = asyncio.create_task(self._run(), name="digi")
            log.info("%s: decoding", mode)

    async def stop(self) -> None:
        if self.mode:
            log.info("%s: stopped", self.mode)
        self.mode, self._recorder = "", None
        tasks = [t for t in (self._running, self._decoding) if t is not None]
        self._running = self._decoding = None
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._attach(None)

    async def _run(self) -> None:
        while True:  # saving the settings makes a new server
            self._attach(self._server())
            await asyncio.sleep(1)

    def _attach(self, server: ScuLanServer | None) -> None:
        if server is self._attached:
            return
        if self._attached is not None and self._feed in self._attached.audio_listeners:
            self._attached.audio_listeners.remove(self._feed)
        self._attached = server
        if server is not None:
            server.audio_listeners.append(self._feed)

    # --------------------------------------------------------------- decoding

    def _feed(self, chunk: bytes) -> None:
        self._heard = time.monotonic()
        if self._recorder is None:
            return
        full = self._recorder.feed(array("h", chunk)[0::2], time.time())  # channel 0: the main receiver
        if full is None:
            return
        start, sound = full
        if self._decoding is not None and not self._decoding.done():
            log.warning("%s: still decoding, a slot is skipped", self.mode)
            self._tell({"type": "slot", "at": start, "found": 0, "skipped": True})
            return
        self._decoding = asyncio.create_task(self._decode(self.mode, start, sound), name="digi-decode")

    async def _decode(self, mode: str, start: float, sound: array) -> None:
        slot, _, options, parts = MODES[mode]
        begin = time.monotonic()
        seen: set[str] = set()
        skipped = False
        folder = Path(await asyncio.to_thread(tempfile.mkdtemp, prefix="piscu-digi-"))
        try:
            path = folder / "slot.wav"
            await asyncio.to_thread(_write, path, sound)
            step = (HIGH - LOW) / parts
            jobs = []
            for n in range(parts):
                low = round(LOW + n * step) - (OVERLAP if n else 0)
                high = round(LOW + (n + 1) * step) + (OVERLAP if n < parts - 1 else 0)
                jobs.append(self._part(mode, start, seen, folder / str(n), [*options, "-L", str(low), "-H", str(high)], path))
            # Done before the next slot is full, or it is given up.
            async with asyncio.timeout(slot - 1):
                await asyncio.gather(*jobs)
        except TimeoutError:
            skipped = True
            log.warning("%s: decoding takes too long, stopped", mode)
        except OSError as exc:
            log.error("%s: cannot decode: %s", mode, exc)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        self._tell({"type": "slot", "at": start, "found": len(seen), "skipped": skipped,
                    "took": round(time.monotonic() - begin, 1)})  # fmt: skip

    def command(self, options: list[str], folder: Path, path: Path) -> list[str]:
        # The service runs at nice -10; this ends up at 19, the lowest.
        return ["nice", "-n", "29", str(self.jt9), *options, "-a", str(folder), "-t", str(folder), str(path)]

    async def _part(self, mode: str, start: float, seen: set[str], folder: Path, options: list[str], path: Path) -> None:
        folder.mkdir()
        libs = ":".join(str(p) for p in self._folder.glob("usr/lib/*-linux-gnu*"))
        env = {**os.environ, "LC_ALL": "C", "OMP_NUM_THREADS": "1", "LD_LIBRARY_PATH": libs}
        try:
            proc = await asyncio.create_subprocess_exec(
                *self.command(options, folder, path), cwd=folder, env=env,
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )  # fmt: skip
        except OSError as exc:
            log.error("%s: cannot start jt9: %s", mode, exc)
            return
        try:
            assert proc.stdout is not None
            async for line in proc.stdout:
                found = parse_line(line.decode(errors="replace"))
                if found is None or found["text"] in seen:  # twice: where two parts overlap
                    continue
                seen.add(found["text"])
                message = {"type": "message", "at": start, "mode": mode, **found}
                self.messages.append(message)
                self._tell(message)
            if code := await proc.wait():
                log.error("%s: jt9 failed (exit %s)", mode, code)
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()


def _write(path: Path, sound: array) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(sound.tobytes())
