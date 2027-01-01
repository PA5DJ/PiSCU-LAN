"""The 4O3A Antenna Genius: two radio ports, 8 antennas.

What is sent is what Station Manager sends, which works with a real one: source=MANUAL, and then the antenna as
rxant and txant together. Not known from a real one here: whether "sub port all" tells how the ports are now. So that is asked too.
"""

from __future__ import annotations

from .ag import AgSwitch


class AntennaGenius(AgSwitch):
    key = "genius"
    title = "Antenna Genius"
    about = "The antenna switch of 4O3A, on your network."
    mark = "AG"

    async def _read_ports(self) -> None:
        for port in (1, 2):
            _, lines = await self._command(f"port get {port}")
            for text in lines:
                self._status(text)

    def refused(self, code: str) -> str:
        if code.upper() == "FF":
            return "it asks for a password" if not self.settings.password else "it refuses the password"
        return super().refused(code)

    async def select(self, antenna: int) -> None:
        await self._manual_first()
        await self._ask(f"port set {self.port} rxant={antenna} txant={antenna}")
        await self._taken(antenna)
