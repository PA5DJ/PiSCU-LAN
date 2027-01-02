"""PathFinder over the network: what its server, and its Windows program, say on TCP port 7373.

It asks for the password (AUTH_REQUIRED, AUTH <password>, AUTH_OK or AUTH_FAIL; the Windows program can do without), says what the rotator is
("MODE=AZ+EL HOME=JO22LO") and then, without being asked, where it is about once a second ("AZ=123.0 EL=45.0"). The password is not encrypted.

``Link`` does what ``gs232.Port`` does, and takes the commands of that one. Everything here blocks, so it runs in threads.
"""

from __future__ import annotations

import contextlib
import re
import select
import socket
import threading
import time
from collections.abc import Callable

from .base import PluginError

PORT = 7373
#: To connect and to log in (s); the server itself waits 5 s for the password.
CONNECT = 5.0
POSITION = re.compile(r"AZ=\s*(\d{1,3}(?:\.\d+)?)(?:\s+EL=\s*(\d{1,3}(?:\.\d+)?))?$")
BANNER = re.compile(r"MODE=AZ(\+EL)?(?:\s+HOME=(\S*))?$")
SIMPLE = {"R": "CW", "L": "CCW", "U": "UP", "D": "DOWN", "S": "STOP"}
#: The server says exactly 0 when the interface does not answer. From further away than this (degrees) that is not believed.
NEAR_NORTH = 20


def words(command: str) -> tuple[str, ...]:
    """A GS-232 command as PathFinder wants it."""
    if command in SIMPLE:
        return (SIMPLE[command],)
    az, _, el = command[1:].partition(" ")
    return (f"GOTO {int(az)}", f"GOTO_EL {int(el)}") if el else (f"GOTO {int(az)}",)


class Link:
    def __init__(self, host: str, port: int, password: str, heard: Callable[[str], None]) -> None:
        """Connects and logs in. ``heard`` gets each line that is not understood."""
        self.elevation, self.home = False, ""
        self._heard, self._rest = heard, b""
        self._at: tuple[int, int | None] | None = None
        self._writing, self._reading = threading.Lock(), threading.Lock()
        self._end = threading.Event()
        try:
            self._socket = socket.create_connection((host, port), CONNECT)
        except OSError as exc:
            raise PluginError(f"PathFinder cannot be reached at {host}, port {port}: {exc.strerror or exc}") from None
        try:
            self._socket.settimeout(1.0)
            self._socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self._login(password)
        except BaseException as exc:
            self._socket.close()
            if isinstance(exc, OSError):
                raise PluginError("PathFinder ended the connection") from None
            raise

    def _login(self, password: str) -> None:
        until = time.monotonic() + CONNECT
        waiting: list[str] = []
        while time.monotonic() < until:
            waiting += self._lines(0.1)
            while waiting:
                line = waiting.pop(0)
                if line == "AUTH_REQUIRED":
                    if not password:
                        raise PluginError("PathFinder asks for a password")
                    self._say(f"AUTH {password}")
                elif line == "AUTH_FAIL":
                    raise PluginError("PathFinder refuses the password")
                elif line == "SERVER_FULL":
                    raise PluginError("PathFinder has too many connections already")
                elif (banner := BANNER.match(line)) is not None:
                    self.elevation, self.home = bool(banner[1]), (banner[2] or "").upper()
                    for other in waiting:
                        self._take(other)
                    return
        raise PluginError("what answers there is not PathFinder")

    def _say(self, line: str) -> None:
        self._socket.sendall(line.encode("ascii") + b"\r\n")

    def _lines(self, wait: float) -> list[str]:
        if not select.select([self._socket], [], [], wait)[0]:
            return []
        data = self._socket.recv(4096)
        if not data:
            raise ConnectionError("PathFinder ended the connection")
        *lines, rest = re.split(rb"[\r\n]+", self._rest + data)
        self._rest = rest[-200:]
        return [text for one in lines if (text := one.decode("ascii", "replace").strip())]

    def _take(self, line: str) -> tuple[int, int | None] | None:
        m = POSITION.match(line)
        if m is None:
            if not line.startswith("TARGET_"):
                self._heard(line)
            return None
        az, el = float(m[1]), float(m[2]) if m[2] and self.elevation else None
        if az > 450:
            return None
        if az == 0 and not el and self._at is not None and min(self._at[0] % 360, -self._at[0] % 360) > NEAR_NORTH:
            return None  # it says so when it does not know
        self._at = int(az + 0.5), None if el is None else int(el + 0.5)
        return self._at

    def write(self, command: str) -> None:
        with self._writing:
            self._socket.sendall("".join(f"{one}\r\n" for one in words(command)).encode("ascii"))

    def ask(self, command: str, wait: float) -> tuple[int, int | None] | None:
        """Where the rotator is, going by the last that came in; None when nothing did in ``wait`` seconds. ``command`` is not needed."""
        with self._reading:
            until = time.monotonic() + wait
            while time.monotonic() < until and not self._end.is_set():
                found = None
                for line in self._lines(0.05):
                    found = self._take(line) or found
                if found:
                    return found
        return None

    def close(self) -> None:
        self._end.set()
        with self._reading, self._writing, contextlib.suppress(OSError):
            self._socket.close()
