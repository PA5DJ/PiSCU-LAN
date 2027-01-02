"""The plugin for an SPE Expert amplifier: its settings, the connection, and the keys of the page.

Nothing happens by itself: it never goes to OPERATE, tunes or presses another key unless somebody does so on the page. And then:

- what the amplifier says now decides, not what the page showed: OPERATE is one key for both ways, so a page that is behind would turn it round;
- one key is sent once; when nothing changes the page says so, and it is not sent again;
- no key while something transmits, except to STANDBY;
- no key while the amplifier shows a menu: the keys mean something else there (INPUT is "factory defaults" in one of them);
- a type that is not known is only read.

The port stays open while the amplifier is off: DTR and RTS can switch these amplifiers, and Linux raises both for a moment when a port opens.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from ..web.qrz import write_private
from . import bcd, spe
from .base import Log, PluginError

log = logging.getLogger(__name__)

RETRY, RETRY_MAX = 2.0, 30.0
#: How often it is asked for its status (s), and how long an answer may take.
POLL, ANSWER = 0.25, 0.4
#: So many questions without an answer and it is not there.
MISSES = 4
#: How long a key may take to show in the status (s).
SETTLE = 1.5
BAUDS = (9600, 19200, 38400, 57600, 115200)
#: The keys of the page, with what should change because of them.
KEYS = {"power": "level", "antenna": "antenna", "input": "input", "band-": "band", "band+": "band", "tune": None}
BUSY = ("the radio is transmitting", "the radio is tuning")  # as web/rig.py says it. When it does not know, the amplifier decides


@dataclass(frozen=True, slots=True)
class Settings:
    on: bool = False
    port: str = ""  # as bcd.ports() names it
    baud: int = 115200


NAMES = [f.name for f in fields(Settings)]


def checked(form: dict) -> Settings:
    """Settings as they were typed, or read from the file."""
    if not isinstance(form["on"], bool):
        raise PluginError("say on or off")
    if not isinstance(form["port"], str) or len(form["port"]) > 200 or (form["on"] and not form["port"]):
        raise PluginError("choose the serial port of the amplifier")
    if form["baud"] not in BAUDS:
        raise PluginError("choose the speed from the list")
    return Settings(**{k: form[k] for k in NAMES})


class Amplifier:
    key = "amplifier"
    title = "Amplifier"
    about = "Meters and keys of an SPE Expert 1.3K-FA, 1.5K-FA or 2K-FA on a USB port of the Pi."

    def __init__(self, path: Path, on_air: Callable[[], Awaitable[str]], radio_port: Callable[[], str]) -> None:
        self._path, self._on_air, self._radio_port = path, on_air, radio_port
        self.settings = self._load()
        self.log = Log()
        self.status: spe.Status | None = None  # the last one, also when it is old
        self.misses = 0
        self.connected = False
        self.problem = self.note = ""
        self._port: spe.Port | None = None
        self._task: asyncio.Task | None = None
        self._changing, self._talking = asyncio.Lock(), asyncio.Lock()

    def _load(self) -> Settings:
        try:
            return checked(asdict(Settings()) | json.loads(self._path.read_text("utf-8")))
        except (OSError, PluginError, TypeError, ValueError):
            return Settings()

    # ------------------------------------------------------------- lifecycle

    def start(self) -> None:
        if self.settings.on and self._task is None:
            self.problem = self.note = ""
            self._task = asyncio.create_task(self._keep(), name="amplifier")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.log.add("info", "Disconnected")

    async def change(self, form: dict) -> None:
        """Takes new settings; what is not in ``form`` stays."""
        async with self._changing:
            new = checked(asdict(self.settings) | {k: form[k] for k in NAMES if k in form})
            if new == self.settings:
                return
            await asyncio.to_thread(write_private, self._path, asdict(new))
            await self.stop()
            self.settings, self.status = new, None
            self.start()

    async def forget(self) -> None:
        async with self._changing:
            await self.stop()
            self.settings, self.status = Settings(), None
            await asyncio.to_thread(self._path.unlink, missing_ok=True)

    async def _keep(self) -> None:
        """Connected as long as the plugin is on. What is wrong is told once, not at each new attempt."""
        wait, told = RETRY, ""
        while True:
            try:
                await self._run()
            except PluginError as exc:
                self._missing(str(exc))
            except OSError as exc:  # SerialException too
                log.info("amplifier: %s", exc)
                self._missing("the connection with the amplifier was lost")
            except Exception:  # noqa: BLE001  (the rest of the program goes on)
                log.exception("amplifier")
                self._missing("it failed")
            wait = RETRY if self.problem != told else min(wait * 2, RETRY_MAX)
            told = self.problem
            await asyncio.sleep(wait)

    def _missing(self, why: str) -> None:
        if why != self.problem:
            log.warning("amplifier: %s; it keeps trying", why)
            self.log.add("error", f"{why}; it keeps trying")
        self.connected, self.problem = False, why

    def _open(self) -> spe.Port:
        found = next((p for p in bcd.ports(self._radio_port()) if p["id"] == self.settings.port), None)
        if found is None:
            raise PluginError("the amplifier is not plugged in")
        try:
            return spe.Port(found["device"], self.settings.baud)
        except (OSError, ValueError) as exc:  # SerialException is an OSError
            raise PluginError(f"the serial port of the amplifier cannot be used: {exc}") from None

    async def _run(self) -> None:
        opening = asyncio.ensure_future(asyncio.to_thread(self._open))
        try:
            port = await asyncio.shield(opening)
        except asyncio.CancelledError:
            with contextlib.suppress(PluginError):
                await asyncio.to_thread((await opening).close)
            raise
        self._port, self.misses = port, 0
        try:
            while True:
                async with self._talking:
                    await self._ask(port)
                await asyncio.sleep(POLL)
        finally:
            self._port, self.connected = None, False
            async with self._talking:  # a key that was pressed just now ends first
                await asyncio.to_thread(port.close)

    async def _talk(self, doing: Callable, *args: object) -> object:
        """In a thread, and always to its end: two threads must never read from the port."""
        work = asyncio.ensure_future(asyncio.to_thread(doing, *args))
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                await work
            raise

    async def _ask(self, port: spe.Port) -> spe.Status | None:
        """How it is now; None when it did not say so."""
        now = await self._talk(port.ask, spe.STATUS, spe.Status, ANSWER)
        if now is None:
            self.misses += 1
            if self.misses >= MISSES:
                self._missing("the amplifier does not answer: is it switched on?")
            return None
        was, self.status, self.misses = self.status, now, 0
        if not self.connected:
            self.connected, self.problem = True, ""
            self.log.add("info", f"Connected: {self._name(now)}")
            log.info("amplifier: connected, %s", self._name(now))
            was = None
        self._tell(was, now)
        return now

    def _name(self, s: spe.Status) -> str:
        return s.model.name if s.model else f"a type that is not known here ({s.id})"

    def _tell(self, was: spe.Status | None, now: spe.Status) -> None:
        """What changed, in the log."""
        for name, text in (
            ("operate", "OPERATE" if now.operate else "STANDBY"), ("band", f"Band {now.band or '?'}"), ("antenna", f"Antenna {now.antenna or 'none'}"),
            ("input", f"Input {now.input}"), ("level", f"Power {spe.LEVELS.get(now.level, now.level)}"),
        ):  # fmt: skip
            if was is None or getattr(was, name) != getattr(now, name):
                self.log.add("rx", text)
        for name, words in (("warning", spe.WARNINGS), ("alarm", spe.ALARMS)):
            letter = getattr(now, name)
            if letter != (getattr(was, name) if was else ""):
                text = f"{name.capitalize()}: {words.get(letter, letter)}" if letter else f"No {name} any more"
                self.log.add("error" if letter else "info", text)
                if letter and name == "alarm":
                    log.warning("amplifier: %s", text)

    # ------------------------------------------------------------- the keys

    async def press(self, key: str, operate: bool | None = None) -> None:
        """One key, once. ``operate``: what the OPERATE key should lead to."""
        standby = key == "operate" and operate is False
        on_air = "" if standby else await self._on_air()
        async with self._talking:
            port, self.note = self._port, ""
            if port is None or not self.connected:
                raise PluginError("there is no connection with the amplifier")
            was = await self._ask(port)
            if was is None:
                raise PluginError("the amplifier does not say how it is: use its own keys")
            if key == "operate" and was.operate == operate:
                return
            if was.model is None:
                raise PluginError(f"this type ({was.id}) is not known here, so it is only read")
            if not standby:
                if was.transmitting or on_air in BUSY:
                    raise PluginError("not while it transmits")
                display = await self._talk(port.ask, spe.DISPLAY, spe.Display, ANSWER)
                if display is None:
                    raise PluginError("the amplifier does not say what it shows: use its own keys")
                if display.setting:
                    raise PluginError("the amplifier shows a menu, where the keys mean something else: leave that first")
            self.log.add("tx", "STANDBY" if standby else key.upper())
            log.info("amplifier: key %s", "standby" if standby else key)
            taken = await self._talk(port.ask, spe.KEYS[key], int, ANSWER)
            name = "operate" if key == "operate" else KEYS[key]
            if name is None:  # TUNE: the status does not show it
                if taken != spe.KEYS[key]:
                    self._refused(key)
                return
            until = asyncio.get_running_loop().time() + SETTLE
            while asyncio.get_running_loop().time() < until:
                now = await self._ask(port)
                if now is not None and getattr(now, name) != getattr(was, name):
                    return
                await asyncio.sleep(0.05)
            self._refused(key)

    def _refused(self, key: str) -> None:
        self.note = f"The amplifier did not change after {key.upper()}. Look at the amplifier itself."
        self.log.add("error", self.note)

    # ---------------------------------------------------------- for the pages

    async def act(self, what: object, form: dict) -> None:
        """A key on the page."""
        if not self.settings.on:
            raise PluginError("this plugin is off")
        try:
            if what == "operate" and isinstance(form.get("value"), bool):
                await self.press("operate", form["value"])
            elif isinstance(what, str) and what in KEYS:
                await self.press(what)
            else:
                raise PluginError("there is no such key")
        except OSError as exc:
            raise PluginError(f"the amplifier cannot be reached: {exc}") from None

    def _link(self) -> dict:
        return {"connected": self.connected, "text": "Connected" if self.connected else f"No connection: {self.problem}" if self.problem else "Connecting…"}

    def panel(self, after: object = 0) -> dict:
        s = self.status
        about = None
        if s is not None:
            model = s.model
            about = {k: v for k, v in asdict(s).items() if k not in ("warning", "alarm")} | {
                "name": model.name if model else s.id, "known": model is not None, "most": model.watts if model else 2000,
                "level": spe.LEVELS.get(s.level, s.level), "tuner": spe.TUNERS.get(s.tuner, ""),
                "warning": spe.WARNINGS.get(s.warning, s.warning), "alarm": spe.ALARMS.get(s.alarm, s.alarm),
            }  # fmt: skip
        return {"on": self.settings.on, "link": self._link(), "old": not self.connected or bool(self.misses), "status": about, "note": self.note,
                "log": self.log.after(after if type(after) is int else 0)}  # fmt: skip

    def active(self) -> list[dict]:
        """For the menu. Each of the kind "amplifier" also has a strip under Rig control, and answers as ``panel`` does."""
        return [{"key": self.key, "title": self.title, "kind": "amplifier"}] if self.settings.on else []

    async def known(self) -> dict:
        """For the page Plugins."""
        status, s = None, self.status
        if self.settings.on:
            text = f"{self._name(s)}, {'OPERATE' if s.operate else 'STANDBY'}." if self.connected and s else f"{self._link()['text']}."
            status = {"ok": self.connected, "text": text}
        return {"key": self.key, "title": self.title, "kind": "amplifier", "about": self.about, "status": status, **asdict(self.settings),
                "ports": [{"id": p["id"], "name": p["name"]} for p in await asyncio.to_thread(bcd.ports, self._radio_port())], "bauds": BAUDS}  # fmt: skip
