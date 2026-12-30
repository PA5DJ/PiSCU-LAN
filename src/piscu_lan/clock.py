"""The Pi's clock: how it was set, a time server of one's own, and setting it from a phone or computer.

Raspberry Pi OS sets it over the network (systemd-timesyncd). A Pi has no clock that runs on without power, so
without internet it is wrong after a start; the web interface then offers the time of the device it runs on.

Changing something needs root, so PiSCU-LAN only writes a request; systemd (piscu-lan-clock.path) runs
deploy/piscu-lan-clock.sh.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

REQUEST = Path("/run/piscu-lan/clock")
#: systemd-timesyncd makes this file, and touches it at each check.
SYNCHRONIZED = Path("/run/systemd/timesync/synchronized")
#: piscu-lan-clock.sh makes this one when it set the clock from a phone or computer. Gone after a start of the Pi.
FROM_DEVICE = Path("/run/piscu-lan-clock")
#: Written by piscu-lan-clock.sh: NTP=<the own server> and then the standard ones, for when it does not answer.
SETTING = Path("/etc/systemd/timesyncd.conf.d/piscu-lan.conf")
SERVER = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?|[0-9A-Fa-f:]*:[0-9A-Fa-f:.]*")
#: What the clock may be set to: 2026 to 2100.
EARLIEST, LATEST = 1767225600, 4102444800
TIMESYNC = ("org.freedesktop.timesync1", "/org/freedesktop/timesync1", "org.freedesktop.timesync1.Manager")


class ClockError(Exception):
    pass


def _ask() -> str:
    try:
        return subprocess.run(
            ["busctl", "--json=short", "get-property", *TIMESYNC, "ServerName", "NTPMessage"],
            capture_output=True, text=True, timeout=5,
        ).stdout  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _parse(answer: str) -> tuple[str, float | None]:
    """The server, and how far the clock was off at the last check (s; positive: it was behind)."""
    try:
        name, message = (json.loads(line)["data"] for line in answer.splitlines())
        sent, received, answered, back = (int(t) for t in message[8:12])
    except (ValueError, KeyError, TypeError, IndexError):
        return "", None
    return str(name), ((received - sent) + (answered - back)) / 2e6 if sent else None


def is_set() -> bool:
    return SYNCHRONIZED.exists() or FROM_DEVICE.exists()


def own_server() -> str:
    try:
        found = re.search(r"^NTP=(\S+)", SETTING.read_text("utf-8"), re.M)
    except OSError:
        return ""
    return found[1] if found else ""


def state(ask: Callable[[], str] = _ask) -> dict:
    server, offset = _parse(ask())
    try:
        checked = SYNCHRONIZED.stat().st_mtime
    except OSError:
        checked = None
    how = "network" if checked is not None else "device" if FROM_DEVICE.exists() else ""
    return {
        "how": how,
        "server": server if how == "network" else "",
        "offset": offset if how == "network" else None,
        "checked": checked,
        "own": own_server(),
        "now": time.time(),
    }


def _request(text: str) -> None:
    try:
        REQUEST.write_text(text + "\n", "ascii")
    except OSError as exc:
        raise ClockError(f"cannot change the clock: {exc.strerror}") from None


def use_server(name: object) -> None:
    """A time server of one's own, for example the router; "" for the standard ones."""
    name = str(name).strip()
    if name and not SERVER.fullmatch(name):
        raise ClockError(f"{name[:60]} is not a name or address of a time server")
    _request(f"server {name}".rstrip())


def shift(seconds: object) -> None:
    """Sets the clock from the device of the operator, which is ``seconds`` ahead."""
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        raise ClockError("say how far the clock is off")
    if SYNCHRONIZED.exists():
        raise ClockError("the clock is set over the network already")
    if not EARLIEST < time.time() + seconds < LATEST:  # also when it is not a number
        raise ClockError("the time of this phone or computer cannot be right")
    _request(f"shift {seconds:.6f}")
