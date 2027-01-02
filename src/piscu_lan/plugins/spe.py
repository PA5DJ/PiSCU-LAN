"""The protocol of SPE's Expert amplifiers 1.3K-FA, 1.5K-FA and 2K-FA, from SPE's Application Programmer's Guide rev. 1.1.

To the amplifier: 55 55 55, the number of bytes, the bytes, their sum modulo 256. Each key of the front panel is one byte. Back comes
AA AA AA with the same, for the key it took; or the status: 67 characters, a sum of two bytes, CR and LF. The guide has no 1.5K-FA: what is
here about that one comes from others. The older 1K-FA speaks something else.

The display is not in the guide; this is what a 1.3K-FA answered to 80 (tests/data/spe-13k-standby.jsonl). One question gives one display:
AA AA AA, the length in two bytes, low one first, both again inverted, 362 bytes, and their sum in two bytes, low one first. In the 362: two
bytes, the second with the lamps (only SET is known: its bit is 0 while it is on), 8 lines of 40 characters, and 40 bytes, one per column, that say which lines are
inverted there. A character is ASCII less 32; from 96 on they are pieces of lines and of the logo.
"""

from __future__ import annotations

import contextlib
import os
import time
from dataclasses import dataclass

KEYS = {name: code for code, name in enumerate(
    ("input", "band-", "band+", "antenna", "l-", "l+", "c-", "c+", "tune", "off", "power", "display", "operate", "cat", "left", "right", "set"), 1)}  # fmt: skip
LIGHT_ON, LIGHT_OFF, DISPLAY, STATUS = 0x82, 0x83, 0x80, 0x90
BANDS = ("160m", "80m", "60m", "40m", "30m", "20m", "17m", "15m", "12m", "10m", "6m", "4m")
LEVELS = {"L": "LOW", "M": "MID", "H": "HIGH"}
TUNERS = {"t": "tunable antenna", "b": "bypassed", "a": "on"}
WARNINGS = {
    "M": "Alarm of the amplifier", "A": "No antenna selected", "S": "SWR of the antenna", "B": "No valid band", "P": "Power limit exceeded",
    "O": "Overheating", "Y": "Tuner not available", "W": "Tuning without power", "K": "Tuner bypassed", "R": "Power switch held by remote",
    "T": "Combiner overheating", "C": "Combiner fault",
}  # fmt: skip
ALARMS = {"S": "SWR exceeds the limits", "A": "Amplifier protection", "D": "Input overdriven", "H": "Excess overheating", "C": "Combiner fault"}
FIELDS = 19
#: The status is this long in the guide. Another firmware may have another length: the sum says whether it is one.
STATUS_LENGTH = 67
LINES, COLUMNS = 8, 40
#: The pieces of lines, arrows and signs: 8 rows of 6 dots, two hex digits a row, the left dot the highest bit. Read from pictures of SPE's own
#: program next to the same displays (menus only: those of the logo and of the lines of the main display are not here).
GLYPHS = {
    0x80: "00121212121d1010",
    0x8D: "000000003f000000",
    0x8E: "000000003f040404",
    0x8F: "0404040404040404",
    0x92: "0202000704070000",
    0x93: "1200003f003f0000",
    0x94: "1010003808380000",
    0x96: "1207053d053d0507",
    0x97: "0207050505050507",
    0x99: "040c1425140c0400",
    0x9A: "0814223f00000000",
    0x9B: "0000003f110a0400",
    0x9C: "080c0a290a0c0800",
    0x9D: "040c1424140c0400",
    0x9E: "080c0a090a0c0800",
    0xAA: "0c0c000000000000",
    0xAE: "0000011214181000",
}
DISPLAY_LENGTH = 2 + LINES * COLUMNS + COLUMNS


@dataclass(frozen=True)
class Model:
    name: str
    watts: int
    antennas: int
    bands: int  # so many of BANDS
    banks: bool  # memory banks A and B
    heats: int  # temperatures


MODELS = {
    "13K": Model("Expert 1.3K-FA", 1300, 4, 12, True, 1),
    "15K": Model("Expert 1.5K-FA", 1500, 4, 12, True, 1),
    "20K": Model("Expert 2K-FA", 2000, 6, 11, False, 3),
}


@dataclass(frozen=True)
class Status:
    id: str
    operate: bool
    transmitting: bool
    bank: str  # "" without banks
    input: int
    band: str  # "" when it is not one we know
    antenna: int  # 0 is none
    tuner: str  # of TUNERS, or ""
    rx_antenna: int  # 0 is none
    level: str  # of LEVELS
    watts: int
    swr: float  # before the tuner; 0 while it receives
    swr_antenna: float
    volts: float
    amps: float
    heats: tuple[int, ...]  # degrees, C or F as it is set in the amplifier
    warning: str  # the letter, or ""
    alarm: str

    @property
    def model(self) -> Model | None:
        return MODELS.get(self.id)


@dataclass(frozen=True)
class Display:
    head: bytes
    cells: bytes  # LINES * COLUMNS
    columns: bytes  # per column, which lines are inverted

    @property
    def setting(self) -> bool:
        """The lamp SET: it is in its menus."""
        return not self.head[1] & 0x20

    def inverted(self, line: int, column: int) -> bool:
        return bool(self.columns[column] >> line & 1)

    def line(self, n: int) -> str:
        """As text; what is no character is a space."""
        return "".join(chr(c + 32) if c < 0x5F else " " for c in self.cells[n * COLUMNS:(n + 1) * COLUMNS])


def packet(code: int) -> bytes:
    return bytes((0x55, 0x55, 0x55, 1, code, code))


def status(text: str) -> Status | None:
    """The status in these characters; None when they are not one."""
    f = [one.strip() for one in text.strip(",").split(",")]
    if len(f) != FIELDS or not f[0]:
        return None
    try:
        if f[1] not in ("S", "O") or f[2] not in ("R", "T"):
            return None
        band, model = int(f[5]), MODELS.get(f[0])
        return Status(
            id=f[0], operate=f[1] == "O", transmitting=f[2] == "T", bank=f[3] if f[3] in ("A", "B") else "", input=int(f[4]),
            band=BANDS[band] if 0 <= band < (model.bands if model else len(BANDS)) else "",
            antenna=int(f[6][0]), tuner=f[6][1:] if f[6][1:] in TUNERS else "", rx_antenna=int(f[7][0]), level=f[8], watts=int(f[9]),
            swr=float(f[10]), swr_antenna=float(f[11]), volts=float(f[12]), amps=float(f[13]),
            heats=tuple(int(t) for t in f[14:17])[:model.heats if model else 3],
            warning="" if f[17] == "N" else f[17], alarm="" if f[18] == "N" else f[18],
        )  # fmt: skip
    except (IndexError, ValueError):
        return None


class Reader:
    """Takes what comes from the port, in pieces of any size, and gives the keys it took (int), each Status and each Display."""

    def __init__(self) -> None:
        self._rest = b""

    def take(self, data: bytes) -> list[int | Status | Display]:
        self._rest += data
        out: list[int | Status | Display] = []
        while True:
            at = self._rest.find(b"\xaa\xaa\xaa")
            if at < 0:
                self._rest = self._rest[-2:]
                return out
            self._rest = self._rest[at:]
            while self._rest[3:4] == b"\xaa":  # one AA more: the packet begins later
                self._rest = self._rest[1:]
            if len(self._rest) < 4:
                return out
            if self._rest[3] == DISPLAY_LENGTH % 256:
                if len(self._rest) < 7:
                    return out
                if self._rest[3:7] == bytes((DISPLAY_LENGTH % 256, DISPLAY_LENGTH // 256, 255 - DISPLAY_LENGTH % 256, 255 - DISPLAY_LENGTH // 256)):
                    end = 7 + DISPLAY_LENGTH + 2
                    if len(self._rest) < end:
                        return out
                    body = self._rest[7:end - 2]
                    if self._rest[end - 2:end] == bytes((sum(body) % 256, sum(body) // 256)):
                        out.append(Display(body[:2], body[2:2 + LINES * COLUMNS], body[2 + LINES * COLUMNS:]))
                        self._rest = self._rest[end:]
                    else:
                        self._rest = self._rest[1:]
                    continue
            count = self._rest[3]
            end = 4 + count + (1 if count == 1 else 2)
            if len(self._rest) < end:
                return out
            body, total = self._rest[4:4 + count], sum(self._rest[4:4 + count])
            if count == 1 and self._rest[5] == body[0]:
                out.append(body[0])
            elif count > 1 and self._rest[end - 2:end] == bytes((total % 256, total // 256)):
                if (now := status(body.decode("ascii", "replace"))) is not None:
                    out.append(now)
            else:
                self._rest = self._rest[1:]  # no packet, or a damaged one: look further
                continue
            self._rest = self._rest[end:]


def _open(device: str, baud: int) -> object:
    import serial

    port = serial.Serial(None, baud, timeout=0.05, write_timeout=1.0, **({"exclusive": True} if os.name == "posix" else {}))
    port.dtr = port.rts = False  # before it opens: RTS high for a second switches the amplifier on
    port.port = device
    port.open()
    return port


class Port:
    """The serial port. Blocks, and one thread at a time."""

    def __init__(self, device: str, baud: int) -> None:
        self._serial = _open(device, baud)

    def ask(self, code: int, kind: type, wait: float) -> int | Status | Display | None:
        """What it answers to this code: the first of this kind within ``wait`` seconds."""
        self._serial.read(self._serial.in_waiting)  # an answer that came too late
        self._serial.write(packet(code))
        reader, until = Reader(), time.monotonic() + wait
        while time.monotonic() < until:
            for one in reader.take(self._serial.read(max(1, self._serial.in_waiting))):
                if isinstance(one, kind):
                    return one
        return None

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._serial.close()
