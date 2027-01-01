"""What a plugin for an antenna switch is.

A plugin gets its own settings and nothing else: no radio, no PTT, no other logins. It tells what the switch
knows, and puts a port on an antenna; which one and when is up to the manager. It runs on the program's event
loop, so it must never block: 10 s without a sign of life and systemd restarts everything.
"""

from __future__ import annotations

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


@dataclass(frozen=True, slots=True)
class Band:
    name: str
    start: int  # Hz, both ends included
    stop: int


class Plugin:
    key = ""
    title = ""
    about = ""

    def __init__(self, settings: Settings) -> None:
        self.settings, self.port = settings, settings.port
        self.connected = False
        self.problem = ""  # why there is no connection, set by the manager
        self.status = ""  # what it does now, set by the manager
        self.note = ""  # what the switch itself has to say about this radio's port
        self.bands: dict[int, Band] = {}
        self.antennas: dict[int, str] = {}  # number: name
        self.receives: dict[int, int] = {}  # antenna: its bands, bit n = band n
        self.selected: dict[int, int] = {}  # port: antenna, 0 = none

    def band(self, hz: int) -> int | None:
        return next((n for n, b in self.bands.items() if b.start <= hz <= b.stop), None)

    def antenna(self, band: int) -> int:
        """The first antenna that is ticked for a band, as Station Manager does; 0 = none."""
        return next((a for a in self.antennas if self.receives.get(a, 0) >> band & 1), 0)

    async def run(self) -> None:
        """Connects, sets ``connected`` and keeps the state up to date. Ends or raises when the connection
        is lost; it is then started again after a while."""
        raise NotImplementedError

    @classmethod
    async def find(cls) -> list[dict]:
        """The switches of this kind on the network: {"host", "tcp", "name", "serial"}."""
        raise NotImplementedError

    async def select(self, antenna: int) -> None:
        """Puts this radio's port on an antenna, and returns once the switch has done so.
        The manager has checked that it is free and that the radio does not transmit."""
        raise NotImplementedError
