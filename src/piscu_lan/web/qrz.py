"""Looks a callsign up at QRZ.com's XML service, with the operator's own QRZ login.

The login stays on the Pi, in a file only the service can read. It is never given back to a browser, and no
address or answer that could hold it is logged. The calls wait for the network: use asyncio.to_thread.
"""

from __future__ import annotations

import json
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree
from pathlib import Path

from .. import __version__

URL = "https://xmldata.qrz.com/xml/current/"
#: Answers kept, so the same station is asked once.
KEEP = 500


class QrzError(ValueError):
    """No answer; the text says why, and never holds the login."""


def write_private(path: Path, data: object) -> None:
    """Writes JSON that only the service can read."""
    temporary = path.with_suffix(".new")
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(temporary, path)


class NotThere(QrzError):
    """QRZ answers, but does not know this callsign."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # the login goes to QRZ and nowhere else


def fetch(query: dict[str, str]) -> bytes:
    request = urllib.request.Request(URL + "?" + urllib.parse.urlencode(query), headers={"User-Agent": "PiSCU-LAN"})
    with urllib.request.build_opener(_NoRedirect).open(request, timeout=10) as r:
        return r.read(200_000)


def home_call(call: str) -> str:
    """The callsign without what comes before or after it: PJ4/K1ABC/P gives K1ABC."""
    parts = call.split("/")
    if len(parts) == 2:
        return parts[1] if len(parts[0]) <= 2 or (len(parts[1]) > len(parts[0])) else parts[0]
    return parts[1] if len(parts) == 3 else parts[0]


def parse(answer: bytes) -> dict[str, dict[str, str]]:
    """{"Session": {...}, "Callsign": {...}}, tags without their namespace."""
    try:
        root = ElementTree.fromstring(answer)
    except ElementTree.ParseError:
        raise QrzError("QRZ gave an answer that cannot be read") from None
    return {node.tag.split("}")[-1]: {n.tag.split("}")[-1]: (n.text or "").strip() for n in node} for node in root}


class Qrz:
    def __init__(self, path: Path, fetch_=fetch) -> None:
        self._path, self._fetch = path, fetch_
        self._lock = threading.Lock()
        self._key = ""
        self._known: dict[str, dict] = {}
        self._login = {"username": "", "password": ""}
        try:
            data = json.loads(path.read_text("utf-8"))
            if all(isinstance(data.get(k), str) for k in self._login):
                self._login = {k: data[k] for k in self._login}
        except (AttributeError, OSError, ValueError):
            pass

    @property
    def username(self) -> str:
        """Whose login it is; "" when there is none."""
        return self._login["username"]

    def _ask(self, query: dict[str, str]) -> dict[str, dict[str, str]]:
        try:
            return parse(self._fetch(query))
        except urllib.error.HTTPError as exc:
            raise QrzError(f"QRZ does not answer (HTTP {exc.code})") from None
        except OSError:
            raise QrzError("QRZ cannot be reached: is the Pi on the internet?") from None

    def _log_in(self, login: dict[str, str]) -> str:
        session = self._ask(login | {"agent": f"PiSCU-LAN/{__version__}"}).get("Session", {})
        if not session.get("Key"):
            why = session.get("Error", "")
            for secret in login.values():
                why = why.replace(secret, "…") if secret else why
            raise QrzError(f"QRZ did not accept the login: {why[:200] or 'no reason given'}")
        return session["Key"]

    def set_login(self, username: object, password: object) -> None:
        """Tries a login and keeps it; empty removes it. An empty password keeps the one there was."""
        username, password = str(username or "").strip(), str(password or "")
        with self._lock:
            if not username:
                self._login, self._key = {"username": "", "password": ""}, ""
                self._known.clear()
                self._path.unlink(missing_ok=True)
                return
            if not password and username == self._login["username"]:
                password = self._login["password"]
            if not password or max(len(username), len(password)) > 200:
                raise QrzError("fill in the QRZ username and password")
            login = {"username": username, "password": password}
            key = self._log_in(login)
            write_private(self._path, login)
            self._login, self._key = login, key
            self._known.clear()

    def look_up(self, call: str) -> dict[str, str]:
        """What QRZ knows: name, qth, country, locator, dxcc, cqz, ituz, state, qsl_via. Raises QrzError."""
        home = home_call(call.strip().upper())
        if not re.fullmatch(r"[A-Z0-9]{3,12}", home):
            raise NotThere("fill in a callsign first")
        with self._lock:
            if not self.username:
                raise QrzError("fill in your QRZ login first, under QRZ login")
            if home not in self._known:
                fresh = not self._key
                if fresh:
                    self._key = self._log_in(self._login)
                answer = self._ask({"s": self._key, "callsign": home})
                if not answer.get("Session", {}).get("Key") and not fresh:  # the session ended: once more
                    self._key = self._log_in(self._login)
                    answer = self._ask({"s": self._key, "callsign": home})
                if len(self._known) >= KEEP:
                    self._known.clear()
                self._known[home] = self._found(home, answer)
            found = dict(self._known[home])
        if home != call.strip().upper():  # elsewhere now: only who it is
            found = {k: v for k, v in found.items() if k in ("name", "qsl_via")}
        return found

    @staticmethod
    def _found(home: str, answer: dict[str, dict[str, str]]) -> dict[str, str]:
        d, session = answer.get("Callsign", {}), answer.get("Session", {})
        if not d.get("call"):
            why = session.get("Error", "")
            if "not found" in why.lower():
                raise NotThere(f"{home} is not on QRZ")
            raise QrzError(f"QRZ: {why[:200] or 'no answer'}")
        found = {
            "name": " ".join(f"{d.get('fname', '')} {d.get('name', '')}".split()),
            "qth": d.get("addr2", ""), "country": d.get("land") or d.get("country", ""), "locator": d.get("grid", "").upper(),
            "dxcc": d.get("dxcc", ""), "cqz": d.get("cqzone", ""), "ituz": d.get("ituzone", ""), "state": d.get("state", ""),
            "qsl_via": d.get("qslmgr", ""),
        }  # fmt: skip
        return {k: v[:100] for k, v in found.items() if v}
