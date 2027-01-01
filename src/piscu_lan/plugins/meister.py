"""The PA5DJ Antenna Meister (firmware 2.4): two radio ports, 8 antennas, or 16 with a second one as slave.

In AUTOMATIC the Meister chooses, as with Station Manager: it is only told the frequency, when the band changes. It takes the
first antenna that has the band in tx, and does the failsafe itself. So in AUTOMATIC it also switches by itself when the other port
gives an antenna free; it waits for the end of a transmission only when the radio's PTT line goes through it.

What its firmware does that matters here:

* source= and freq= or rxant= in one command: only source= is looked at, so they go one after the other.
* In MANUAL a frequency is only kept, for when it goes to AUTO.
* An antenna that the other port has is refused with 20, and from then on the Meister blocks the PTT output of the port that asked,
  until that port gets another antenna. So that is checked first; 20 then takes two switching at the same moment.
* 21: it sees PTT on that port.
* The status of both ports comes before the answer, except for source=: then after it.
* conf set name= takes the rest of the line.
"""

from __future__ import annotations

from .ag import AgSwitch, fields, is_zero, mhz, whole, wire, yes
from .base import PORTS, Change, PluginError

#: The failsafe in the switch: what it says, and what to call it.
FAILSAFE = (("enabled", "Failsafe"), ("busy", "when the antenna is busy"), ("oob", "out of band"), ("noant", "no antenna for the band"))
FAILSAFE_ANTENNAS = (("primary", "first antenna"), ("secondary", "second antenna"))


class AntennaMeister(AgSwitch):
    key = "meister"
    title = "Antenna Meister"
    about = "The antenna switch of PA5DJ, on your network."
    mark = "AM"
    parts = ("basic", "bands", "antennas", "stack", "failsafe")
    can_swap = True
    keeps_auto = True
    mask_digits = 8
    _hz = 0

    def _begin(self) -> None:
        self._band: int | None = None  # the band it was told, 0 = outside all

    def refused(self, code: str) -> str:
        if code == "1":
            return "it asks for a password" if not self.settings.password else "it refuses the password"
        if code == "21":
            return "the antenna switch says that the radio transmits"
        return super().refused(code)

    # ------------------------------------------------------------- operation

    def look(self, hz: int | None) -> int | None:
        said = self.said[self.port]
        self.auto = said.auto
        self.failsafe = said.state.startswith("failsafe")
        self.state = said.state.removeprefix("failsafe").strip("_") or "ok"
        self.note = "The Meister blocks PTT on this port until it gets another antenna." if said.blocked else ""
        self._hz = hz or 0
        if not hz:
            self.says = "Waiting for the frequency of the radio."
        else:
            band = self.band(hz)
            self.says = f"The radio is on {mhz(hz)} ({self.bands[band].name})." if band else f"{mhz(hz)} is in no band of the switch."
        if not self.auto:
            self.says += " MANUAL: the antenna does not follow the radio."
            return None
        self.says += {"busy": " The antenna for it is in use on the other port.", "noant": " It has no antenna for this band."}.get(self.state, "")
        if not hz or self._band == (band or 0):
            return None
        return band or 0

    async def do(self, wish: object) -> None:
        await self._tell()

    async def _tell(self) -> None:
        hz = self._hz
        await self._ask(f"port set {self.port} freq={hz}")
        self._band = self.band(hz) or 0

    async def automatic(self, on: bool) -> None:
        if on and self._hz:
            await self._tell()  # first: else it goes to the antenna for the frequency it had before
        await self._ask(f"port set {self.port} source={'AUTO' if on else 'MANUAL'}")
        await self._until(lambda: self.said[self.port].auto == on, "the antenna switch did not do it")

    async def select(self, antenna: int) -> None:
        self._free(antenna)
        code, _ = await self._command(f"port set {self.port} rxant={antenna}")
        if code == "20":
            raise PluginError(f"{self.antennas[antenna]} was just taken on port {PORTS[3 - self.port]}")
        if not is_zero(code):
            raise PluginError(self.refused(code))
        await self._taken(antenna)

    async def swap(self) -> None:
        code, _ = await self._command("port swap")
        if code == "21":
            raise PluginError("the antenna switch says that a radio on one of its ports transmits")
        if not is_zero(code):
            raise PluginError(self.refused(code))

    # -------------------------------------------------------------- settings

    async def config(self) -> dict:
        found = await super().config()
        conf = found.pop("conf")
        found["basic"] = {"name": conf.get("name", "").replace("_", " ")}
        found["failsafe"] = {k: conf.get(f"failsafe_{k}") == "1" for k, _ in FAILSAFE} | {
            k: int(v) if (v := conf.get(f"failsafe_{k}", "")).isdecimal() else 0 for k, _ in FAILSAFE_ANTENNAS}  # fmt: skip
        stack = fields(" ".join(await self._ask("stack get")))
        found["stack"] = {"in_use": stack.get("in_use") == "1", "serial": stack.get("serial", "")}
        slaves = [fields(text) for text in await self._ask("stack list", many=True)]
        found["slaves"] = [{"serial": s["serial"], "name": s.get("name", "").replace("_", " ")[:40], "antennas": s.get("antennas", "")[:3],
                            "ports": s.get("ports", "")[:3]} for s in slaves if s.get("serial")]  # fmt: skip
        return found

    def _band_more(self, value: dict, n: int) -> dict[str, int]:
        return {"output": whole(value.get("output"), 8, f"the output of band {n}")}

    def changes(self, part: str, now: dict, values: object) -> list[Change]:
        if part in ("bands", "antennas"):
            return super().changes(part, now, values)
        if part not in self.parts or not isinstance(values, dict):
            raise PluginError("there is no such setting")
        old = now[part]
        if part == "basic":
            if str(values.get("name") or "").strip() == old["name"]:
                return []
            name = wire(values.get("name"), 30, "the name of the switch")
            return [Change(f"conf set name={name}", f"Name: {name.replace('_', ' ')}")]
        if part == "failsafe":
            new = {k: yes(values.get(k), what) for k, what in FAILSAFE} | {
                k: whole(values.get(k), max(self.antennas), f"the {what}") for k, what in FAILSAFE_ANTENNAS}  # fmt: skip
            if new == old:
                return []
            if new["enabled"] and not (new["primary"] or new["secondary"]):
                raise PluginError("choose an antenna for the failsafe")
            when = [what for k, what in FAILSAFE[1:] if new[k]]
            antennas = [f"{what}: {self.antennas[new[k]] if new[k] else 'none'}" for k, what in FAILSAFE_ANTENNAS]
            return [Change("conf set " + " ".join(f"failsafe_{k}={int(v)}" for k, v in new.items()),
                           f"Failsafe {'on' if new['enabled'] else 'off'}; {', '.join(when) or 'for nothing'}; {'; '.join(antennas)}")]  # fmt: skip
        in_use, serial = yes(values.get("in_use"), "the slave"), str(values.get("serial") or "")
        if in_use == old["in_use"] and (not in_use or serial == old["serial"]):
            return []
        if not in_use:
            return [Change("stack set in_use=0 serial= mode=0", "No slave: 8 antennas")]
        if serial not in [s["serial"] for s in now["slaves"]] + [old["serial"]] or not serial:
            raise PluginError("choose the slave, a second Antenna Meister on your network")
        return [Change(f"stack set in_use=1 serial={serial} mode=0", f"The Antenna Meister {serial} as slave, for antennas 9 to 16")]

    def written(self, part: str) -> None:
        super().written(part)
        if part == "stack" and self._writer is not None:
            self._writer.close()  # as Station Manager does: with a new connection it tells all its antennas
