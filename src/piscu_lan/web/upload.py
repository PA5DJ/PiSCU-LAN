"""Sends the QSOs that are logged on the Pi on to QRZ.com, HRDLog.net, eQSL.cc and Club Log (web/services.py).

What has to go waits in the table ``upload`` of the logbook's file, one row per QSO and service, made together with the
QSO: so logging never waits for the internet, and nothing gets lost with a restart. Who logs a QSO uploads it: an import
and what comes from ShackAssistant's server do not go into the queue.

Which services are on, and the data to log in with, are per logbook. For one of ShackAssistant's they are in its own
Station Setup, on the server; for a logbook on the Pi in a file that only the service can read. Club Log's token is in that
file for both, because ShackAssistant has no place for it. None of it ever goes to a browser or into the log.

A login that is refused stops the service for that logbook, also after a restart, until the data change or the operator says
so: trying on would get the address blocked. No connection and a service that is down are tried again later.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .. import clock
from ..within import within
from . import services
from .logbook import Logbook, LogError
from .qrz import write_private
from .shackassistant import SETUP, setup_values

log = logging.getLogger(__name__)

#: Only here: ShackAssistant logs in to Club Log in another way.
TOKEN = {"ClubLogToken": "secret"}
#: What a logbook on the Pi keeps for this.
OWN = {key: SETUP[key] for name, needs in services.NEEDS.items() for key in (services.FLAGS[name], *needs) if key in SETUP} | TOKEN
SECRETS = [key for key, kind in OWN.items() if kind == "secret"]
#: Seconds between two requests to a service.
GAP = 5
#: Minutes until a service that did not work is tried again; the last one stays.
AGAIN = 1, 5, 15, 60
#: Seconds after which it is given up for a QSO, when it was tried a few times too.
GIVE_UP = 7 * 86400
#: Answers that nobody understands, one after the other, before it stops.
STRANGE = 3
#: Seconds that the data to log in with are kept in memory.
REMEMBER = 600


class Uploads:
    def __init__(self, path: Path, book: Logbook, fetch: Callable = services.fetch, clock_set: Callable[[], bool] = clock.is_set) -> None:
        self._path, self._book, self._fetch, self._clock_set = path, book, fetch, clock_set
        self._lock = threading.RLock()
        #: "books": {logbook: {key: value}}, "paused": {logbook: {service: {"why", "mark"}}}.
        self._kept: dict = {"books": {}, "paused": {}, "salt": secrets.token_hex(16)}
        with contextlib.suppress(OSError, ValueError):
            data = json.loads(path.read_text("utf-8"))
            if isinstance(data, dict) and all(isinstance(data.get(k), type(v)) for k, v in self._kept.items()):
                self._kept = data
        self._setups: dict[int, tuple[int, float, dict[str, str]]] = {}
        self._away: dict[int, float] = {}  # logbooks whose server did not answer, and until when to leave it
        #: (logbook, service): how often it failed, until when to leave it, and why.
        self._failed: dict[tuple[int, str], tuple[int, float, str]] = {}
        self._strange: dict[tuple[int, str], int] = {}
        self._wakes: list[asyncio.Event] = []

    def _write(self) -> None:
        write_private(self._path, self._kept)

    # ------------------------------------------------------------ the setup

    def setup(self, book: object) -> dict:
        """The station of a logbook with what is filled in for uploading; of secrets only whether they are there."""
        row = self._book.book(book)
        own = self._kept["books"].get(str(row["id"]), {})
        if row["server"]:
            there = self._book.station_setup(row["id"])
            return there | {"more": there["more"] | {key: bool(own.get(key)) for key in TOKEN}}
        return {"more": {key: bool(own.get(key)) if kind == "secret" else own.get(key) == "True" if kind == "flag" else own.get(key, "")
                         for key, kind in OWN.items()}}  # fmt: skip

    def save(self, book: object, fields: dict) -> None:
        """Changes the setup; ``fields`` as for Logbook.change, and only what changed."""
        row = self._book.book(book)
        more = fields.get("more") if isinstance(fields.get("more"), dict) else {}
        known = TOKEN if row["server"] else OWN
        own = setup_values({k: v for k, v in more.items() if k in known}, known)
        if not (own.get("ClubLogToken") or "x").isascii() or " " in own.get("ClubLogToken", ""):
            raise LogError("that is not a token of Club Log: it is one word, without spaces")
        rest = {k: v for k, v in more.items() if k not in known}
        if row["server"]:
            if rest or any(k in fields for k in ("station", "locator", "operator", "location")):
                self._book.change(row["id"], fields | {"more": rest})
        elif rest:
            raise LogError(f"unknown field {next(iter(rest))[:40]}")
        with self._lock:
            kept = self._kept["books"].get(str(row["id"]), {}) | own
            if own:
                self._kept["books"][str(row["id"])] = {k: v for k, v in kept.items() if v}
                self._write()
            self._setups.pop(row["id"], None)
        if not row["server"]:
            self._book.set_uploads(row["id"], [name for name, flag in services.FLAGS.items() if kept.get(flag) == "True"])
        self.wake()

    def tidy(self) -> None:
        """Forgets what belongs to logbooks that are gone: another one may get the same number."""
        there = {str(b["id"]) for b in self._book.books()["books"]}
        with self._lock:
            self._setups = {}
            for part in ("books", "paused"):
                if gone := self._kept[part].keys() - there:
                    self._kept[part] = {k: v for k, v in self._kept[part].items() if k not in gone}
                    self._write()

    def forget(self) -> None:
        """Everything: the Pi starts over."""
        with self._lock:
            self._kept |= {"books": {}, "paused": {}}
            self._setups = {}
            self._path.unlink(missing_ok=True)
        for book in self._book.books()["books"]:
            if not book["server"]:
                self._book.set_uploads(book["id"], [])

    def _login(self, book: dict) -> dict[str, str] | None:
        """What to log in with, for a logbook; None while its server does not answer."""
        key, version = book["id"], self._book.setups
        with self._lock:
            known = self._setups.get(key)
            own = self._kept["books"].get(str(key), {})
        if known and known[0] == version and time.monotonic() - known[1] < REMEMBER:
            return known[2]
        if self._away.get(key, 0) > time.monotonic():
            return None
        if book["server"]:
            try:
                found = self._book.upload_setup(book["server"]) | {k: own.get(k, "") for k in TOKEN}
            except LogError as exc:
                self._away[key] = time.monotonic() + 60
                log.info("uploads: %s", exc)
                return None
        else:
            found = own
        with self._lock:
            self._setups[key] = version, time.monotonic(), found
        return found

    def _mark(self, service: str, setup: dict[str, str]) -> str:
        """Tells whether the data to log in with are still the same ones."""
        return hashlib.sha256(json.dumps([self._kept["salt"], *(setup.get(k, "") for k in services.NEEDS[service])]).encode()).hexdigest()

    # ------------------------------------------------------------ the queue

    def _pause(self, book: int, service: str, why: str, setup: dict[str, str]) -> None:
        log.warning("%s: %s; stopped for this logbook", services.NAMES[service], why)
        with self._lock:
            self._kept["paused"].setdefault(str(book), {})[service] = {"why": why, "mark": self._mark(service, setup)}
            self._write()

    def _paused(self, book: int, service: str) -> dict | None:
        return self._kept["paused"].get(str(book), {}).get(service)

    def _go_on(self, book: int, service: str) -> None:
        with self._lock:
            self._failed.pop((book, service), None)
            self._strange.pop((book, service), None)
            if self._kept["paused"].get(str(book), {}).pop(service, None):
                self._write()

    def _ready(self, book: dict, service: str) -> dict[str, str] | None:
        """What to log in with, if this service can be used for this logbook now."""
        if (failed := self._failed.get((book["id"], service))) and failed[1] > time.monotonic():
            return None
        setup = self._login(book)
        if setup is None:
            return None
        if paused := self._paused(book["id"], service):
            if paused["mark"] == self._mark(service, setup):
                return None
            self._go_on(book["id"], service)  # other data: one more try
        if not setup.get(services.NEEDS[service][0]):
            self._pause(book["id"], service, f"no {services.MISSING[service]} filled in yet", setup)
            return None
        return setup

    def step(self, service: str) -> bool:
        """Sends one QSO to a service, if there is one to send. Waits for the network: call it in a thread."""
        if not self._clock_set():
            return False  # the certificates cannot be checked, nor is the time of a QSO right
        for book in self._book.uploading(service, time.time()):
            if setup := self._ready(book, service):
                return self._send(book, service, setup)
        return False

    def _send(self, book: dict, service: str, setup: dict[str, str]) -> bool:
        qso = self._book.next_upload(book["id"], service, time.time())
        if qso is None:
            return False
        name, call = services.NAMES[service], qso["callsign"]
        fields = services.record(qso)
        if qso["station"] != book["station"]:
            answer = services.Answer("refused", f"logged as {qso['station'] or 'nobody'}, and this logbook is of {book['station']}")
        else:
            try:
                answer = services.read(service, *self._fetch(*services.request(service, fields, setup)))
            except OSError as exc:  # also what urllib raises
                answer = services.Answer("later", f"cannot be reached ({getattr(exc, 'reason', None) or type(exc).__name__})")
            except Exception as exc:  # half an answer, or something in the data that cannot be sent
                answer = services.Answer("unknown", f"could not be used ({type(exc).__name__})")
        text, key = services.clean(answer.text, setup), (book["id"], service)
        log.log(logging.INFO if answer.kind in ("added", "duplicate") else logging.WARNING, "%s: %s %s %s %s UTC: %s%s", name, call,
                qso["band"], qso["submode"] or qso["mode"], qso["start"][:16], answer.kind, f" ({text})" if text else "")  # fmt: skip
        strange = self._strange.pop(key, 0)
        if answer.kind == "later":
            times = self._failed.get(key, (0,))[0]
            wait = answer.wait or AGAIN[min(times, len(AGAIN) - 1)] * 60
            self._failed[key] = times + 1, time.monotonic() + wait, text
            if qso["tries"] >= len(AGAIN) and time.time() - qso["made"] > GIVE_UP:
                self._book.uploaded(qso["uid"], service, "refused", f"given up after a week: {name} {text}")
            else:
                self._book.uploaded(qso["uid"], service, "waiting", text, wait=wait)
            return True
        self._failed.pop(key, None)
        if answer.kind == "login":
            self._book.uploaded(qso["uid"], service, "waiting", text)
            self._pause(*key, text, setup)
            return True
        if answer.kind == "unknown":
            self._strange[key] = strange + 1
            if strange + 1 >= STRANGE:
                self._strange.pop(key)
                self._pause(*key, f"it {text}", setup)
        self._book.uploaded(qso["uid"], service, "done" if answer.kind in ("added", "duplicate") else "refused", text)
        return True

    def state(self) -> list[dict]:
        """For the page: how it goes with each service that is on in the logbook in use, or has something left."""
        book, found = self._book.current, []
        if book is None:
            return found
        counts = self._book.upload_counts(book["id"])
        for service, name in services.NAMES.items():
            on = service in book["uploads"].split()
            waiting, refused = counts.get((service, "waiting"), 0), counts.get((service, "refused"), 0)
            if not on and not waiting and not refused:
                continue
            paused, failed, why, again = self._paused(book["id"], service), self._failed.get((book["id"], service)), "", False
            if not on:
                why = "switched off"
            elif paused:
                why, again = paused["why"], True
            elif waiting and not self._clock_set():
                why = "the clock of the Pi is not set yet"
            elif waiting and self._away.get(book["id"], 0) > time.monotonic():
                why, again = "the login is in the logbook on the server, and that does not answer", True
            elif waiting and failed and failed[1] > time.monotonic():
                why, again = failed[2], True
            found.append({"service": service, "name": name, "on": on, "paused": bool(on and paused), "waiting": waiting, "refused": refused,
                          "why": why, "again": on and (again or refused > 0)})  # fmt: skip
        return found

    def again(self, service: object) -> None:
        """Tries again now what waits or was refused in the logbook in use."""
        book = self._known(service)
        self._go_on(book, str(service))
        self._away.pop(book, None)
        self._book.upload_again(book, service)
        self.wake()

    def send(self, service: object, uids: object) -> None:
        """Sends these QSOs of the logbook in use, whatever happened to them before."""
        self._known(service)
        self._book.upload(uids, str(service))
        self.wake()

    def skip(self, service: object) -> None:
        """Does not send what waits or was refused in the logbook in use."""
        self._book.upload_skip(self._known(service), service)

    def _known(self, service: object) -> int:
        if service not in services.NAMES or self._book.current is None:
            raise LogError("unknown service")
        return self._book.current["id"]

    # --------------------------------------------------------------- running

    def wake(self) -> None:
        """Something changed; from any thread."""
        with contextlib.suppress(RuntimeError):  # the loop is gone
            for event in self._wakes:
                self._loop.call_soon_threadsafe(event.set)

    async def run(self) -> None:
        """One task per service, so a slow one does not hold the others up."""
        self._loop = asyncio.get_running_loop()
        async with asyncio.TaskGroup() as tasks:
            for service in services.NAMES:
                self._wakes.append(event := asyncio.Event())
                tasks.create_task(self._keep_sending(service, event), name=f"upload-{service}")

    async def _keep_sending(self, service: str, event: asyncio.Event) -> None:
        while True:
            event.clear()
            try:
                sent = await asyncio.to_thread(self.step, service)
            except LogError as exc:
                sent = False
                log.warning("uploads: %s", exc)
            except Exception:
                sent = False
                log.exception("uploads to %s", services.NAMES[service])
            if sent:
                await asyncio.sleep(GAP)
            else:
                with contextlib.suppress(TimeoutError):
                    await within(event.wait(), 30)
