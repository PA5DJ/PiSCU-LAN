"""The database servers that the operator added, and the programs whose logbooks can be on them.

A program is a ``Kind``: how to find, make and open its logbooks. What ``open`` gives is what web/logbook.py works with
(shackassistant.Remote is the example): title, close, meta, head, changes and write, and for the setup of the station
setup, set_station, uploads and upload_setup. For another program: write such a module and add it to KINDS.

The logins stay on the Pi, in a file only the service can read; a password is never given back or logged.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import shackassistant
from .logbook import LogError
from .qrz import write_private


@dataclass(frozen=True)
class Kind:
    title: str
    #: Opens a connection: the login and a database, "" for none.
    connect: Callable
    #: login, connect -> [{"database", "name", "station", "qsos", "contest"}]
    find: Callable
    #: login, name, station, connect -> the database of a new logbook
    make: Callable
    #: login, database, connect -> the logbook
    open: Callable


KINDS = {
    "shackassistant": Kind("ShackAssistant", shackassistant.connect, shackassistant.find, shackassistant.make, shackassistant.Remote),
}


class Servers:
    """The logins, each under a name of the operator's. What a logbook here refers to is its key, which stays the same
    when the name or the address changes; it looks like "host:port". One of them is in use: its logbooks are offered."""

    def __init__(self, path: Path, connect: Callable | None = None) -> None:
        self._path, self._connect = path, connect
        self._lock = threading.Lock()
        self._logins: dict[str, dict] = {}
        try:
            data = json.loads(path.read_text("utf-8"))
            self._logins = {k: {"name": str(v.get("name") or v["host"]), "kind": str(v.get("kind") or "shackassistant"), "host": str(v["host"]),
                                "port": int(v["port"]), "user": str(v["user"]), "password": str(v["password"]), "in_use": v.get("in_use") is True}
                            for k, v in data.items()}  # fmt: skip
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            pass

    def known(self) -> list[dict]:
        """Without the passwords."""
        logins = self._logins
        used = next((k for k, v in logins.items() if v["in_use"]), next(iter(logins), None))
        return [{"server": k} | {f: v[f] for f in ("name", "kind", "host", "port", "user")} | {"in_use": k == used} for k, v in logins.items()]

    def _login(self, server: object) -> dict:
        login = self._logins.get(str(server))
        if login is None:
            raise LogError(f"there is no login for {str(server)[:80]} any more: add the server under Network Logbook in the settings")
        return login

    def _kind(self, login: dict) -> tuple[Kind, Callable]:
        kind = KINDS.get(login["kind"])
        if kind is None:
            raise LogError(f"PiSCU-LAN does not know the logbooks of {login['kind'][:40]}")
        return kind, self._connect or kind.connect

    def _filled_in(self, server: str, kind: object, host: object, port: object, user: object, password: object) -> dict:
        """A login as it was typed. An empty password means the one there was, but only for the same account: it must not
        go to another address."""
        kind = str(kind or "shackassistant")
        host, user, password = str(host or "").strip().lower(), str(user or "").strip(), str(password or "")
        try:
            number = int(str(port or "").strip() or 3306)
        except ValueError:
            number = 0
        if kind not in KINDS:
            raise LogError("choose the program that the logbooks are of")
        if not re.fullmatch(r"[a-z0-9]([a-z0-9._-]{0,252})", host) or not 0 < number < 65536:
            raise LogError("fill in the name or address of the server, and its port (usually 3306)")
        if not user or max(len(user), len(password)) > 200:
            raise LogError("fill in the user name and password of the server")
        before = self._login(server) if server else {}
        if before and before["kind"] != kind:
            raise LogError("add a new server for the logbooks of another program")
        if not password and before:
            if (before["host"], before["port"], before["user"]) != (host, number, user):
                raise LogError("type the password again: this is another server or user name")
            password = before["password"]
        return {"kind": kind, "host": host, "port": number, "user": user, "password": password}

    def save(self, server: object, name: object, host: object, port: object, user: object, password: object, kind: object = "") -> str:
        """Keeps a login, a new one when ``server`` is empty, and gives its key."""
        name, key = " ".join(str(name or "").split()), str(server or "")
        if not name or len(name) > 40:
            raise LogError("give the server a name, of 40 characters at most")
        with self._lock:
            new = self._filled_in(key, kind, host, port, user, password)
            for other, login in self._logins.items():
                if other != key and login["name"].casefold() == name.casefold():
                    raise LogError(f"there is already a server called {login['name']}")
                if other != key and all(login[f] == new[f] for f in ("kind", "host", "port", "user")):
                    raise LogError(f"this account is there already: {login['name']}")
            in_use = self._logins[key]["in_use"] if key else not self._logins
            if not key:
                address = key = f"{new['host']}:{new['port']}"
                n = 1
                while key in self._logins:
                    n += 1
                    key = f"{address}#{n}"
            self._logins = self._logins | {key: {"name": name, "in_use": in_use} | new}
            write_private(self._path, self._logins)
        return key

    def use(self, server: object) -> None:
        with self._lock:
            self._login(server)
            self._logins = {k: v | {"in_use": k == server} for k, v in self._logins.items()}
            write_private(self._path, self._logins)

    def forget(self, server: object = None) -> None:
        """Removes a login; without a server all of them."""
        with self._lock:
            self._logins = {k: v for k, v in self._logins.items() if server is not None and k != server}
            if self._logins:
                write_private(self._path, self._logins)
            else:
                self._path.unlink(missing_ok=True)

    def test(self, server: object, host: object, port: object, user: object, password: object, kind: object = "") -> int:
        """Tries a login as it was typed, without keeping it, and gives the number of logbooks it sees."""
        login = {"name": str(host)} | self._filled_in(str(server or ""), kind, host, port, user, password)
        kind_, connect = self._kind(login)
        return len(kind_.find(login, connect))

    def find(self, server: object) -> list[dict]:
        """The logbooks on a server."""
        login = self._login(server)
        kind, connect = self._kind(login)
        return kind.find(login, connect)

    def make(self, server: str, name: str, station: dict[str, str]) -> str:
        """Makes an empty logbook and gives its database; never touches one that is there."""
        login = self._login(server)
        kind, connect = self._kind(login)
        return kind.make(login, name, station, connect)

    def open(self, server: str, database: str):
        login = self._login(server)
        kind, connect = self._kind(login)
        return kind.open(login, database, connect)
