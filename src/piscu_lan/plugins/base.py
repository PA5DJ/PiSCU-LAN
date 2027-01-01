"""What a plugin for an antenna switch is.

A plugin gets its own settings and nothing else: no radio, no PTT, no other logins. It tells what the switch
knows, says what the switch should be told for a frequency, and carries out commands; when is up to the manager. It
runs on the program's event loop, so it must never block: 10 s without a sign of life and systemd restarts everything.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field

#: The two radio ports of a switch.
PORTS = {1: "A", 2: "B"}


class PluginError(Exception):
    """What cannot be done; the text is for the operator."""


@dataclass(frozen=True, slots=True)
class Settings:
    on: bool = False
    port: int = 1  # of this radio: 1 = A, 2 = B
    host: str = ""
    tcp: int = 9007
    password: str = field(default="", repr=False)
    autostart: bool = True  # connect when PiSCU-LAN starts
    # For a switch that does not do these itself:
    auto: bool = True  # the antenna follows the radio
    failsafe: bool = False
    failsafe_antenna: int = 1
    failsafe_oob: bool = False  # also outside the bands
    # A BCD controller on a serial port: the band as a number, for a filter or an amplifier.
    bcd: bool = False
    bcd_port: str = ""  # as bcd.ports() names it
    bcd_autostart: bool = True
    bcd_zero: bool = False  # 0 outside the bands
    bcd_map: tuple[int, ...] = tuple(range(1, 16))  # per band of bcd.BANDS


@dataclass(frozen=True, slots=True)
class Band:
    name: str
    start: int  # Hz, both ends included
    stop: int


@dataclass(frozen=True, slots=True)
class Change:
    """One setting that goes into the switch."""

    command: str
    text: str  # for the operator, who has to agree


class Log:
    """What went on with a switch, for its page. Only in memory."""

    def __init__(self) -> None:
        self._lines: deque[tuple[int, int, str, str]] = deque(maxlen=400)
        self._number = 0

    def add(self, kind: str, text: str) -> None:
        """``kind``: tx, rx, info or error."""
        self._number += 1
        self._lines.append((self._number, int(time.time()), kind, text[:300]))

    def after(self, number: int) -> list[tuple[int, int, str, str]]:
        return [line for line in self._lines if line[0] > number]


class Plugin:
    key = ""
    title = ""
    about = ""
    #: The settings in the switch itself that can be changed.
    parts: tuple[str, ...] = ()
    can_swap = False
    #: AUTOMATIC or MANUAL is in the switch, not in our settings.
    keeps_auto = False

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.log = Log()
        self.connected = False
        self.problem = ""  # why there is no connection, set by the manager
        self.status = ""  # what it does now, set by the manager
        # These are kept up to date by look().
        self.says = ""  # the frequency and what follows from it
        self.state = ""  # of this radio's port: "ok", "busy", "oob" (out of band), "noant", or "" when not known
        self.failsafe = False  # it is on the failsafe antenna
        self.auto = True
        self.note = ""  # what the switch itself has to say about this radio's port
        self.info: dict[str, str] = {}  # name, serial, version
        self.bands: dict[int, Band] = {}  # those in use
        self.antennas: dict[int, str] = {}  # number: name
        self.selected: dict[int, int] = {}  # port: antenna, 0 = none

    @property
    def port(self) -> int:
        return self.settings.port

    def take(self, settings: Settings) -> None:
        """Other settings that need no new connection."""
        self.settings = settings

    def band(self, hz: int) -> int | None:
        return next((n for n, b in self.bands.items() if b.start <= hz <= b.stop), None)

    async def run(self) -> None:
        """Connects, sets ``connected`` and keeps the state up to date. Ends or raises when the connection
        is lost; it is then started again after a while."""
        raise NotImplementedError

    @classmethod
    async def find(cls) -> list[dict]:
        """The switches of this kind on the network: {"host", "tcp", "name", "serial"}."""
        raise NotImplementedError

    def look(self, hz: int | None) -> object | None:
        """What the switch should be told now that the radio transmits on ``hz``; None: nothing."""
        raise NotImplementedError

    # Below: what makes the switch switch. The manager has just checked that the radio does not transmit.

    async def do(self, wish: object) -> None:
        """Carries out what ``look`` gave."""
        raise NotImplementedError

    async def select(self, antenna: int) -> None:
        """Puts this radio's port on an antenna (0 = none), and returns once the switch has done so."""
        raise NotImplementedError

    async def automatic(self, on: bool) -> None:
        raise NotImplementedError

    async def swap(self) -> None:
        """Changes the antennas of the two ports over."""
        raise NotImplementedError

    async def send(self, change: Change) -> None:
        raise NotImplementedError

    # The settings in the switch.

    async def config(self) -> dict:
        """Reads them, per part."""
        raise NotImplementedError

    def changes(self, part: str, now: dict, values: object) -> list[Change]:
        """What to send to get from ``now`` (of ``config``) to what was typed."""
        raise NotImplementedError

    def written(self, part: str) -> None:
        """Settings were changed: read again what depends on them."""
