"""What the radio said last: every CAT answer that passes is parsed into named values.

The web panel reads these. It needs to ask nothing itself while another program (the Yaesu
software over the network, or Bluetooth) polls the radio: those answers pass here too.

Keys of one receiver end in its number: ``af0`` is MAIN (or the only receiver), ``af1`` SUB on the
FTDX101; keys that only the FTDX101 has twice (``span``, ``tone``, ``ant`` ...) end in ``1`` for SUB and
in nothing for MAIN. On the FTDX10 and FT-710 ``mode0`` is the mode of the selected VFO and ``mode1`` the other's.
"""

from __future__ import annotations

import re

from .models import MODELS, MODES, Menu

#: Per receiver, three digits: AG0128 -> af0 = 128.
_RX_LEVELS = {"AG": "af", "RG": "rf", "SQ": "sql", "SM": "s"}
#: Per receiver, one digit.
_RX_FLAGS = {"NB": "nb", "NR": "nr", "BC": "dnf", "GT": "agc", "RA": "att", "PA": "preamp"}
#: For the whole radio: prefix, key, digits.
_NUMBERS = {
    "PC": ("power", 3), "MG": ("mic", 3), "VX": ("vox", 1), "PL": ("proc_level", 3), "AO": ("amc", 3),
    "ST": ("split", 1), "VS": ("vfo", 1), "TX": ("tx", 1), "KS": ("keyer", 3), "VG": ("vox_gain", 3),
    "AV": ("anti_vox", 3), "PS": ("power_on", 1),
}
#: RM meters: RM n vvv 000.
_METERS = {"1": "s_meter", "3": "comp", "4": "alc", "5": "po", "6": "swr", "7": "id", "8": "vd"}
_INT = re.compile(r"\d+")
_SIGNED = re.compile(r"[+-]?\d+")


class RigState:
    def __init__(self) -> None:
        self.values: dict[str, int | str] = {}
        #: Keys changed since the page was last told.
        self.changed: set[str] = set()
        self.version = 0
        self._clar_cf = False  # the radio answers CF (FT-710): that one is the VFO in use, IF always VFO A
        self.use(MODELS["FTDX10"].tx_menus)

    def use(self, menus: dict[str, Menu]) -> None:
        """The EX menus of the radio's model: the same number is another menu on another model."""
        self._menus = {menu: (key, low, high, digits) for key, (menu, low, high, digits) in menus.items()}

    def clear(self) -> None:
        """Another radio: nothing is known."""
        self.values.clear()
        self.changed.clear()
        self._clar_cf = False

    def _set(self, key: str, value: int | str) -> None:
        if self.values.get(key) != value:
            self.values[key] = value
            self.changed.add(key)
            self.version += 1

    def take_changes(self) -> dict:
        out = {k: self.values[k] for k in self.changed if k in self.values}
        self.changed.clear()
        return out

    def feed(self, frame: str) -> None:
        """One answer from the radio, with its ``;``. What is not understood is skipped."""
        if not frame.endswith(";") or len(frame) < 3 or frame == "?;":
            return
        body, p = frame[:-1], frame[:2]
        arg = body[2:]
        try:
            self._parse(p, arg)
        except (ValueError, IndexError):
            pass

    def _parse(self, p: str, arg: str) -> None:
        def num(text: str) -> int:
            if not _INT.fullmatch(text):
                raise ValueError(text)
            return int(text)

        sub = "1" if arg[:1] == "1" else ""
        if p in ("FA", "FB") and len(arg) >= 8:
            self._set("freq_a" if p == "FA" else "freq_b", num(arg))
        elif p in _RX_LEVELS and len(arg) == 4 and arg[0] in "01":
            self._set(_RX_LEVELS[p] + arg[0], num(arg[1:]))
        elif p in _RX_FLAGS and len(arg) == 2 and arg[0] in "01":
            self._set(_RX_FLAGS[p] + arg[0], num(arg[1]))
        elif p == "MD" and len(arg) == 2 and arg[0] in "01" and arg[1].upper() in MODES:
            self._set("mode" + arg[0], arg[1].upper())
        elif p == "SH" and len(arg) == 4 and arg[0] in "01":
            self._set("width" + arg[0], num(arg[2:]))
        elif p == "IS" and len(arg) == 7 and arg[0] in "01" and arg[2] in "+-":
            self._set("shift" + arg[0], num(arg[3:]) * (-1 if arg[2] == "-" else 1))
        elif p == "RF" and len(arg) == 2 and arg[0] in "01":
            code = int(arg[1], 16)  # read back 6..A for set codes 1..5
            self._set("roofing" + arg[0], code - 5 if code >= 6 else code)
        elif p == "BP" and len(arg) == 5 and arg[0] in "01" and arg[1] in "01":
            self._set(("notch" if arg[1] == "0" else "notch_hz") + arg[0], num(arg[2:]))
        elif p == "PR" and len(arg) == 2 and arg[0] in "01":
            self._set("proc" if arg[0] == "0" else "eq", num(arg[1]))
        elif p == "ML" and len(arg) == 4 and arg[0] in "01":
            self._set("moni" if arg[0] == "0" else "moni_level", num(arg[1:]))
        elif p == "KP" and len(arg) == 2:
            self._set("pitch", 300 + 10 * num(arg))  # the CW pitch: 00 = 300 Hz, 10 Hz steps
        elif p == "AC" and len(arg) == 3:
            self._set("tuner", 2 if arg[2] == "3" else num(arg[2]))  # 2 = tuning; the FT-710 says 3
        elif p == "RM" and len(arg) >= 4 and arg[0] in _METERS:
            self._set(_METERS[arg[0]], num(arg[1:4]))
        elif p in _NUMBERS and len(arg) == _NUMBERS[p][1]:
            self._set(_NUMBERS[p][0], num(arg))
        elif p in ("IF", "OI") and len(arg) >= 20:
            # IF is always VFO A, OI always VFO B: memory channel, frequency, clarifier, RX/TX clarifier, mode.
            self._set("freq_a" if p == "IF" else "freq_b", num(arg[3:12]))
            if arg[19].upper() in MODES:
                self._set("mode_a" if p == "IF" else "mode_b", arg[19].upper())
            if p == "IF" and arg[12] in "+-" and not self._clar_cf:
                self._set("clar", num(arg[13:17]) * (-1 if arg[12] == "-" else 1))
                self._set("rit", num(arg[17]))
                self._set("xit", num(arg[18]))
        elif p == "CF" and len(arg) == 8 and arg[:2] == "00" and arg[2] in "01":
            self._clar_cf = True
            if arg[2] == "0":
                self._set("rit", num(arg[3]))
                self._set("xit", num(arg[4]))
            elif arg[3] in "+-":
                self._set("clar", num(arg[4:]) * (-1 if arg[3] == "-" else 1))
        elif p == "RT" and len(arg) == 1:
            self._set("rit", num(arg))
        elif p == "XT" and len(arg) == 1:
            self._set("xit", num(arg))
        elif p == "FR" and len(arg) == 2:
            self._set("dual", int(arg == "00"))
        elif p == "AN" and len(arg) == 3 and arg[0] in "01":
            self._set("ant" + sub, num(arg[1]))
        elif p == "OS" and len(arg) == 2 and arg[0] in "01":
            self._set("duplex" + sub, num(arg[1]))
        elif p == "CT" and len(arg) == 2 and arg[0] in "01":
            self._set("tone_mode" + sub, num(arg[1]))
        elif p == "CN" and len(arg) == 5 and arg[0] in "01" and arg[1] == "0":
            self._set("tone" + sub, num(arg[2:]))
        elif p == "SS" and len(arg) == 7 and arg[0] in "01" and arg[1] in "56":
            # SS05: span index; SS06: display and mode (0..2 3DSS, 3..B waterfall; see control.py)
            v = int(arg[2], 16)
            self._set(("span" if arg[1] == "5" else "scope_raw") + sub, v)
            if arg[1] == "6":
                self._set("scope_mode" + sub, v if v < 3 else (v - 3) // 3)
        elif p == "EX" and arg[:6] in self._menus and _SIGNED.fullmatch(arg[6:]):
            key, low, high, digits = self._menus[arg[:6]]
            v = int(arg[6:])
            if len(arg) - 6 == (digits or 3) and (digits or arg[6] in "+-") and low <= v <= high:
                self._set(key, v)
        elif p == "ID" and len(arg) == 4:
            self._set("radio_id", arg)  # not "id": that is the ID meter (RM7)
