"""The plugin that feeds a live card on the HAM4LIFE dashboard, as the Web Dashboard Feeder does on Windows.

It posts ``<address>/?station_update=<feed id>`` with the API key of the callsign and what the radio and the logbook say. The website shows
a station that was silent for five minutes as OFF AIR, so nothing is sent while the radio does not answer.

Everything that goes out is public there, so the locator and the last callsign can be left out. The API key goes to no other address than
the one it was typed for, not back to the browser, and not into a log.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import traceback
import urllib.parse
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path

from .. import __version__
from ..rig.models import MODES
from ..web.qrz import write_private
from ..web.services import fetch
from .base import PluginError

log = logging.getLogger(__name__)

URL = "https://dashboard.ham4life.com"
ADDRESS = re.compile(r"https://[a-z0-9]([a-z0-9.-]{0,250}[a-z0-9])?(:\d{1,5})?(/[A-Za-z0-9._~-]+)*")
FEED, KEY = re.compile(r"[A-Za-z0-9_-]{1,64}"), re.compile(r"[!-~]{1,200}")
#: At most so often (s), as in the Windows feeder; the website refuses more than 120 a minute.
INTERVALS = (10, 15, 30, 60, 120)
#: Nothing changed: then so often (s), or the website would show OFF AIR.
ALIVE = 60
#: How often the radio and the logbook are looked at (s).
LOOK = 2.0
#: The radio is there as long as it was heard in the last so many seconds.
SILENT = 15.0
#: After something went wrong (s): no answer, and refused.
RETRY, REFUSED = 30.0, 300.0


@dataclass(frozen=True, slots=True)
class Settings:
    on: bool = False
    url: str = URL
    feed: str = ""
    api_key: str = field(default="", repr=False)
    interval: int = 30
    place: bool = True  # with the locator and the location
    last: bool = True  # with the callsign of the last QSO


NAMES = [f.name for f in fields(Settings)]


def checked(form: dict) -> Settings:
    """Settings as they were typed, or read from the file."""
    if not all(isinstance(form[k], bool) for k in ("on", "place", "last")):
        raise PluginError("say on or off")
    if not all(isinstance(form[k], str) for k in ("url", "feed", "api_key")):
        raise PluginError("fill in text")
    url, feed, key = form["url"].strip().rstrip("/"), form["feed"].strip(), form["api_key"].strip()
    scheme, sep, rest = url.partition("://")
    host, slash, path = rest.partition("/")
    url = f"{scheme.lower()}{sep}{host.lower()}{slash}{path}" or URL
    if not ADDRESS.fullmatch(url):
        raise PluginError(f"the address of the dashboard is like {URL}")
    if (feed or form["on"]) and not FEED.fullmatch(feed):
        raise PluginError("fill in the feed ID of the website: letters, digits, - and _")
    if key and not KEY.fullmatch(key):
        raise PluginError("the API key has no spaces")
    if type(form["interval"]) is not int or form["interval"] not in INTERVALS:
        raise PluginError("choose the interval from the list")
    return Settings(form["on"], url, feed, key, form["interval"], form["place"], form["last"])


def mode_name(code: str) -> str:
    """As logging programs say it: CW, and not CW-U."""
    name = MODES.get(code, "")
    return name if name.startswith("DATA") else name.partition("-")[0]


class Dashboard:
    key = "dashboard"
    title = "Web Dashboard"
    about = "Shows your station live on dashboard.ham4life.com: frequency, band, mode, callsign and the last QSO. It needs no PC with the Web Dashboard Feeder."

    def __init__(self, path: Path, look: Callable[[], Awaitable[dict | None]]) -> None:
        """``look`` gives the radio ("hz", "mode", "radio", "heard": seconds since it last said something), None when that is not known,
        and the logbook ("station", "operator", "locator", "location", "last")."""
        self._path, self._look = path, look
        self.settings = self._load()
        self.problem = ""
        self.sent: dict[str, str] = {}
        self._at = 0.0  # when that was
        self._task: asyncio.Task | None = None
        self._changing = asyncio.Lock()

    def _load(self) -> Settings:
        try:
            return checked(asdict(Settings()) | json.loads(self._path.read_text("utf-8")))
        except (OSError, PluginError, TypeError, ValueError):
            return Settings()

    # ------------------------------------------------------------- lifecycle

    def start(self) -> None:
        if self.settings.on and self._task is None:
            self.problem, self.sent = "", {}
            self._task = asyncio.create_task(self._keep(), name="dashboard")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def change(self, form: dict) -> None:
        """Takes new settings; what is not in ``form`` stays. Without an API key the one there was stays, but only for the same address."""
        async with self._changing:
            old = self.settings
            new = checked(asdict(old) | {k: form[k] for k in NAMES if k in form})
            if not form.get("api_key"):
                new = replace(new, api_key=old.api_key if new.url == old.url else "")
            if new.on and not new.api_key:
                raise PluginError("fill in the API key of your callsign; the website shows it")
            if new == old:
                return
            await asyncio.to_thread(write_private, self._path, asdict(new))
            await self.stop()
            self.settings = new
            self.start()

    async def forget(self) -> None:
        async with self._changing:
            await self.stop()
            self.settings = Settings()
            await asyncio.to_thread(self._path.unlink, missing_ok=True)

    # --------------------------------------------------------------- sending

    async def _now(self) -> dict[str, str] | None:
        """What to send, in the names of the website; None while the radio does not answer."""
        seen, s = await self._look(), self.settings
        if seen is None or seen["heard"] > SILENT:
            return None
        return {
            "freq": f"{seen['hz'] / 1e6:.3f}", "band": seen["band"], "mode": seen["mode"], "mycall": seen["station"], "opcall": seen["operator"] or seen["station"],
            "radio": seen["radio"], "radio_label": seen["radio"], "op_status": "", "app": "PiSCU-LAN", "contestname": "",
            "locator": seen["locator"] if s.place else "", "location": seen["location"] if s.place else "", "call": seen["last"] if s.last else "",
        }  # fmt: skip

    async def _keep(self) -> None:
        wait_until = 0.0
        while True:
            try:
                now, clock = await self._now(), time.monotonic()
                if now is None:
                    self._say("the radio does not answer, so nothing is sent")
                elif clock >= wait_until:
                    past = clock - self._at if self.sent else float("inf")
                    # A new QSO goes at once, as with the Windows feeder.
                    worked = bool(now["call"]) and now["call"] != self.sent.get("call")
                    if past >= ALIVE or now != self.sent and (past >= self.settings.interval or worked):
                        wait = await self._send(now)
                        wait_until = time.monotonic() + wait
                    elif self.problem:
                        self._say("")
            except Exception as exc:  # noqa: BLE001  (the rest of the program goes on)
                at = traceback.extract_tb(exc.__traceback__)[-1]
                log.error("web dashboard: %s in %s, line %s", type(exc).__name__, Path(at.filename).name, at.lineno)  # no text: it may hold the key
                self._say("it failed")
                wait_until = time.monotonic() + RETRY
            await asyncio.sleep(LOOK)

    def _say(self, problem: str) -> None:
        if problem and problem != self.problem:
            log.warning("web dashboard: %s", problem)
        self.problem = problem

    async def _send(self, now: dict[str, str]) -> float:
        """How long to wait before the next one (s), on top of the interval."""
        s = self.settings
        body = urllib.parse.urlencode({**now, "api_key": s.api_key}).encode()
        headers = {"User-Agent": f"PiSCU-LAN/{__version__}", "Content-Type": "application/x-www-form-urlencoded"}
        try:
            status, _, text = await asyncio.to_thread(fetch, f"{s.url}/?station_update={s.feed}", body, headers)
        except (OSError, ValueError) as exc:
            log.info("web dashboard: %s", type(exc).__name__)
            self._say("the dashboard cannot be reached; it keeps trying")
            return RETRY
        try:
            good = status == 200 and json.loads(text).get("success") is True
        except (AttributeError, ValueError):
            good = False
        if good:
            if not self.sent or self.problem:
                log.info("web dashboard: %s is live", s.feed)
            self.sent, self._at = now, time.monotonic()
            self._say("")
            return 0
        if status == 403:
            self._say("the dashboard refuses this feed ID or API key")
            return REFUSED
        self._say("the dashboard gets too many updates" if status == 429 else f"the dashboard gives no good answer ({status}); is the address right?")
        return RETRY * 2

    # -------------------------------------------------------------- the page

    async def known(self) -> dict:
        """For the page Plugins."""
        kept, status = asdict(self.settings), None
        if self.settings.on:
            if self.problem:
                status = {"ok": False, "text": f"{self.problem[0].upper()}{self.problem[1:]}{'' if self.problem.endswith('?') else '.'}"}
            elif self.sent:
                what = ", ".join(filter(None, (f"{self.sent['freq']} MHz", self.sent["band"], self.sent["mode"], self.sent["mycall"] or "no callsign: make a logbook")))
                status = {"ok": True, "text": f"ON AIR: {what}. Sent {round(time.monotonic() - self._at)} s ago."}
            else:
                status = {"ok": None, "text": "Starting…"}
        return {"key": self.key, "title": self.title, "about": self.about, "status": status, "page": False, "has_key": bool(kept.pop("api_key")), **kept, "intervals": INTERVALS}
