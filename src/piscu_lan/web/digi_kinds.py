"""What is new about a station that was decoded, for the colours of the FT8 page: WSJT-X's kinds, with its colours.

A message can be of several kinds; the page paints it as the first one in the operator's list that is switched on.
"""

from __future__ import annotations

import re

from . import dxcc

#: Kind, on or off, background and text, in order of importance.
COLOURS = (
    ("me", True, "#ff6666", "#000000"), ("cont", False, "#ff0080", "#000000"), ("cont_band", False, "#ff99c2", "#000000"),
    ("cqz", False, "#ffbf00", "#000000"), ("cqz_band", False, "#ffe499", "#000000"), ("ituz", False, "#a6ff00", "#000000"),
    ("ituz_band", False, "#ddff99", "#000000"), ("dxcc", True, "#ff00ff", "#000000"), ("dxcc_band", True, "#ffaaff", "#000000"),
    ("grid", False, "#ff8000", "#000000"), ("grid_band", False, "#ffcc99", "#000000"), ("call", True, "#00ffff", "#000000"),
    ("call_band", True, "#99ffff", "#000000"), ("cq", True, "#66ff66", "#000000"), ("tx", True, "#ffff00", "#000000"),
)  # fmt: skip


def colours(wanted: object) -> list[list]:
    """The operator's list when it is right, else the first one."""
    try:
        ours = [[str(kind), bool(on), str(back), str(text)] for kind, on, back, text in wanted]
    except (TypeError, ValueError):
        ours = []
    right = sorted(c[0] for c in ours) == sorted(c[0] for c in COLOURS)
    if right and all(re.fullmatch(r"#[0-9a-f]{6}", c) for one in ours for c in one[2:]):
        return ours
    return [list(c) for c in COLOURS]


class Worked:
    """What is in the logbook, from (callsign, band, locator, DXCC number)."""

    def __init__(self, qsos: list[tuple[str, str, str, str]], countries: dxcc.Countries | None) -> None:
        self._countries = countries
        self._seen: set[tuple[str, ...]] = set()
        self._places: dict[str, dict[str, str]] = {}
        for call, band, locator, number in qsos:
            place = self._place(call)
            if number.strip().lstrip("0"):  # what the logbook says itself goes first
                place = place | {"dxcc": number.strip().lstrip("0")}
            for kind, value in {**place, "call": call, "grid": locator[:4]}.items():
                if value:
                    self._seen |= {(kind, value), (kind, value, band)}

    def _place(self, call: str) -> dict[str, str]:
        if call not in self._places:
            if len(self._places) > 50_000:
                self._places.clear()
            self._places[call] = self._countries.place(call) if self._countries else {}
        return self._places[call]

    def new(self, call: str, band: str, locator: str) -> list[str]:
        """The kinds for a station heard on a band."""
        kinds = []
        for kind, value in {**self._place(call), "call": call, "grid": locator[:4]}.items():
            if value and (kind, value) not in self._seen:
                kinds.append(kind)
            if value and band and (kind, value, band) not in self._seen:
                kinds.append(kind + "_band")
        return kinds
