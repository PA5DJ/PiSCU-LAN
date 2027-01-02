"""The protocol of Yaesu's GS-232A and GS-232B rotator interfaces, which PathFinder and many others speak too.

Commands end with CR. "C2" asks where the rotator is: an A answers "+0123+0045", a B "AZ=123 EL=045"; both are understood, so nobody has
to say which one it is. "M123" and "W123 045" turn to a heading. "R", "L", "U" and "D" turn until "S" stops it: nothing in the interface ends
that by itself, and PathFinder takes a second "L" while it turns left as a stop.

Everything here blocks, so it runs in threads.
"""

from __future__ import annotations

import contextlib
import os
import re
import threading
import time
from collections.abc import Callable

BAUDS = (1200, 2400, 4800, 9600, 19200)
POSITION = re.compile(r"AZ=\s*(\d{1,3})(?:\.\d+)?(?:\s*EL=\s*(\d{1,3}))?|^\+0(\d{3})(?:\+0(\d{3}))?$")
TURN = {"cw": "R", "ccw": "L", "up": "U", "down": "D"}
STOP = "S"


def position(line: str) -> tuple[int, int | None] | None:
    """Azimuth and elevation, when this line says where the rotator is."""
    m = POSITION.search(line)
    if m is None:
        return None
    az, el = (m[1], m[2]) if m[1] else (m[3], m[4])
    return (int(az), int(el) if el else None) if int(az) <= 450 else None


def query(elevation: bool) -> str:
    return "C2" if elevation else "C"


def go(az: int, el: int | None) -> str:
    return f"M{az:03d}" if el is None else f"W{az:03d} {el:03d}"


def _open(device: str, baud: int) -> object:
    import serial

    return serial.Serial(device, baud, timeout=0.1, write_timeout=1.0, **({"exclusive": True} if os.name == "posix" else {}))


class Port:
    """The serial port. Writing never waits for reading: a stop goes out while an answer is awaited."""

    def __init__(self, device: str, baud: int, heard: Callable[[str], None]) -> None:
        """``heard`` gets each line that is no position."""
        self._serial, self._heard = _open(device, baud), heard
        self._writing, self._reading = threading.Lock(), threading.Lock()
        self._end = threading.Event()
        self._rest = b""

    def write(self, command: str) -> None:
        with self._writing:
            self._serial.write(command.encode("ascii") + b"\r")

    def ask(self, command: str, wait: float) -> tuple[int, int | None] | None:
        """Where the rotator is; None when it did not say so in ``wait`` seconds."""
        with self._reading:
            self._serial.read(self._serial.in_waiting)  # an answer that came too late
            self._rest = b""
            self.write(command)
            until = time.monotonic() + wait
            while time.monotonic() < until and not self._end.is_set():
                data = self._rest + self._serial.read(max(1, self._serial.in_waiting))
                *lines, rest = re.split(rb"[\r\n]+", data)
                self._rest = rest[-200:]
                found = None
                for line in filter(None, (one.decode("ascii", "replace").strip() for one in lines)):
                    if (at := position(line)) is not None:
                        found = at
                    else:
                        self._heard(line)
                if found:
                    return found
        return None

    def close(self) -> None:
        self._end.set()
        with self._reading, self._writing, contextlib.suppress(Exception):
            self._serial.close()
