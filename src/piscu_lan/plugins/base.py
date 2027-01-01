"""What a plugin for an antenna switch is.

A plugin gets the number of its port and nothing else: no radio, no PTT, no logins. It gives data, which the
page draws. It runs on the program's event loop, so it must never block: 10 s without a sign of life
and systemd restarts everything.
"""

from __future__ import annotations

#: The two radio ports of a switch.
PORTS = {1: "A", 2: "B"}


class PluginError(Exception):
    """What cannot be done; the text is for the operator."""


class Plugin:
    key = ""
    title = ""
    about = ""

    def __init__(self, port: int) -> None:
        self.port = port  # of this radio: 1 = A, 2 = B
        self.connected = False
        self.antennas: dict[int, str] = {}  # number: name
        self.selected: dict[int, int] = {}  # port: antenna, 0 = none

    async def run(self) -> None:
        """Connects, sets ``connected`` and keeps the state up to date. Ends or raises when the connection
        is lost; it is then started again after a while."""
        raise NotImplementedError

    async def select(self, antenna: int) -> None:
        """Puts this radio's port on an antenna, and returns once the switch has done so.
        The manager has checked that it is free and that the radio does not transmit."""
        raise NotImplementedError
