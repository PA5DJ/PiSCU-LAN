"""The PA5DJ Antenna Meister (firmware 2.4): two radio ports, 8 antennas, or 16 with a second one as slave.

What its firmware does that matters here:

* source= and rxant= in one command: only source= is looked at, so they go one after the other.
* An antenna that the other port has is refused with 20, and from then on the Meister blocks the PTT output of the port that asked,
  until that port gets another antenna. The manager checks it first, so this takes two switching at the same moment.
* 21: it sees PTT on that port. It only does when the radio's PTT line goes through it.
* The status of both ports comes before the answer, and the answer after the relays have switched.
"""

from __future__ import annotations

from .ag import AgSwitch, is_zero
from .base import PORTS, PluginError


class AntennaMeister(AgSwitch):
    key = "meister"
    title = "Antenna Meister"
    about = "The antenna switch of PA5DJ, on your network."
    mark = "AM"

    def _says(self, said: dict[str, str]) -> str:
        return "The Meister blocks PTT on this port until it gets another antenna." if said.get("inhibit") == "1" else ""

    def refused(self, code: str) -> str:
        if code == "1":
            return "it asks for a password" if not self.settings.password else "it refuses the password"
        return super().refused(code)

    async def select(self, antenna: int) -> None:
        await self._manual_first()
        code, _ = await self._command(f"port set {self.port} rxant={antenna}")
        if code == "20":
            raise PluginError(f"{self.antennas[antenna]} was just taken on port {PORTS[3 - self.port]}")
        if code == "21":
            raise PluginError("the antenna switch says that the radio transmits")
        if not is_zero(code):
            raise PluginError(self.refused(code))
        await self._taken(antenna)
