"""Which DXCC entity a callsign belongs to, from cty.dat (the "big" one of country-files.com, which Debian has in
the package hamradio-files; the installer puts it with the FT8 decoder).

An entity there is a line "name: CQ: ITU: continent: lat: long: time: prefix:", and then its prefixes with commas
between them and ";" at the end; "=" in front of one makes it a whole callsign. What stands behind one, as (14) or
[28], is a zone that differs. An entity with "*" counts for some contests and not for DXCC.
"""

from __future__ import annotations

import re
from pathlib import Path

#: Names as short as in WSJT-X.
SHORT = (
    ("United States", "U.S.A."), ("Fed. Rep. of ", ""), ("European ", "EU "), ("Asiatic ", "AS "), ("African ", "AF "),
    ("Islands", "Is."), ("Island", "Is."), ("North ", "N. "), ("South ", "S. "), ("East ", "E. "), ("West ", "W. "), ("Republic", "Rep."),
)  # fmt: skip
#: Behind a "/": not another country.
NOT_A_PLACE = {"QRP", "QRPP", "LH", "LGT", "LS", "PM", "JOTA"}
#: At sea or in the air: no country at all.
NOWHERE = {"MM", "AM"}


class Countries:
    def __init__(self, text: str) -> None:
        self._calls: dict[str, str] = {}
        self._prefixes: dict[str, str] = {}
        others = []
        for part in re.sub(r"\([^)]*\)|\[[^]]*\]|<[^>]*>|\{[^}]*\}|~[^~]*~", "", text).split(";"):
            fields = part.split(":")
            if len(fields) != 9:
                continue
            name, main, members = fields[0].strip(), fields[7].strip(), [m.strip().upper() for m in fields[8].split(",")]
            for old, new in SHORT:
                name = name.replace(old, new)
            if main.startswith("*"):
                others.append((main[1:].partition("/")[0].upper(), members))
            else:
                self._add(name, members)
        for main, members in others:  # Sicily is Italy
            if name := self._by_prefix(main):
                self._add(name, members)

    def _add(self, name: str, members: list[str]) -> None:
        for member in members:
            if member.startswith("="):
                self._calls.setdefault(member[1:], name)
            elif member:
                self._prefixes.setdefault(member, name)

    def _by_prefix(self, call: str) -> str:
        return next((self._prefixes[call[:n]] for n in range(len(call), 0, -1) if call[:n] in self._prefixes), "")

    def of(self, call: str) -> str:
        """The name, "" when it is not known."""
        call = call.strip("<>").upper()
        if name := self._calls.get(call):
            return name
        parts = [p for p in call.split("/") if p]
        if NOWHERE & set(parts[1:]):
            return ""
        # DL1ABC/P and W1AW/4 stay where they are, HB0/DL1ABC and DL1ABC/HB0 do not.
        parts = parts[:1] + [p for p in parts[1:] if len(p) > 1 and not p.isdigit() and p not in NOT_A_PLACE]
        if not parts:
            return ""
        place = min(parts, key=len)
        if name := self._calls.get(place):
            return name
        if place.startswith("KG4") and len(place) not in (3, 5):  # Guantanamo has two letters behind it
            return self._by_prefix("K")
        return self._by_prefix(place)


def load(path: Path) -> Countries | None:
    try:
        return Countries(path.read_text("utf-8", "replace"))
    except OSError:
        return None
