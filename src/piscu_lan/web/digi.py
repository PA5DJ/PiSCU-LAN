"""FT8 and FT4 (a trial): the Pi decodes the radio's sound itself, with WSJT-X's jt9, and makes QSOs.

No sound leaves the Pi for this: the browser gets the decoded messages. Recording goes in slots of 15 s
(FT8) or 7.5 s (FT4) on the Pi's own clock. Each slot goes to jt9 twice, as WSJT-X does too: early and fast,
so that most messages are there before the next slot begins and the operator can answer, and once more for
the weak ones. jt9 runs as programs of its own at the lowest priority, so the radio link and the scope go
first. FT8 is split over three processor cores, each with a part of the band.

Only for a Pi 4 or later: measured there with busy FT8 recordings, the first round takes up to 2 s (ready at
13.7 s) and finds over 80 %, the second takes 6 to 9 s. FT4 takes 1 to 2 s a round.

Sending: the operator picks a station or calls CQ and enables transmitting; the messages then follow each
other as in WSJT-X (digi_qso.py) and digi_tx.py sends them. It stops when the page that enabled it is gone
(DRIVER_GONE), after the runaway timeout without anything new, and with everything that stops the panel's PTT.
"""

from __future__ import annotations

import asyncio
import json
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
from collections.abc import Awaitable, Callable
from operator import mul
from pathlib import Path

from .. import clock, detect
from ..server.udp import ScuLanServer
from . import digi_kinds, digi_qso, digi_tx, dxcc, logbook, pskreporter
from .audio import AudioHub, Refused
from .waterfall import Waterfall

log = logging.getLogger(__name__)

#: Where the installer unpacks jt9 and the libraries it needs.
FOLDER = Path("/opt/piscu-lan/ft8")
RATE = 12000  # what jt9 takes
CHUNK = 0.01  # s of sound per call from the server
#: The band that is searched (Hz), and how far the parts overlap: a signal is 50 (FT8) or 83 Hz (FT4) wide.
LOW, HIGH, OVERLAP = 200, 3000, 50
#: Slot (s), the rounds (after how many seconds of sound, jt9's options), parts of the band.
MODES = {
    "FT8": (15.0, ((11.8, ("-8", "-d", "1")), (13.5, ("-8", "-d", "2"))), 3),
    "FT4": (7.5, ((5.4, ("-5", "-d", "3")), (6.1, ("-5", "-d", "3"))), 1),
}
#: Messages kept for a page that opens later.
KEEP = 300
#: Without sound for this long (s) the page is told.
SILENCE = 2.0
#: Where a transmission may be (Hz): the signal goes up to 83 Hz higher.
TX_LOW, TX_HIGH = 200, 2900
#: In our own slot it still starts by itself when no more than this much of the message is lost (s). When the operator
#: enables it in the middle of the slot it starts at once, unless only the last second is left.
LATE = {"FT8": 4.0, "FT4": 1.5}
#: Until this long after the start of the slot another message replaces the one on the air (s): measured with
#: jt9, it still reads the new one at -14 dB after 6 s in FT8, at -11 dB after 2.5 s in FT4. Later an answer that
#: was decoded waits for our next slot. What the operator chooses goes out at once all the same, and then once more
#: in our next slot, as too little of it was sent.
CHANGE = {"FT8": 5.5, "FT4": 2.2}
#: Transmitting ends when the page that enabled it does not answer for this long (s).
DRIVER_GONE = 5.0
#: The runaway timeout: transmitting ends after this long without a step in the QSO or something the operator does
#: (minutes, lowest and highest). It cannot be switched off.
RUNAWAY = 1, 30
#: The longest tune (s).
TUNE_TIME = 15.0
#: The radio modes this sends in: DATA-U and USB (MD codes).
RADIO_MODES = ("C", "2")
#: From the PTT to the sound (ms): what the way of the sound takes anyway, and all there is before the message begins.
TX_DELAY = 200, 500
#: The level of the TX audio, in dB under the highest: the ALC of a radio begins somewhere low down, and there a
#: percentage has steps of 2 dB.
TX_DB = -50.0, 0.0
#: What is kept over a restart, with its first value.
KEPT = {"rx_hz": 1500, "tx_hz": 1500, "first": True, "hold": False, "tx_db": -12.0, "call_first": True, "auto_log": False,
        "psk": False, "colours": [], "tx_delay": 200, "qrz": False, "runaway": 3}  # fmt: skip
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
    found = {"snr": int(match[1]), "dt": float(match[2]), "hz": int(match[3]), "text": " ".join(text.split())}
    return found | ({"unsure": True} if re.search(r"\s\?(\s+a\d+)?$", match[4]) else {})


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
        self.slot, rounds, _ = MODES[mode]
        self.lengths = [round(length * RATE) for length, _ in rounds]
        self._round = 0
        self._number: int | None = None
        self._sound: array | None = None
        self._convert = To12k()

    def feed(self, samples: array, now: float) -> tuple[float, int, array] | None:
        """``now`` is when these samples were complete. Returns (start of the slot, number of the round, sound)
        when there is enough for a round."""
        converted = self._convert(samples)
        begin = now - len(samples) / 16000
        number = int(begin // self.slot)
        into = begin - number * self.slot
        if number != self._number:
            self._number, self._round = number, 0
            self._sound = array("h") if into < 0.5 else None
        if self._sound is None:
            return None
        behind = round(into * RATE) - len(self._sound)
        if behind > RATE // 10:  # sound got lost: silence keeps the rest in its place
            self._sound.extend(array("h", bytes(2 * behind)))
        self._sound.extend(converted)
        ready = sum(len(self._sound) >= length for length in self.lengths)
        if ready <= self._round:
            return None
        self._round = ready
        sound = self._sound[: self.lengths[ready - 1]]
        if ready == len(self.lengths):
            self._sound = None
        return number * self.slot, ready - 1, sound

    def drop(self) -> None:
        """Leave the slot of now out: we are sending in it."""
        self._sound = None


class Page:
    """One open browser page."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[dict | bytes] = asyncio.Queue()
        self.waterfall = False
        self.alive = 0.0  # when it last answered (monotonic)


class Digi:
    def __init__(
        self, server: Callable[[], ScuLanServer | None], folder: Path = FOLDER, model: Callable[[], str] | None = None,
        hub: AudioHub | None = None, rig: Callable[[], dict] | None = None, log_: logbook.Logbook | None = None,
        kept: Path | None = None, look_up: Callable[[str], dict] | None = None,
    ) -> None:  # fmt: skip
        """``rig`` gives {"hz": the dial, "mode": its MD code, "why": "" or why the web may not key it now};
        ``kept`` is the file for the settings; ``look_up`` gives what QRZ.com knows of a callsign."""
        self._look_up = look_up
        self.on = True  # switched on by the operator, see web/features.py
        self._server = server
        self._hub, self._rig, self._log, self._file = hub, rig or (lambda: {"hz": 0, "mode": "", "why": ""}), log_, kept
        self._tx = digi_tx.Transmitter(hub) if hub is not None else None
        self.qso = digi_qso.Qso()
        self.kept = dict(KEPT) | self._read_kept()
        self.waterfall = Waterfall(self._tell_row)
        self._countries: dxcc.Countries | None = None  # read when decoding starts
        self._worked: digi_kinds.Worked | None = None  # what is in the logbook, for the colours
        self._worked_version = -1
        self.psk = pskreporter.Reporter()
        self._dial, self._moved = 0, 0.0  # the radio's frequency, and when it last changed
        self._grids: dict[str, str] = {}  # what stations said about their locator
        self.enabled = False  # transmitting in our slots
        self._keeping: asyncio.TimerHandle | None = None
        self.sending = ""  # the message on the air now
        self.tuning = False
        self.why = ""  # why transmitting stopped by itself
        self.pending: dict | None = None  # a finished QSO that waits for the operator to log it
        self.driver: Page | None = None  # the page that enabled transmitting
        self._news = 0.0  # for the runaway timeout (monotonic)
        self._chosen = False  # the operator chose another message or station while this one is on the air
        self._pressed = -1  # the number of the slot in which the operator enabled it
        self._last_sent = -1  # the number of the slot we last sent in
        self._sender: asyncio.Task | None = None
        self._folder = folder
        self._model = model or (lambda: detect.pi_model())
        self.mode = ""  # "FT8", "FT4" or "" when it does not run
        self.messages: deque[dict] = deque(maxlen=KEEP)
        self.pages: set[Page] = set()
        self._recorder: Recorder | None = None
        self._attached: ScuLanServer | None = None
        self._heard = 0.0
        self._running: asyncio.Task | None = None
        self._leaving: asyncio.Task | None = None  # stopping, because another client connected
        self._decoding: asyncio.Task | None = None
        self._rounds: asyncio.Queue[tuple[int, array]] | None = None  # of the slot that is decoded now
        self._slot = 0.0  # its start
        self._work: Path | None = None  # jt9 keeps its preparations here, which saves up to 2 s a round

    @property
    def offered(self) -> bool:
        return self.on and self.supported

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
        if not self.on:
            return "FT8 / FT4 is switched off under Configuration, Plugins."
        return "" if self.jt9.exists() else "The decoder is not installed: run the installer again."

    def state(self) -> dict:
        """What the page shows besides the messages."""
        return {
            "type": "state",
            "mode": self.mode,
            "problem": self.problem(),
            "clock": clock.is_set(),
            "sound": time.monotonic() - self._heard < SILENCE,
            **self.kept,
            "colours": digi_kinds.colours(self.kept["colours"]),
            "psk_state": self.psk.state(),
            "station": self._station(),
            "enabled": self.enabled,
            "sending": self.sending,
            "tuning": self.tuning,
            "why": self.why,
            "pending": self.pending,
            "messages": self.qso.messages(),
            "own": sorted(self.qso.own),
            "step": self.qso.step,
            "waiting": self.qso.waiting,
            "cq": self.qso.cq,
            "free": self.qso.free,
            "dx": self.qso.dx,
            "dx_grid": self.qso.dx_grid,
            "sent": self.qso.sent,
            "received": self.qso.received,
        }

    def _station(self) -> dict | None:
        """The station of the logbook in use: who we are on the air."""
        book = self._log.current if self._log is not None else None
        me, grid = (book["station"], book["locator"]) if book else ("", "")
        if (me, grid) != (self.qso.me, self.qso.grid):
            self.qso.me, self.qso.grid = me, grid
            self.qso.standard(*range(1, 7))
        return {"call": me, "locator": grid, "logbook": book["name"]} if book else None

    def _read_kept(self) -> dict:
        try:
            data = json.loads(self._file.read_text())
            if "tx_db" not in data and (level := data.get("level")):  # older versions had a percentage
                data["tx_db"] = self._tx_db(20 * math.log10(level / 100))
            return {k: data[k] for k, v in KEPT.items() if type(data.get(k)) is type(v)}
        except (AttributeError, OSError, TypeError, ValueError):
            return {}

    @staticmethod
    def _tx_db(value: float) -> float:
        """In range, and in steps of half a dB."""
        return max(TX_DB[0], min(TX_DB[1], round(value * 2) / 2))

    def _keep(self) -> None:
        """Puts the settings in their file, once they are left alone: a marker that is dragged changes all the time."""
        if self._keeping is not None:
            self._keeping.cancel()
        self._keeping = asyncio.get_running_loop().call_later(1.0, self._write)

    def _write(self) -> None:
        self._keeping = None
        if self._file is not None:
            try:
                self._file.write_text(json.dumps(self.kept))
            except OSError as exc:
                log.warning("cannot keep the FT8 settings: %s", exc)

    def join(self) -> Page:
        page = Page()
        self.pages.add(page)
        return page

    def leave(self, page: Page) -> None:
        self.pages.discard(page)
        self._watch()
        if page is self.driver:
            self.driver = None
            self.halt("the page that was transmitting closed")

    def _watch(self) -> None:
        """The waterfall runs while a page shows it."""
        on = any(p.waterfall for p in self.pages)
        self.waterfall.watch(on)
        if on:
            self._attach(self._server())
        elif not self.mode:
            self._attach(None)

    def _tell(self, message: dict) -> None:
        for page in self.pages:
            if page.queue.qsize() < KEEP:  # a page that does not read misses some
                page.queue.put_nowait(message)

    def _tell_row(self, row: bytes) -> None:
        for page in self.pages:
            if page.waterfall and page.queue.qsize() < 20:
                page.queue.put_nowait((b"\1" if self.sending or self.tuning else b"\0") + row)

    # ------------------------------------------------------------- the operator

    async def command(self, page: Page, data: dict) -> None:
        """One request of a page; raises ValueError or audio.Refused with the reason."""
        page.alive = time.monotonic()
        if "mode" in data:
            if not isinstance(data["mode"], str):
                raise ValueError("no such mode")
            await self.set_mode(data["mode"])
        if "waterfall" in data:
            page.waterfall = bool(data["waterfall"]) and self.supported
            self._watch()
        if isinstance(data.get("set"), dict):
            self._set(data["set"])
            self._chosen = self._chosen or bool({"step", "dx"} & data["set"].keys())
        if isinstance(data.get("message"), dict):
            m = data["message"]
            await self._write_message(m.get("step"), m.get("text"), m.get("take"))
            self._chosen = True
        if isinstance(data.get("call"), dict):
            self._pick(page, data["call"])
            self._chosen = True
        if data.get("awake"):  # the operator is there: the runaway timeout starts again
            self._news = time.monotonic()
        if "tx" in data:
            self._enable(page) if data["tx"] else self._disable()
        if "tune" in data:
            await self._tune(page, bool(data["tune"]))
        if data.get("halt"):
            await self.halt_now()
        if "log" in data:
            if isinstance(data["log"], dict):
                await self._to_log(data["log"])  # when that fails the question stays
            self.pending = None

    async def _write_message(self, step: object, text: object, take: object) -> None:
        """The operator's own text for one of the six messages ("" = the standard one); ``take``: send that one next.
        What is on the air now changes along, as with another message (_send_message)."""
        self._station()
        q = self.qso
        if step not in range(1, 7) or not isinstance(text, str) or len(text) > 40:
            raise ValueError("no such message")
        text, dx = " ".join(text.upper().split()), q.dx
        if text:
            await self._encode(self.mode or "FT8", text)  # raises when it cannot be sent like this
        if q.dx != dx and step != digi_qso.CQ:
            raise ValueError("meanwhile the QSO is with another station")
        q.write(step, text)
        if take:
            self._set({"step": step})
        self._news = time.monotonic()

    def _set(self, wanted: dict) -> None:
        self._station()
        q, kept = self.qso, dict(self.kept)
        for key, value in wanted.items():
            if key in ("rx_hz", "tx_hz") and isinstance(value, (int, float)):
                self.kept[key] = max(TX_LOW, min(TX_HIGH, round(value)))
            elif key == "tx_db" and isinstance(value, (int, float)):
                self.kept[key] = self._tx_db(value)
            elif key == "tx_delay" and isinstance(value, (int, float)):
                self.kept[key] = max(TX_DELAY[0], min(TX_DELAY[1], round(value)))
            elif key == "runaway" and isinstance(value, (int, float)):
                self.kept[key] = max(RUNAWAY[0], min(RUNAWAY[1], round(value)))
            elif key in ("first", "hold", "call_first", "auto_log", "psk", "qrz"):
                self.kept[key] = bool(value)
                if key == "psk" and not value:
                    self.psk.forget()
            elif key == "colours":
                self.kept[key] = digi_kinds.colours(value) if value else []
            elif key == "step" and value in range(1, 7):
                if not q.messages()[value]:
                    raise ValueError("fill in the DX call first")
                if value == digi_qso.GRID_ and q.logged:  # once more with the same station
                    q.received, q.started, q.logged = "", 0.0, False
                q.step, q.waiting = value, False
            elif key == "cq":
                text = str(value).strip().upper()
                if text and not digi_qso.CQ_WHO.fullmatch(text):
                    raise ValueError("after CQ: up to 4 letters, or 3 digits")
                q.cq = text
                q.standard(digi_qso.CQ)
            elif key == "free":
                text = str(value).strip().upper()
                if text and not digi_qso.FREE.fullmatch(text):
                    raise ValueError("a free text has at most 13 characters: A-Z 0-9 + - . / ?")
                q.free = text
                q.standard(digi_qso.BYE)
            elif key == "dx":
                call = str(value).strip().upper()
                if call and not digi_qso.CALL.fullmatch(call):
                    raise ValueError(f"{call} is not a callsign")
                if call != q.dx:
                    q.clear()
                    q.dx, q.dx_grid = call, self._grids.get(call, "")
                    q.step = 1 if call else 6
            elif key == "dx_grid":
                q.dx_grid = str(value).strip().upper()[:6]
            elif key == "sent" and re.fullmatch(r"[+-]?\d{1,2}", str(value).strip()):
                q.sent = digi_qso.report_of(int(value))
                q.standard(digi_qso.REPORT, digi_qso.ROGER)
            else:
                raise ValueError(f"unknown setting {key!r}")
        self._news = time.monotonic()
        if kept != self.kept:
            self._keep()

    def _pick(self, page: Page, message: dict) -> None:
        """A message that was double-clicked: answer the station that sent it."""
        text, at, hz, snr = (message.get(k) for k in ("text", "at", "hz", "snr"))
        if not (isinstance(text, str) and all(isinstance(v, (int, float)) for v in (at, hz, snr)) and self.mode):
            raise ValueError("choose FT8 or FT4 first")
        heard = digi_qso.take_apart(text)
        if heard is None or heard.de == self.qso.me:
            raise ValueError("no station to answer in this message")
        self._answer(heard, int(snr), at, int(hz))
        self._enable(page)

    def _answer(self, heard: digi_qso.Heard, snr: int, at: float, hz: int) -> None:
        self._station()
        self.qso.answer(heard, snr, time.time())
        self.qso.dx_grid = self.qso.dx_grid or self._grids.get(heard.de, "")
        self.kept["first"] = int(at // MODES[self.mode][0]) % 2 == 1  # they were in the other one
        self.kept["rx_hz"] = max(TX_LOW, min(TX_HIGH, hz))
        if not self.kept["hold"]:
            self.kept["tx_hz"] = self.kept["rx_hz"]
        self._keep()

    def _check_tx(self) -> None:
        """Raises when we may not transmit now."""
        if self._tx is None or not self.mode:
            raise ValueError("choose FT8 or FT4 first")
        if self._station() is None:
            raise ValueError("make a logbook first: your callsign and locator come from it")
        if not clock.is_set():
            raise ValueError("the Pi's clock has not been set: no transmitting")
        rig = self._rig()
        if rig["why"]:
            raise Refused(rig["why"])
        if rig["mode"] not in RADIO_MODES:
            raise ValueError("set the radio to DATA-U first")

    def _enable(self, page: Page) -> None:
        self._check_tx()
        if not self.qso.next():
            if not self.qso.waiting:
                raise ValueError("there is no message to send")
            self.qso.waiting = False
        page.alive = self._news = time.monotonic()
        self.driver, self.why, self.enabled = page, "", True
        self._pressed = int(time.time() // MODES[self.mode][0])
        if not self.sending:  # halted in this slot: once more
            self._last_sent = -1
        if self._sender is None or self._sender.done() or self._sender.cancelling():
            self._sender = asyncio.create_task(self._send(), name="digi-send")

    @property
    def left(self) -> int:
        """Seconds until the runaway timeout ends transmitting."""
        return max(0, math.ceil(self.kept["runaway"] * 60 - (time.monotonic() - self._news)))

    def _disable(self) -> None:
        """No more transmissions; the one on the air is finished."""
        self.enabled = False

    def halt(self, why: str = "") -> None:
        """Off the air at once."""
        if self.enabled or self.sending or self.tuning:
            self.why = why
            log.info("transmitting stopped: %s", why or "by the operator")
        self.enabled = False
        if self._sender is not None:
            self._sender.cancel()

    async def halt_now(self, why: str = "") -> None:
        self.halt(why)
        if self._sender is not None:
            await asyncio.gather(self._sender, return_exceptions=True)
            self._sender = None

    def _amplitude(self) -> float:
        return digi_tx.TOP * 10 ** (self.kept["tx_db"] / 20)

    async def _tune(self, page: Page, on: bool) -> None:
        if not on:
            if self.tuning:
                await self.halt_now()
            return
        self._check_tx()
        await self.halt_now()
        page.alive = time.monotonic()
        self.driver, self.why = page, ""
        self._sender = asyncio.create_task(self._send_tone(), name="digi-tune")

    async def _send_tone(self) -> None:
        self.tuning = True
        try:
            await self._guarded(digi_tx.Tone(lambda: self.kept["tx_hz"], self._amplitude, TUNE_TIME), time.time(), wait=self._wait())
        except Refused as exc:
            self.why = str(exc)
        finally:
            self.tuning = False

    async def _guarded(
        self, sound: digi_tx.Wave | digi_tx.Tone, begin: float, meanwhile: Callable[[], Awaitable[bool]] | None = None, wait: float = 0.0
    ) -> None:
        """Sends, and stops as soon as the page that asked for it does not answer. ``meanwhile`` is called
        all the time; when it returns True this one ends at once."""
        sending = asyncio.create_task(self._tx.send(sound, begin, wait), name="digi-tx")
        try:
            while not sending.done():
                await asyncio.wait([sending], timeout=0.1)
                if meanwhile is not None and not sending.done() and await meanwhile():
                    return
                if self._gone():
                    raise Refused("the page that was transmitting does not answer")
            sending.result()
        finally:
            sending.cancel()
            await asyncio.gather(sending, return_exceptions=True)

    def _wait(self) -> float:
        """Silence between the PTT and the sound, besides the time that the sound takes to get to the radio (s)."""
        return (self.kept["tx_delay"] - TX_DELAY[0]) / 1000

    def _gone(self) -> bool:
        return self.driver is None or time.monotonic() - self.driver.alive > DRIVER_GONE

    async def _send(self) -> None:
        """While enabled: sends the message that is due in each of our slots."""
        try:
            while self.enabled:
                slot, late = MODES[self.mode][0], LATE[self.mode]
                now = time.time()
                number, into = int(now // slot), now % slot
                ours = number % 2 == (0 if self.kept["first"] else 1)
                if number == self._pressed:
                    n, _, count, _ = digi_tx.WAVE[self.mode]
                    late = max(late, digi_tx.START + count * n / digi_tx.RATE - 1.0)
                if self.qso.waiting and number - self._last_sent > 3:  # RR73 sent and nothing came: done
                    self.enabled = self.qso.waiting = False
                    return
                if self._gone():
                    raise Refused("the page that was transmitting does not answer")
                if not self.left:
                    raise Refused(f"the runaway timeout: nothing new for {self.kept['runaway']} min")
                # Late enough for the last messages of the slot before.
                if not ours or number == self._last_sent or not max(0.0, 0.18 - self._wait()) <= into < late or not self.qso.next():
                    await asyncio.sleep(min(0.1, max(0.02, slot - into)))
                    continue
                self._check_tx()
                self._last_sent = number
                await self._send_message(number * slot)
        except (Refused, ValueError, OSError) as exc:
            self.why = str(exc)
            log.warning("transmitting stopped: %s", exc)
        finally:  # however it ended
            if self._sender is asyncio.current_task():
                self.enabled = False

    async def _send_message(self, start: float) -> None:
        self._chosen = False
        q, mode, step = self.qso, self.mode, self.qso.step
        text = q.next()
        tones = await self._encode(mode, text)
        wait = self._wait()
        begin = start + digi_tx.START - digi_tx.LEAD - wait
        late = max(0.0, time.time() - begin)
        sound = digi_tx.Wave(mode, tones, lambda: self.kept["tx_hz"], self._amplitude, round(late * digi_tx.RATE))
        refused = ""
        part = late > LATE[mode]  # too little of it to count as sent: the whole message goes in our next slot

        def on_air() -> None:
            q.started = q.started or start
            if q.complete and not part:
                self._finished(start)
            self.sending = text
            message = {"type": "message", "at": start, "mode": mode, "tx": True, "snr": 0, "dt": 0.0,
                       "hz": self.kept["tx_hz"], "text": text, "band": self._band()}  # fmt: skip
            self.messages.append(message)
            self._tell(message)
            log.info("%s: sent on %d Hz: %s", mode, self.kept["tx_hz"], text)

        async def follow() -> bool:
            """The operator took another message, or the last round brought an answer: it goes out now. True when it
            is for a station that sends in this slot: then this transmission ends, and theirs goes in the next one."""
            nonlocal text, step, refused, part
            wanted, chosen = q.next(), q.step
            ours = int(start // MODES[mode][0]) % 2 == (0 if self.kept["first"] else 1)
            in_time, by_operator, self._chosen = time.time() - start <= CHANGE[mode], self._chosen, False
            if wanted in ("", text, refused) or not (by_operator or ours and in_time):
                return False
            if not ours:
                part = True
                return True
            try:
                tones = await self._encode(mode, wanted)
            except ValueError:  # it stops transmitting when its turn comes, with the reason
                refused = wanted
                return False
            sound.change(tones)
            text, step, part = wanted, chosen, part or not in_time
            on_air()
            return False

        on_air()
        try:
            await self._guarded(sound, begin + late, follow, wait)
        finally:
            self.sending = ""
        if part:
            return
        if q.step == step and q.next() == text and step in (digi_qso.RRR, digi_qso.BYE):
            if step == digi_qso.BYE:
                self.enabled = False  # the QSO is done
            q.close()

    async def _encode(self, mode: str, text: str) -> list[int]:
        """The tones of a message. Raises when the other side would read something else."""
        if not re.fullmatch(r"[A-Z0-9+./?<][A-Z0-9 +\-./?<>]*", text):
            raise ValueError(f"{text} cannot be sent")
        program = self._folder / "usr/bin" / f"{mode.lower()}code"
        proc = await asyncio.create_subprocess_exec(
            *self.encoder(program, text), env=self._env(), stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)  # fmt: skip
        output, _ = await proc.communicate()
        read, tones = digi_tx.parse_code(output.decode(errors="replace"), digi_tx.WAVE[mode][2])
        if read != text:
            raise ValueError(f"{text} does not fit in a message: it would be read as {read}")
        return tones

    def encoder(self, program: Path, text: str) -> list[str]:
        return [str(program), text]

    # ------------------------------------------------------------------ logging

    def _finished(self, now: float) -> None:
        """The QSO is complete: log it, or ask the operator."""
        q = self.qso
        if q.logged:
            return
        q.logged = True
        self._news = time.monotonic()
        hz = self._rig()["hz"]
        ft4 = self.mode == "FT4"
        fields = {
            "callsign": q.dx, "locator": q.dx_grid, "sent": q.sent, "received": q.received,
            "mode": "MFSK" if ft4 else "FT8", "submode": "FT4" if ft4 else "",
            "freq": str(hz + self.kept["tx_hz"]) if hz else "", "band": logbook.band_of(hz),
            "start": time.strftime(logbook.TIME, time.gmtime(q.started)), "end": time.strftime(logbook.TIME, time.gmtime(now)),
        }  # fmt: skip
        if self.kept["auto_log"]:
            self._logging = asyncio.create_task(self._auto_log(fields), name="digi-log")
        else:
            self.pending = fields

    async def _auto_log(self, fields: dict) -> None:
        """Log without asking. The name and the rest from QRZ only when the operator chose that, as on the page."""
        if self.kept["qrz"] and self._look_up is not None:
            try:
                found = await asyncio.to_thread(self._look_up, fields["callsign"])
            except ValueError as exc:  # no login, no answer, not on QRZ: the QSO counts
                log.info("QRZ: %s", exc)
            else:
                grid = fields["locator"]
                if len(grid) == 4 and found.get("locator", "").startswith(grid):
                    grid = found["locator"]  # FT8 gives four
                fields = found | {k: v for k, v in fields.items() if v} | ({"locator": grid} if grid else {})
        try:
            await self._to_log(fields)
        except ValueError as exc:
            log.warning("cannot log the QSO with %s: %s", fields["callsign"], exc)
            self.pending = fields

    async def _to_log(self, fields: dict) -> None:
        if self._log is None:
            raise ValueError("there is no logbook")
        await asyncio.to_thread(self._log.add, fields)
        self._tell({"type": "logged", "callsign": fields["callsign"]})

    # ------------------------------------------------------------- start, stop

    async def set_mode(self, mode: str) -> None:
        if mode not in ("", *MODES):
            raise ValueError("no such mode")
        if mode and (problem := self.problem()):
            raise ValueError(problem)
        if mode and self._give_way():
            raise ValueError(f"{self._server().user} has the radio: FT8 and FT4 are off until that connection ends")
        if mode == self.mode:
            return
        await self.stop()
        if mode:
            self.mode = mode
            self._recorder = Recorder(mode)
            self._running = asyncio.create_task(self._run(), name="digi")
            log.info("%s: decoding", mode)

    async def close(self) -> None:
        """The program ends."""
        await self.stop()
        await self.waterfall.stop()
        self.psk.close()
        if self._keeping is not None:
            self._keeping.cancel()
            self._write()

    async def stop(self) -> None:
        await self.halt_now()
        if self.mode:
            log.info("%s: stopped", self.mode)
        self.mode, self._recorder = "", None
        tasks = [t for t in (self._running, self._decoding) if t is not None]
        self._running = self._decoding = None
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._watch()
        if self._work is not None:
            shutil.rmtree(self._work, ignore_errors=True)
            self._work = None

    async def _run(self) -> None:
        if self._countries is None:
            self._countries = await asyncio.to_thread(dxcc.load, self._folder / "cty.dat")
        while True:  # saving the settings makes a new server
            self._attach(self._server())
            self._give_way()  # also without sound from the radio
            hz = self._rig()["hz"]
            if hz != self._dial:
                self._dial, self._moved = hz, time.time()
            if self._log is not None and self._log.version != self._worked_version:
                await self._read_worked()
            if self.kept["psk"] and (station := self._station()):
                await self.psk.tick(station["call"], station["locator"])
            await asyncio.sleep(1)

    async def _read_worked(self) -> None:
        version = self._log.version
        try:
            self._worked = await asyncio.to_thread(lambda: digi_kinds.Worked(self._log.stations(), self._countries))
        except logbook.LogError as exc:
            log.warning("cannot tell what was worked before: %s", exc)
        self._worked_version = version

    def _report(self, mode: str, start: float, heard: digi_qso.Heard, found: dict) -> None:
        """For PSK Reporter. As in WSJT-X only who gives a locator, and only when it is sure on which frequency."""
        rig = self._rig()
        if (not self.kept["psk"] or not heard.grid or heard.de == self.qso.me or found.get("unsure") or "<" in found["text"] or not clock.is_set()
                or rig["mode"] not in RADIO_MODES or rig["hz"] != self._dial or start < self._moved):  # fmt: skip
            return
        if band := logbook.band_of(self._dial):
            self.psk.heard(heard.de, band, self._dial + found["hz"], found["snr"], mode, heard.grid, start)

    def _attach(self, server: ScuLanServer | None) -> None:
        if server is self._attached:
            return
        if self._attached is not None and self._feed in self._attached.audio_listeners:
            self._attached.audio_listeners.remove(self._feed)
        self._attached = server
        if server is not None:
            server.audio_listeners.append(self._feed)

    # --------------------------------------------------------------- decoding

    def _give_way(self) -> bool:
        """Whether another client has the radio. PiSCU-LAN is then only an SCU-LAN10: decoding and sending stop."""
        server = self._server()
        if server is None or not server.user:
            return False
        self.give_way()
        return True

    def give_way(self) -> None:
        """Another client was let in: stop."""
        if self.mode and (self._leaving is None or self._leaving.done()):
            log.info("%s: another client gets the radio", self.mode)
            self._leaving = asyncio.create_task(self.stop(), name="digi-give-way")

    def _feed(self, chunk: bytes) -> None:
        if self._give_way():
            return
        self._heard = time.monotonic()
        mono = array("h", chunk)[0::2]  # channel 0: the main receiver
        self.waterfall.feed(mono.tobytes())
        if self._recorder is None:
            return
        full = self._recorder.feed(mono, time.time())
        if self.sending:
            self._recorder.drop()
            return
        if full is None:
            return
        start, number, sound = full
        if self._rounds is not None and start == self._slot:
            self._rounds.put_nowait((number, sound))
            return
        if self._decoding is not None and not self._decoding.done():
            log.warning("%s: still decoding, a slot is skipped", self.mode)
            self._tell({"type": "slot", "at": start, "found": 0, "early": 0, "more": False, "skipped": True})
            return
        self._slot, self._rounds = start, asyncio.Queue()
        self._rounds.put_nowait((number, sound))
        self._decoding = asyncio.create_task(self._decode(self.mode, start, self._rounds), name="digi-decode")

    async def _decode(self, mode: str, start: float, queue: asyncio.Queue[tuple[int, array]]) -> None:
        """One slot: a round for each piece of sound in ``queue``, up to the last round."""
        slot, rounds, _ = MODES[mode]
        seen: dict[str, float] = {}  # message -> when it was found
        more, skipped = True, False
        try:
            # Done before the first round of the next slot, or it is given up.
            async with asyncio.timeout(slot - 0.5):
                while more:
                    number, sound = await queue.get()
                    await self._round(mode, start, seen, rounds[number][1], sound)
                    more = number < len(rounds) - 1
                    if more:
                        self._tell_slot(start, slot, seen, more=True)
        except TimeoutError:
            skipped = True
            log.warning("%s: decoding takes too long, stopped", mode)
        except OSError as exc:
            log.error("%s: cannot decode: %s", mode, exc)
        self._tell_slot(start, slot, seen, skipped=skipped)

    def _tell_slot(
        self, start: float, slot: float, seen: dict[str, float], more: bool = False, skipped: bool = False
    ) -> None:
        """``early``: how many were there before the next slot began, so in time to answer."""
        early = sum(at < start + slot for at in seen.values())
        self._tell({"type": "slot", "at": start, "found": len(seen), "early": early, "more": more, "skipped": skipped})

    async def _round(
        self, mode: str, start: float, seen: dict[str, float], options: tuple[str, ...], sound: array
    ) -> None:
        if self._work is None:
            self._work = Path(tempfile.mkdtemp(prefix="piscu-digi-"))
        path = self._work / "slot.wav"
        await asyncio.to_thread(_write, path, sound)
        parts, q = MODES[mode][2], self.qso
        if q.me:  # jt9 then finds weaker messages for us
            options = (*options, "-c", q.me, "-G", q.grid[:4] or "AA00")
        step = (HIGH - LOW) / parts
        jobs = []
        for n in range(parts):
            low = round(LOW + n * step) - (OVERLAP if n else 0)
            high = round(LOW + (n + 1) * step) + (OVERLAP if n < parts - 1 else 0)
            band = ("-L", str(low), "-H", str(high))
            jobs.append(self._part(mode, start, seen, self._work / str(n), [*options, *band], path))
        await asyncio.gather(*jobs)

    def _env(self) -> dict[str, str]:
        libs = ":".join(str(p) for p in self._folder.glob("usr/lib/*-linux-gnu*"))
        return {**os.environ, "LC_ALL": "C", "OMP_NUM_THREADS": "1", "LD_LIBRARY_PATH": libs}

    def _band(self) -> str:
        return logbook.band_of(self._rig()["hz"])

    def _heard_message(self, mode: str, start: float, found: dict) -> dict:
        """What a decoded message means for our QSO; returns what the page is told besides it."""
        heard = digi_qso.take_apart(found["text"])
        if heard is None:
            return {}
        if heard.grid:
            if len(self._grids) > 5000:
                self._grids.clear()
            self._grids[heard.de] = heard.grid
        self._station()
        self._report(mode, start, heard, found)
        if self.enabled and not found.get("unsure"):
            calling, waiting = self.qso.step == digi_qso.CQ and not self.qso.waiting, self.qso.waiting
            if self.qso.heard(heard, found["snr"], time.time(), self.kept["call_first"]):
                self._news = time.monotonic()
                if waiting and self.qso.step == digi_qso.CQ:  # their 73 after our last message
                    self.enabled = False
                if calling:  # someone answered our CQ
                    self.kept["rx_hz"] = max(TX_LOW, min(TX_HIGH, found["hz"]))
        band = self._band()
        return {"de": heard.de, "new": self._log is not None and (heard.de, band) not in self._log.worked,
                "country": self._countries.of(heard.de) if self._countries else "",
                "kinds": self._worked.new(heard.de, band, heard.grid) if self._worked else []}  # fmt: skip

    def decoder(self, options: list[str], folder: Path, path: Path) -> list[str]:
        # The service runs at nice -10; this ends up at 19, the lowest.
        return ["nice", "-n", "29", str(self.jt9), *options, "-a", str(folder), "-t", str(folder), str(path)]

    async def _part(
        self, mode: str, start: float, seen: dict[str, float], folder: Path, options: list[str], path: Path
    ) -> None:
        folder.mkdir(exist_ok=True)
        try:
            proc = await asyncio.create_subprocess_exec(
                *self.decoder(options, folder, path), cwd=folder, env=self._env(),
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )  # fmt: skip
        except OSError as exc:
            log.error("%s: cannot start jt9: %s", mode, exc)
            return
        try:
            assert proc.stdout is not None
            async for line in proc.stdout:
                found = parse_line(line.decode(errors="replace"))
                if found is None or found["text"] in seen:  # from the first round, or where two parts overlap
                    continue
                seen[found["text"]] = time.time()
                message = {"type": "message", "at": start, "mode": mode, "band": self._band(), **found, **self._heard_message(mode, start, found)}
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
