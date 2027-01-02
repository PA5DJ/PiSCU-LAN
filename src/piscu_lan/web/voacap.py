"""VOACAP on the Pi: the chance to be heard, all over the world.

The sums are done by ``piscu-voacap`` (``native/piscu-voacap.c``), programs of their own that only get the processor when nothing else wants
it. Here is what goes in, in which order, and what is kept: first a coarse map, then a fine one. One map at a time; each page asks again
and again until its map is whole, and a page that wants another map, or stops asking, does not want the one before any more.

VOACAP predicts a month, not today: no internet, no measurements.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import sys
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger(__name__)

PROGRAM = Path(sys.prefix) / "bin" / "piscu-voacap"
COARSE, FINE, LESS_FINE = 10, 2, 5  # degrees
#: A fine map that would take longer than this (s), going by the coarse one, is made less fine.
LONGEST = 45
#: A page that has not asked for this long (s) is gone.
GONE = 8
KEPT = 60
#: One process for each, and the other half of the cores stays free.
WORKERS = max(1, min(4, (os.cpu_count() or 1) // 2))

ANTENNAS = ("dipole", "beam", "vertical", "skyloop", "loop", "magnetic")
#: Dielectric constant and conductivity (S/m).
GROUNDS = {"average": (13, 0.005), "good": (20, 0.03), "poor": (5, 0.001), "sea": (81, 5)}
#: Man-made noise at 3 MHz, dB below 1 W in 1 Hz.
NOISES = {"city": 140, "residential": 145, "countryside": 150, "remote": 164}
#: The limits and, when it is left out, the value of what a question has in numbers.
NUMBERS = {
    "lat": (-90, 90, None),
    "lon": (-180, 180, None),
    "mhz": (2, 30, None),
    "snr": (-30, 100, None),  # needed, dB in 1 Hz
    "power": (0.1, 10000, 100),
    "cable": (0, 30, 0),  # dB lost on the way to the antenna
    "height": (1, 200, 10),  # m above the ground
    "toward": (0, 360, 0),
    "gain": (0, 25, 5),  # of a beam, dB over a dipole
    "back": (0, 40, 20),  # front to back, dB
    "loss": (0, 30, 3),  # of a magnetic loop, dB
}

#: The smoothed sunspot number for each month from June 2026, as NOAA predicts it (predicted-solar-cycle.json of the Space Weather
#: Prediction Center, read on 29 December 2026).
SUNSPOTS = (
    84.5, 82, 80, 80.7, 80.4, 80.6, 80.9,
    81.4, 81.8, 81.6, 80.7, 79.1, 76.8, 74.2, 71.3, 68.4, 65.6, 62.9, 60.3,
    57.8, 55.3, 53.1, 50.8, 48.6, 46.4, 44.3, 42.3, 40.2, 38.4, 36.5, 34.7,
    32.9, 31.2, 29.7, 28.1, 26.6, 25.2, 23.8, 22.5, 21.2, 20, 18.8, 17.7,
    16.6, 15.6, 14.7, 13.8, 12.9, 12.1, 11.3, 10.6, 9.9, 9.2, 8.6, 8,
)  # fmt: skip


class VoacapError(Exception):
    """A question that cannot be answered, in words for the page."""


def sunspots(at: datetime) -> float:
    """Outside the list: the first or the last one of it."""
    return SUNSPOTS[max(0, min((at.year - 2026) * 12 + at.month - 6, len(SUNSPOTS) - 1))]


def arguments(question: dict, now: datetime) -> tuple[str, ...]:
    """A question of a page as the program takes it; also what tells two questions apart. Raises VoacapError."""
    q = {}
    for name, (low, high, usual) in NUMBERS.items():
        value = question.get(name, usual)
        if isinstance(value, bool) or not isinstance(value, int | float) or not low <= value <= high:
            raise VoacapError(f"{name}: give a number from {low} to {high}")
        q[name] = round(float(value), 3)
    for name, known, usual in (("antenna", ANTENNAS, "dipole"), ("ground", GROUNDS, "average"), ("noise", NOISES, "residential")):
        if not isinstance(question.get(name, usual), str) or question.get(name, usual) not in known:
            raise VoacapError(f"{name}: one of {', '.join(known)}")
    month, hour = question.get("month", now.month), question.get("hour", now.hour)
    if type(month) is not int or not 1 <= month <= 12 or type(hour) is not int or not 0 <= hour <= 23:
        raise VoacapError("give a month from 1 to 12 and an hour from 0 to 23")
    if not isinstance(question.get("long", False), bool):
        raise VoacapError("long is true or false")
    dielectric, conductivity = GROUNDS[question.get("ground", "average")]
    at = now.replace(year=now.year + (month < now.month - 6) - (month > now.month + 6), month=month, day=1)
    power = q.pop("power") * 10 ** (-q.pop("cable") / 10)
    q["toward"] %= 360
    q |= {"power": max(round(power, 3), 0.001), "month": month, "hour": hour, "ssn": sunspots(at), "long": int(question.get("long", False))}
    q |= {"antenna": question.get("antenna", "dipole"), "noise": NOISES[question.get("noise", "residential")]}
    q |= {"dielectric": dielectric, "conductivity": conductivity}
    return tuple(f"{name}={value}" for name, value in q.items())


#: The bands that an antenna can be for; the page has a frequency for each.
BANDS = ("80m", "60m", "40m", "30m", "20m", "17m", "15m", "12m", "10m")
ANTENNAS_MAX = 20
#: What an antenna has in numbers, of NUMBERS, and the value for a new one.
ANTENNA = {"power": 100, "cable": 1, "height": 10, "toward": 0, "gain": 5, "back": 20, "loss": 3}
WIDTH = 60  # of its beam, in degrees: only for the drawing, VOACAP does not ask for it


def checked_antennas(value: object) -> tuple[dict, ...]:
    """The antennas of a station, as a page or a file has them. Raises VoacapError."""
    if not isinstance(value, list | tuple) or len(value) > ANTENNAS_MAX:
        raise VoacapError(f"there can be {ANTENNAS_MAX} antennas")
    out: list[dict] = []
    for one in value:
        name = one.get("name") if isinstance(one, dict) else None
        if not isinstance(name, str) or not 0 < len(name := name.strip()) <= 30:
            raise VoacapError("give the antenna a name of at most 30 letters")
        if any(name.lower() == other["name"].lower() for other in out):
            raise VoacapError(f"there is an antenna {name} already")
        for what, known in (("antenna", ANTENNAS), ("ground", GROUNDS), ("noise", NOISES)):
            if not isinstance(one.get(what), str) or one[what] not in known:
                raise VoacapError(f"{name}: choose the {'kind of antenna' if what == 'antenna' else what} from the list")
        numbers = {}
        for what, usual in ANTENNA.items():
            (low, high, _), number = NUMBERS[what], one.get(what, usual)
            if isinstance(number, bool) or not isinstance(number, int | float) or not low <= number <= high:
                raise VoacapError(f"{name}: {what} is a number from {low} to {high}")
            numbers[what] = number
        width = one.get("width", WIDTH)
        if isinstance(width, bool) or not isinstance(width, int | float) or not 1 <= width <= 360:
            raise VoacapError(f"{name}: the beamwidth is a number from 1 to 360")
        bands, turns = one.get("bands"), one.get("turns")
        if not isinstance(bands, list | tuple) or not bands or any(b not in BANDS for b in bands):
            raise VoacapError(f"{name}: tick the bands that it is for")
        if not isinstance(turns, bool):
            raise VoacapError(f"{name}: say whether it is on the rotator")
        out.append({"name": name, "antenna": one["antenna"], "ground": one["ground"], "noise": one["noise"], **numbers, "width": width,
                    "bands": [b for b in BANDS if b in bands], "turns": turns})  # fmt: skip
    return tuple(out)


@dataclass(slots=True)
class Map:
    step: int = 0  # degrees, 0 = nothing yet
    at: bytes = b""  # row by row from 90 S, each from 180 W; 0 to 255
    whole: bool = False  # no finer one will come
    problem: str = ""
    part: float = 0  # how far it is, 0 to 1
    pages: dict[str, float] = field(default_factory=dict)  # who wants it: when it last asked


class Voacap:
    def __init__(self, program: Path = PROGRAM, data: Path | None = None, workers: int = WORKERS) -> None:
        self._program, self._data, self._workers = program, data or program.with_suffix(".bin"), workers
        self._maps: OrderedDict[tuple[str, ...], Map] = OrderedDict()
        self._task: asyncio.Task | None = None
        self._fine = FINE

    @property
    def there(self) -> bool:
        return self._program.exists() and self._data.exists()

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    def ask(self, page: str, question: dict, have: object = None, now: datetime | None = None) -> dict:
        """What there is now of the map, which is made from here on. ``page``: a name that each page makes up for itself. ``have``: the
        step of the map it has already, which is not sent again."""
        if not self.there:
            raise VoacapError("VOACAP is not on this Pi: update PiSCU-LAN")
        key = arguments(question, now or datetime.now(UTC))
        for other, m in self._maps.items():
            if other != key:
                m.pages.pop(page, None)
        m = self._maps.setdefault(key, Map())
        if m.problem:  # said once; the next question tries again
            del self._maps[key]
            raise VoacapError(m.problem)
        m.pages[page] = time.monotonic()
        self._maps.move_to_end(key)
        while len(self._maps) > KEPT:
            self._maps.popitem(last=False)
        if not m.whole and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._work())
        answer = {"step": m.step, "whole": m.whole, "part": round(m.part, 2)}
        if m.step and m.step != have:
            answer["map"] = base64.b64encode(m.at).decode()
        return answer

    def _wanted(self, m: Map) -> bool:
        return any(time.monotonic() - at < GONE for at in m.pages.values())

    async def _work(self) -> None:
        """The maps that are asked for, one at a time, until there are no more."""
        while True:
            waiting = [(key, m) for key, m in self._maps.items() if not m.whole and not m.problem and self._wanted(m)]
            if not waiting:
                return
            # The coarse ones first: every page has something to look at.
            key, m = min(waiting, key=lambda one: one[1].step != 0)
            began = time.monotonic()
            try:
                if not m.step:
                    done = await self._make(key, m, COARSE)
                    if done:
                        m.at, m.step = done, COARSE
                        took = time.monotonic() - began
                        m.part = 0
                        self._fine = FINE if took * (COARSE / FINE) ** 2 <= LONGEST else LESS_FINE
                else:
                    done = await self._make(key, m, self._fine)
                    if done:
                        m.at, m.step, m.whole, m.part = done, self._fine, True, 1
                        log.debug("VOACAP: a map of %d degrees in %.1f s", m.step, time.monotonic() - began)
            except (OSError, VoacapError) as exc:
                log.warning("VOACAP: %s", exc)
                m.problem = str(exc)

    async def _make(self, key: tuple[str, ...], m: Map, step: int) -> bytes | None:
        """A whole map; None when nobody wants it any more."""
        rows, size = 180 // step + 1, 360 // step
        found: dict[int, bytes] = {}
        m.part = 0
        processes = []

        async def read(process: asyncio.subprocess.Process) -> None:
            while True:
                try:
                    record = await process.stdout.readexactly(1 + size)
                except asyncio.IncompleteReadError:
                    return
                found[record[0]] = record[1:]
                m.part = len(found) / rows

        async def watch() -> None:
            while self._wanted(m):
                await asyncio.sleep(0.1)

        try:
            for part in range(self._workers):
                processes.append(await asyncio.create_subprocess_exec(
                    str(self._program), str(self._data), *key, f"step={step}", f"part={part}", f"parts={self._workers}",
                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE))  # fmt: skip
            reading = asyncio.gather(*map(read, processes))
            watching = asyncio.create_task(watch())
            try:
                await asyncio.wait([reading, watching], return_when=asyncio.FIRST_COMPLETED)
                if not reading.done():
                    return None
                await reading
            finally:
                reading.cancel()
                watching.cancel()
                await asyncio.gather(reading, watching, return_exceptions=True)
            if len(found) != rows:
                said = [(await p.stderr.read()).decode(errors="replace").strip() for p in processes]
                raise VoacapError("the prediction stopped halfway" + "".join(f": {text}" for text in said if text)[:200])
            return b"".join(found[row] for row in range(rows))
        finally:
            for process in processes:
                if process.returncode is None:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                await process.wait()
