"""The 4O3A Antenna Genius: two radio ports, 8 antennas.

What is sent is what Station Manager sends, which works with a real one: source=MANUAL, and then the antenna as rxant and txant
together. So here PiSCU-LAN chooses, as Station Manager does: the first antenna with the band in rx, and the failsafe.
Not known from a real one here: whether "sub port all" tells how the ports are now. So that is asked too.
"""

from __future__ import annotations

from .ag import AgSwitch, mhz, whole, wire, yes
from .base import PORTS, Change, PluginError

INBAND = ("none", "port A", "port B")


class AntennaGenius(AgSwitch):
    key = "genius"
    title = "Antenna Genius"
    about = "The antenna switch of 4O3A, on your network."
    mark = "AG"
    parts = ("basic", "bands", "antennas")
    last_band = 15
    masks = (("rx", "RX"), ("tx", "TX"), ("inband", "INH"))

    async def _read_ports(self) -> None:
        for port in (1, 2):
            _, lines = await self._command(f"port get {port}")
            for text in lines:
                self._status(text)

    def _begin(self) -> None:
        self._settled: tuple[int, int] | None = None  # the frequency and antenna that were last right
        self._manual = False  # the switch was put on MANUAL

    def refused(self, code: str) -> str:
        if code.upper() == "FF":
            return "it asks for a password" if not self.settings.password else "it refuses the password"
        return super().refused(code)

    # ------------------------------------------------------------- operation

    def look(self, hz: int | None) -> int | None:
        s, now, other = self.settings, self.selected[self.port], self.selected[3 - self.port]
        self.auto, self.failsafe, self.state = s.auto, False, "ok"
        if not hz:
            self.state, self.says = "", "Waiting for the frequency of the radio."
            return None
        band = self.band(hz)
        if band is None:
            self.state, self.says = "oob", f"{mhz(hz)} is in no band of the switch."
        else:
            self.says = f"The radio is on {mhz(hz)} ({self.bands[band].name})."
        if not self.auto:
            self.says += " MANUAL: the antenna does not follow the radio."
            return None
        target = 0
        if band is not None:
            target = next((a for a, row in self.antenna_rows.items() if row["rx"] >> band & 1), 0)
            if not target:
                self.state = "noant"
                self.says += f" The switch has no antenna for {self.bands[band].name}."
            elif target == other:
                self.state = "busy"
                self.says += f" {self.antennas[target]} is in use on port {PORTS[3 - self.port]}: waiting until it is free."
                target = 0
        if self.state == "busy" or (self.state == "oob" and s.failsafe_oob):
            spare = s.failsafe_antenna
            if s.failsafe and spare in self.antennas and spare != other:
                target = spare
                self.failsafe = now == spare
        if not target:
            self.says += " The antenna stays as it is."
        elif now == target:
            self._settled = (hz, target)
        elif self._settled == (hz, target):
            self.says += " Another program chose this antenna; the next change of frequency puts it right."
        else:
            return target
        return None

    async def do(self, wish: object) -> None:
        await self.select(wish)

    async def automatic(self, on: bool) -> None:
        """The manager keeps this in our settings; look() does the rest."""

    async def select(self, antenna: int) -> None:
        self._free(antenna)
        if not self._manual or self.said[self.port].auto:
            await self._ask(f"port set {self.port} source=MANUAL")
            self._manual = True
        await self._ask(f"port set {self.port} rxant={antenna} txant={antenna}")
        await self._taken(antenna)

    # -------------------------------------------------------------- settings

    async def config(self) -> dict:
        found = await super().config()
        conf = found.pop("conf")
        inband = conf.get("inband_port", "")
        found["basic"] = {"name": conf.get("name", "").replace("_", " "), "inband_port": int(inband) if inband in ("0", "1", "2") else 0,
                          "bandcheck": conf.get("bandcheck") == "1"}  # fmt: skip
        return found

    def _antenna_more(self, row: dict) -> str:
        return f" hotkey={row['hotkey']}"  # as it was: what it does is not known here

    def changes(self, part: str, now: dict, values: object) -> list[Change]:
        if part != "basic":
            return super().changes(part, now, values)
        if not isinstance(values, dict):
            raise PluginError("there is no such setting")
        old, out = now[part], []
        if str(values.get("name") or "").strip() != old["name"]:
            name = wire(values.get("name"), 30, "the name of the switch")
            out.append(Change(f"conf set name={name}", f"Name: {name.replace('_', ' ')}"))
        if (port := whole(values.get("inband_port"), 2, "the in-band port")) != old["inband_port"]:
            out.append(Change(f"conf set inband_port={port}", f"In-band port: {INBAND[port]}"))
        if (check := yes(values.get("bandcheck"), "band protection")) != old["bandcheck"]:
            out.append(Change(f"conf set bandcheck={int(check)}", f"Band protection {'on' if check else 'off'}"))
        return out
