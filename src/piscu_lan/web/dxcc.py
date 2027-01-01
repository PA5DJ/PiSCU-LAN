"""Which DXCC entity a callsign belongs to, from cty.dat (the "big" one of country-files.com, which Debian has in
the package hamradio-files; the installer puts it with the FT8 decoder).

An entity there is a line "name: CQ: ITU: continent: lat: long: time: prefix:", and then its prefixes with commas
between them and ";" at the end; "=" in front of one makes it a whole callsign. What stands behind one, as (14) or
[28], is a zone that differs. An entity with "*" counts for some contests and not for DXCC. The number of an entity
is in cty.csv, by the same prefix.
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
    def __init__(self, text: str, numbers: str = "") -> None:
        #: What is known of a whole callsign or a prefix: the short name, and what a logbook wants to have.
        self._calls: dict[str, tuple[str, dict[str, str]]] = {}
        self._prefixes: dict[str, tuple[str, dict[str, str]]] = {}
        codes = {c[0].strip().upper(): c[2].strip() for c in (line.split(",") for line in numbers.splitlines()) if len(c) > 5}
        others = []
        for part in re.sub(r"<[^>]*>|\{[^}]*\}|~[^~]*~", "", text).split(";"):
            fields = part.split(":")
            if len(fields) != 9:
                continue
            name, main, members = fields[0].strip(), fields[7].strip(), [m.strip().upper() for m in fields[8].split(",")]
            about = {"country": name, "dxcc": codes.get(main.upper(), "").lstrip("0"), "cqz": fields[1].strip().lstrip("0"),
                     "ituz": fields[2].strip().lstrip("0"), "cont": fields[3].strip()}  # fmt: skip
            for old, new in SHORT:
                name = name.replace(old, new)
            if main.startswith("*"):
                others.append((main[1:].partition("/")[0].upper(), about, members))
            else:
                self._add(name, about, members)
        for main, about, members in others:  # Sicily is Italy
            if name := self._by_prefix(main)[0]:
                self._add(name, about, members)

    def _add(self, name: str, about: dict[str, str], members: list[str]) -> None:
        for member in members:
            call = re.sub(r"\([^)]*\)|\[[^]]*\]", "", member)
            zones = {"cqz": re.search(r"\((\d+)\)", member), "ituz": re.search(r"\[(\d+)\]", member)}
            own = about | {zone: found[1].lstrip("0") for zone, found in zones.items() if found}
            if call.startswith("="):
                self._calls.setdefault(call[1:], (name, own))
            elif call:
                self._prefixes.setdefault(call, (name, own))

    def _by_prefix(self, call: str) -> tuple[str, dict[str, str]]:
        return next((self._prefixes[call[:n]] for n in range(len(call), 0, -1) if call[:n] in self._prefixes), ("", {}))

    def of(self, call: str) -> str:
        """The name, "" when it is not known."""
        return self._find(call)[0]

    def about(self, call: str) -> dict[str, str]:
        """{"country", "dxcc", "cqz", "ituz"} for a logbook, without what is not known."""
        return {k: v for k, v in self._find(call)[1].items() if v and k != "cont"}

    def place(self, call: str) -> dict[str, str]:
        """{"dxcc", "cont", "cqz", "ituz"}: what a station can be new for. Without a number the entity goes by its name."""
        name, about = self._find(call)
        return {"dxcc": about["dxcc"] or name, "cont": about["cont"], "cqz": about["cqz"], "ituz": about["ituz"]} if about else {}

    def _find(self, call: str) -> tuple[str, dict[str, str]]:
        call = call.strip("<>").upper()
        if found := self._calls.get(call):
            return found
        parts = [p for p in call.split("/") if p]
        if NOWHERE & set(parts[1:]):
            return "", {}
        # DL1ABC/P and W1AW/4 stay where they are, HB0/DL1ABC and DL1ABC/HB0 do not.
        parts = parts[:1] + [p for p in parts[1:] if len(p) > 1 and not p.isdigit() and p not in NOT_A_PLACE]
        if not parts:
            return "", {}
        place = min(parts, key=len)
        if found := self._calls.get(place):
            return found
        if place.startswith("KG4") and len(place) not in (3, 5):  # Guantanamo has two letters behind it
            return self._by_prefix("K")
        return self._by_prefix(place)


def load(path: Path) -> Countries | None:
    try:
        text = path.read_text("utf-8", "replace")
    except OSError:
        return None
    numbers = path.with_suffix(".csv")
    return Countries(text, numbers.read_text("utf-8", "replace") if numbers.is_file() else "")
