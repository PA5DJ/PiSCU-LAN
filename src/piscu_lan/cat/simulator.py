"""A small simulated Yaesu radio, for testing without hardware.

Answers the common CAT commands (FA, FB, MD0, ID, PS, TX, MX, SM0, RM, AI, IF)
in the Yaesu format, and keeps the settings the web panel reads and sets
(AG0, SH0, PC ...) as plain registers. It is not a full radio model: unknown
commands get ``?;`` like a real radio.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re

from ..rig.models import MODELS
from .transport import DataCallback

log = logging.getLogger(__name__)

RADIO_IDS = {"FTDX10": "0761", "FTDX101D": "0681", "FTDX101MP": "0682", "FT-710": "0800"}


class SimulatedRadio:
    """Implements :class:`~piscu_lan.cat.transport.CatTransport`."""

    def __init__(self, model: str = "FTDX10", latency: float = 0.005, seed: int | None = None) -> None:
        self.radio_id = RADIO_IDS.get(model.upper(), "0761")
        self.latency = latency
        self.two_rx = model.upper().startswith("FTDX101")
        self.clar_cf = model.upper() == "FT-710"  # RIT and XIT through CF only
        self.freq_a = 14_074_000
        self.freq_b = 7_074_000
        self.mode = "2"  # USB, of the selected VFO (MD0)
        self.mode_other = "2"  # MD1: the other VFO (FTDX10, FT-710) or SUB (FTDX101)
        self.vfo = 0
        self.rit = self.xit = False
        self.clar = 0
        self.registers = _registers(model.upper())
        self.power = True
        self.tx = False
        self.mox = False
        self.swr = 40  # the SWR meter while transmitting, 0-255
        self.auto_info = False
        self.received: list[str] = []
        self._rng = random.Random(seed)
        self._on_data: DataCallback | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    async def open(self, on_data: DataCallback) -> None:
        self._on_data = on_data
        self._loop = asyncio.get_running_loop()

    async def close(self) -> None:
        self._on_data = None

    async def write(self, data: bytes) -> None:
        for cmd in re.findall(r"[^;]*;", data.decode("ascii", errors="replace")):
            cmd = cmd.strip()
            if not cmd or cmd == ";":
                continue
            self.received.append(cmd)
            reply = self.execute(cmd)
            if reply:
                self._emit(reply)

    def _emit(self, text: str) -> None:
        if self._on_data is None or self._loop is None:
            return
        payload = text.encode("ascii")
        if self.latency > 0:
            self._loop.call_later(self.latency, self._on_data, payload)
        else:
            self._loop.call_soon(self._on_data, payload)

    def _changed(self, text: str) -> None:
        if self.auto_info:
            self._emit(text)

    def execute(self, cmd: str) -> str | None:
        """Run one command (with ``;``). Returns the reply or None."""
        body = cmd[:-1]
        name, arg = body[:2].upper(), body[2:]
        if not self.power and name != "PS":
            return None  # a radio that is off does not answer

        if name in ("FA", "FB"):
            attr = "freq_a" if name == "FA" else "freq_b"
            if arg == "":
                return f"{name}{getattr(self, attr):09d};"
            if arg.isdigit() and len(arg) == 9:
                setattr(self, attr, int(arg))
                self._changed(f"{name}{arg};")
                return None
        elif name == "MD" and arg[:1] in ("0", "1"):
            attr = "mode" if arg[0] == "0" else "mode_other"
            if len(arg) == 1:
                return f"MD{arg[0]}{getattr(self, attr)};"
            if len(arg) == 2:
                setattr(self, attr, arg[1].upper())
                self._changed(f"MD{arg[0]}{getattr(self, attr)};")
                return None
        elif name == "ID" and arg == "":
            return f"ID{self.radio_id};"
        elif name == "PS":
            if arg == "":
                return f"PS{int(self.power)};"
            if arg in ("0", "1"):
                self.power = arg == "1"
                return None
        elif name == "TX":
            if arg == "":
                return f"TX{int(self.tx)};"
            if arg in ("0", "1", "2"):
                self.tx = arg != "0"
                return None
        elif name == "MX":
            if arg == "":
                return f"MX{int(self.mox)};"
            if arg in ("0", "1"):
                self.mox = arg == "1"
                return None
        elif name == "AI":
            if arg == "":
                return f"AI{int(self.auto_info)};"
            if arg in ("0", "1"):
                self.auto_info = arg == "1"
                return None
        elif name == "SM" and arg in ("0", "1"):
            return f"SM{arg}{self._rng.randint(20, 120):03d};"
        elif name == "RM" and len(arg) == 1 and arg.isdigit():
            if arg in "3456" and not (self.tx or self.mox):  # COMP, ALC, power and SWR only while transmitting
                return f"RM{arg}000000;"
            if arg == "6":
                return f"RM6{max(0, min(255, self.swr + self._rng.randint(-4, 4))):03d}000;"
            low, high = {"4": (4, 14), "5": (90, 110), "7": (18, 24), "8": (194, 198)}.get(arg, (0, 255))
            value = self._rng.randint(low, high)
            return f"RM{arg}{value:03d}000;"
        elif name in ("IF", "OI") and arg == "":
            # FTDX10 layout: memory channel, frequency, clarifier, RX and TX clarifier, mode, ...
            # IF is always VFO A, OI always VFO B.
            freq = self.freq_a if name == "IF" else self.freq_b
            mode = self.mode if (self.vfo == 0 or self.two_rx) == (name == "IF") else self.mode_other
            clar = f"{'-' if self.clar < 0 else '+'}{abs(self.clar):04d}"
            return f"{name}001{freq:09d}{clar}{int(self.rit)}{int(self.xit)}{mode}00000;"
        elif name == "VS":
            if arg == "":
                return f"VS{self.vfo};"
            if arg in ("0", "1"):
                if arg != str(self.vfo) and not self.two_rx:  # MD0 is the selected VFO; MAIN on the FTDX101
                    self.mode, self.mode_other = self.mode_other, self.mode
                self.vfo = int(arg)
                return None
        elif name == "AB" and arg == "":
            self.freq_b, self.mode_other = self.freq_a, self.mode
            return None
        elif name == "SV" and arg == "" and self.two_rx:
            self.freq_a, self.freq_b, self.mode, self.mode_other = self.freq_b, self.freq_a, self.mode_other, self.mode
            return None
        elif self.clar_cf and name in ("RT", "XT", "RC", "RU", "RD"):
            return "?;"
        elif self.clar_cf and name == "CF" and arg[:2] == "00":
            if arg[2:] == "0":
                return f"CF000{int(self.rit)}{int(self.xit)}000;"
            if arg[2:] == "1":
                return f"CF001{'-' if self.clar < 0 else '+'}{abs(self.clar):04d};"
            if re.fullmatch(r"0[01][01]000", arg[2:]):
                self.rit, self.xit = arg[3] == "1", arg[4] == "1"
                return None
            if re.fullmatch(r"1[+-]\d{4}", arg[2:]):
                self.clar = int(arg[3:])
                return None
        elif name in ("RT", "XT") and arg in ("", "0", "1"):
            attr = "rit" if name == "RT" else "xit"
            if arg == "":
                return f"{name}{int(getattr(self, attr))};"
            setattr(self, attr, arg == "1")
            return None
        elif name == "RC" and arg == "":
            self.clar = 0
            return None
        elif name in ("RU", "RD") and len(arg) == 4 and arg.isdigit():
            self.clar = max(-9990, min(9990, self.clar + int(arg) * (1 if name == "RU" else -1)))
            return None
        return self._register(body)

    def _register(self, body: str) -> str | None:
        """A setting kept as text: asked with its prefix, set with prefix + value of the same length."""
        if body + ";" in self.registers:
            return self.registers[body + ";"]
        for ask in sorted(self.registers, key=len, reverse=True):
            prefix = ask[:-1]
            if body.startswith(prefix) and len(body) > len(prefix):
                answer = body
                if prefix.startswith("RF"):  # a roofing filter is set as 1..5 and read back as 6..A
                    answer = prefix + f"{int(body[len(prefix):]) + 5:X}"
                elif prefix in ("AN0", "AN1"):
                    answer = body + "0"
                if len(answer) + 1 != len(self.registers[ask]):
                    return "?;"
                self.registers[ask] = answer + ";"
                self._changed(answer + ";")
                return None
        return "?;"


def _registers(model: str) -> dict[str, str]:
    """What the panel's settings read at the start: ask -> answer."""
    two = model.startswith("FTDX101")
    regs = {"ST;": "ST0;", "PC;": "PC100;", "MG;": "MG050;", "VX;": "VX0;", "VG;": "VG050;", "AV;": "AV050;",
            "AC;": "AC000;", "KP;": "KP10;", "PR0;": "PR00;", "PR1;": "PR10;", "PL;": "PL050;", "ML0;": "ML0000;",
            "ML1;": "ML1050;", "AO;": "AO050;"}
    for r in "01" if two else "0":
        regs |= {f"AG{r};": f"AG{r}128;", f"RG{r};": f"RG{r}255;", f"SQ{r};": f"SQ{r}000;", f"GT{r};": f"GT{r}2;",
                 f"NB{r};": f"NB{r}0;", f"NR{r};": f"NR{r}0;", f"BC{r};": f"BC{r}0;", f"RA{r};": f"RA{r}0;",
                 f"PA{r};": f"PA{r}1;", f"SH{r};": f"SH{r}016;", f"IS{r};": f"IS{r}0+0000;",
                 f"BP{r}0;": f"BP{r}0000;", f"BP{r}1;": f"BP{r}1150;", f"OS{r};": f"OS{r}0;", f"CT{r};": f"CT{r}0;",
                 f"CN{r}0;": f"CN{r}0008;", f"SS{r}5;": f"SS{r}540000;", f"SS{r}6;": f"SS{r}640000;"}
        if model != "FT-710":
            regs[f"RF{r};"] = f"RF{r}7;"
        if two:
            regs[f"AN{r};"] = f"AN{r}10;"
    if two:
        regs["FR;"] = "FR00;"
    # The TX audio menus at the radio's factory values.
    factory = {"mod_gain": 50, "data_gain": 50, "mod_usb_gain": 50, "data_usb_gain": 50, "bpf_ssb": 2, "bpf_am": 1,
               "bpf_data": 0, "amc_release": 1}
    for key, (menu, low, _high, digits) in MODELS.get(model, MODELS["FTDX10"]).tx_menus.items():
        v = factory.get(key, 5 if key.endswith("_w") else 0 if key.endswith("_l") else low)
        regs[f"EX{menu};"] = f"EX{menu}{('-' if v < 0 else '+') + f'{abs(v):02d}' if digits == 0 else f'{v:0{digits}d}'};"
    if model == "FTDX101MP":
        regs["PC;"] = "PC200;"
    return regs
