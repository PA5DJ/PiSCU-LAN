"""The PA5DJ Antenna Meister (firmware 2.4): two radio ports, 8 antennas, or 16 with a second one as slave.

What its firmware does that matters here:

* source= and rxant= in one command: only source= is looked at, so they go one after the other.
* An antenna that the other port has is refused with 20, and from then on the Meister blocks the PTT output of the port that asked,
  until that port gets another antenna. The manager checks it first, so this takes two choosing at the same moment.
* 21: it sees PTT on that port. It only does when the radio's PTT line goes through it.
* The status of both ports comes before the answer, and the answer after the relays have switched.
"""

from __future__ import annotations

from .ag import AgSwitch, is_zero
from .base import PORTS, PluginError, Settings


class AntennaMeister(AgSwitch):
    key = "meister"
    title = "Antenna Meister"
    about = "The antenna switch of PA5DJ, on your network."
    mark = "AM"

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self._auto: dict[int, bool] = {}

    def _port(self, port: int, said: dict[str, str]) -> None:
        self._auto[port] = said.get("source") == "AUTO"
        if port == self.port:
            self.note = ("AUTO" if self._auto[port] else "MANUAL") + (
                ", failsafe antenna" if said.get("failsafe") == "1" else "") + (
                ", the switch blocks PTT: choose a free antenna" if said.get("inhibit") == "1" else "")  # fmt: skip

    def refused(self, code: str) -> str:
        if code == "1":
            return "it asks for a password" if not self.settings.password else "it refuses the password"
        return super().refused(code)

    async def select(self, antenna: int) -> None:
        if self._auto.get(self.port, True):  # only then: the Meister writes it to its memory each time
            await self._ask(f"port set {self.port} source=MANUAL")
        code, _ = await self._command(f"port set {self.port} rxant={antenna}")
        if code == "20":
            raise PluginError(f"{self.antennas[antenna]} was just taken on port {PORTS[3 - self.port]}. The switch blocks PTT now: choose a free antenna")
        if code == "21":
            raise PluginError("the antenna switch says that the radio transmits")
        if not is_zero(code):
            raise PluginError(self.refused(code))
        if self.selected.get(self.port) != antenna:
            raise PluginError("the antenna switch did not take the antenna")
