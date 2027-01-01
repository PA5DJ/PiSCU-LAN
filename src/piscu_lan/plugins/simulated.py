"""A switch that does not exist, to try the plugins without one."""

from __future__ import annotations

import asyncio

from .base import Plugin

#: As long as relays and the network take, roughly (s).
SWITCH_TIME = 0.3


class SimulatedSwitch(Plugin):
    key = "simulated"
    title = "Simulated antenna switch"
    about = "To try the Antenna panel without a switch. It switches nothing."

    async def run(self) -> None:
        self.antennas = {1: "Dipole 80/40", 2: "Beam 20/15/10", 3: "Vertical", 4: "Beam 6", 5: "Beverage", 6: "Dummy load"}
        # The other radio has one, so there is one that cannot be chosen.
        self.selected = {self.port: 1, 3 - self.port: 3}
        self.note = ""
        self.connected = True
        await asyncio.Event().wait()

    async def select(self, antenna: int) -> None:
        await asyncio.sleep(SWITCH_TIME)
        self.selected[self.port] = antenna
