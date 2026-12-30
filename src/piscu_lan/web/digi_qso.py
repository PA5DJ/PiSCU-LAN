"""The messages of an FT8 or FT4 QSO, and which one comes next. Pure logic: no clock, no sound.

The six standard messages are WSJT-X's:
1 "DX ME JO22"   2 "DX ME -12"   3 "DX ME R-12"   4 "DX ME RR73"   5 "DX ME 73"   6 "CQ ME JO22"
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: A callsign that fits a standard message; others go between < > (sent as a code of 22 bits).
STANDARD = re.compile(r"([A-Z]{1,2}|[A-Z][0-9]|[0-9][A-Z])[0-9][A-Z]{1,3}(/[PR])?")
CALL = re.compile(r"(?=.*[A-Z])(?=.*[0-9])[A-Z0-9]{1,8}(/[A-Z0-9]{1,8}){0,2}")
GRID = re.compile(r"[A-R]{2}[0-9]{2}")
#: What the protocol can send in a free text of at most 13.
FREE = re.compile(r"[A-Z0-9 +\-./?]{1,13}")
CQ_WHO = re.compile(r"[A-Z]{1,4}|[0-9]{3}")
CQ, GRID_, REPORT, ROGER, RRR, BYE = 6, 1, 2, 3, 4, 5


@dataclass(frozen=True, slots=True)
class Heard:
    """A decoded message taken apart. ``step``: which of the six it is, 0 for something else."""

    de: str
    to: str = ""  # "" for a CQ
    step: int = 0
    grid: str = ""
    report: str = ""


def take_apart(text: str) -> Heard | None:
    """None without a callsign that sent it."""
    words = [w.strip("<>") for w in text.split()]
    grid = words[-1] if words and GRID.fullmatch(words[-1]) and words[-1] != "RR73" else ""
    if words[:1] == ["CQ"]:
        calls = [w for w in words[1:3] if CALL.fullmatch(w) and w != grid]
        return Heard(calls[-1], "", CQ, grid) if calls else None
    if len(words) < 2 or not (CALL.fullmatch(words[0]) or words[0] == "...") or not CALL.fullmatch(words[1]) or words[1] == grid:
        return None
    to, de, rest = words[0], words[1], " ".join(words[2:])
    if rest == "" or rest == grid:
        return Heard(de, to, GRID_, grid)
    if match := re.fullmatch(r"(R?)([+-][0-9]{2})", rest):
        return Heard(de, to, ROGER if match[1] else REPORT, "", match[2])
    return Heard(de, to, {"RRR": RRR, "RR73": RRR, "73": BYE}.get(rest, 0), grid)


def report_of(snr: int) -> str:
    return f"{max(-50, min(49, snr)):+03d}"


class Qso:
    """The QSO being made: with whom, the reports, and the message to send next (``step``)."""

    def __init__(self) -> None:
        self.me = ""
        self.grid = ""
        self.cq = ""  # "" or whom the CQ is for: "DX", "EU" ...
        self.free = ""  # sent instead of message 5 when it is filled in
        self.own: dict[int, str] = {}  # what the operator made of the messages; of this QSO, the CQ stays
        self.clear()

    def clear(self) -> None:
        self.dx = self.dx_grid = self.received = ""
        self.sent = "-10"
        self.step = CQ
        self.started = 0.0  # when the first message of this QSO was sent or heard
        self.waiting = False  # our last message was sent: silent, unless the other repeats
        self.logged = False
        self.standard(1, 2, 3, 4, 5)

    def standard(self, *steps: int) -> None:
        """Drop the operator's own text of these messages."""
        for step in steps:
            self.own.pop(step, None)

    def write(self, step: int, text: str) -> None:
        """The operator's own text for a message, "" for the standard one again. Another report in it counts for the log too."""
        heard = take_apart(text)
        if step in (REPORT, ROGER) and heard and heard.report and (heard.to, heard.de) == (self.dx, self.me):
            self.sent = heard.report
        self.standard(step)
        if text and text != self.messages()[step]:
            self.own[step] = text

    def messages(self) -> dict[int, str]:
        """The six; "" for those that need a DX call."""
        return self._standard() | self.own

    def _standard(self) -> dict[int, str]:
        me, dx = self.me, self.dx
        mine, his = bool(STANDARD.fullmatch(me)), bool(STANDARD.fullmatch(dx))
        cq = " ".join(w for w in ("CQ", self.cq, me, self.grid[:4] if mine else "") if w) if me else ""
        if not dx or not me:
            return {1: "", 2: "", 3: "", 4: "", 5: self.free, 6: cq}
        to = dx if his else f"<{dx}>"
        # A callsign that is not standard is sent in full at the start and at the end.
        open_ = f"{to} {me} {self.grid[:4]}".rstrip() if mine and his else f"{to} {me}" if mine else f"<{dx}> {me}"
        middle = f"{to} {me}" if mine else f"{dx} <{me}>"
        end = f"{to} {me}" if mine else f"<{dx}> {me}"
        return {1: open_, 2: f"{middle} {self.sent}", 3: f"{middle} R{self.sent}", 4: f"{end} RR73",
                5: self.free or f"{end} 73", 6: cq}  # fmt: skip

    def next(self) -> str:
        return "" if self.waiting else self.messages()[self.step]

    def answer(self, heard: Heard, snr: int, now: float) -> None:
        """The operator (or "call first") picks a station: the message that fits what it sent."""
        if heard.de != self.dx or self.logged and heard.step in (CQ, GRID_):
            grid = heard.grid
            self.clear()
            self.dx, self.dx_grid, self.started = heard.de, grid, now
        self.sent = report_of(snr)
        self.standard(REPORT, ROGER)
        self.step = GRID_
        if heard.to == self.me:
            self._reply(heard)
        self.dx_grid = heard.grid or self.dx_grid
        self.waiting = False

    def _reply(self, heard: Heard) -> None:
        if heard.report:
            self.received = heard.report
        if heard.step in (GRID_, REPORT, ROGER):
            self.step = {GRID_: REPORT, REPORT: ROGER, ROGER: RRR}[heard.step]
        elif heard.step == RRR:
            self.step = BYE
        self.waiting = False

    def close(self) -> None:
        """Our RR73 or 73 was sent: CQ is the next message, but after RR73 it stays silent for a while, because the
        other repeats its report when it did not hear ours."""
        self.waiting = self.step == RRR
        self.step = CQ

    def heard(self, heard: Heard, snr: int, now: float, call_first: bool) -> bool:
        """A message came in while we work this QSO. Returns whether it changed something."""
        if heard.to != self.me or not self.me:
            return False
        if self.step == CQ and heard.de == self.dx and (self.logged or self.waiting):
            if heard.step == BYE and self.waiting:
                self.waiting = False
                return True
            if heard.step == ROGER or heard.step == RRR and self.waiting:
                self._reply(heard)
                return True
            if self.waiting:
                return False
        if self.waiting and self.step == CQ:
            return False
        if self.dx == "" or self.step == CQ:
            if self.step == CQ and call_first and heard.step in (GRID_, REPORT):
                self.answer(heard, snr, now)
                return True
            return False
        if heard.de != self.dx:
            return False
        if heard.step == BYE:
            return False
        if heard.step == 0 or heard.step == GRID_ and self.step > REPORT:
            return False
        if heard.step == GRID_:
            self.dx_grid = heard.grid or self.dx_grid
        before = (self.step, self.waiting, self.received)
        self._reply(heard)
        return before != (self.step, self.waiting, self.received)

    @property
    def complete(self) -> bool:
        """Both reports are across and our last message is due: time to log."""
        return bool(self.dx and self.received and self.step in (RRR, BYE))
