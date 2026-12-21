"""What the radio panel can do per model: FTDX10, FTDX101D/MP and FT-710.

From the radios' CAT manuals (FTDX10 2308-F, FT-710 2306-C, FTDX101D/MP 2308-L) and what ShackAssistant
measured on PA5DJ's FTDX10 (docs/RIG-CONTROL-ONDERZOEK.md, chapters 3 and 4).
"""

from __future__ import annotations

from dataclasses import dataclass

#: MD codes and the mode each means (the same on all three).
MODES = {
    "1": "LSB", "2": "USB", "3": "CW-U", "4": "FM", "5": "AM", "6": "RTTY-L", "7": "CW-L", "8": "DATA-L",
    "9": "RTTY-U", "A": "DATA-FM", "B": "FM-N", "C": "DATA-U", "D": "AM-N", "E": "PSK", "F": "DATA-FM-N",
}
#: The mode keys of the panel and the MD code each sends. DATA is a key of its own: it turns the mode's data variant on.
MODE_KEYS = {"LSB": "1", "USB": "2", "AM": "5", "CW": "3", "RTTY": "6", "FM": "4", "PSK": "E"}
#: Every mode as the radio's MODE menu names it, with its MD code.
MODE_CODES = MODE_KEYS | {
    "CW-U": "3", "CW-L": "7", "AM-N": "D", "FM-N": "B", "DATA-L": "8", "DATA-U": "C", "DATA-FM": "A",
    "D-FM-N": "F", "RTTY-L": "6", "RTTY-U": "9",
}
#: Each MD code as (mode key, DATA on).
MODE_OF = {
    "1": ("LSB", False), "2": ("USB", False), "3": ("CW", False), "4": ("FM", False), "5": ("AM", False),
    "6": ("RTTY", False), "7": ("CW", False), "8": ("LSB", True), "9": ("RTTY", False), "A": ("FM", True),
    "B": ("FM", False), "C": ("USB", True), "D": ("AM", False), "E": ("PSK", False), "F": ("FM", True),
}
#: A mode key with DATA on: its MD code. Modes without a data variant keep their own code.
DATA_CODES = {"LSB": "8", "USB": "C", "FM": "A"}

#: The 50 CTCSS tones of CN, index 0..49 (the same on all three).
TONES = (
    67.0, 69.3, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5, 94.8, 97.4, 100.0, 103.5, 107.2, 110.9, 114.8,
    118.8, 123.0, 127.3, 131.8, 136.5, 141.3, 146.2, 151.4, 156.7, 159.8, 162.2, 165.5, 167.9, 171.3, 173.8,
    177.3, 179.9, 183.5, 186.2, 189.9, 192.8, 196.6, 199.5, 203.5, 206.5, 210.7, 218.1, 225.7, 229.1, 233.6,
    241.8, 250.3, 254.1,
)

#: Band keys, the frequency each starts on (Hz, a common spot in the band) and the band's edges.
BANDS = (
    ("160m", 1_840_000, 1_800_000, 2_000_000), ("80m", 3_573_000, 3_500_000, 4_000_000),
    ("60m", 5_357_000, 5_351_500, 5_366_500), ("40m", 7_074_000, 7_000_000, 7_300_000),
    ("30m", 10_136_000, 10_100_000, 10_150_000), ("20m", 14_074_000, 14_000_000, 14_350_000),
    ("17m", 18_100_000, 18_068_000, 18_168_000), ("15m", 21_074_000, 21_000_000, 21_450_000),
    ("12m", 24_915_000, 24_890_000, 24_990_000), ("10m", 28_074_000, 28_000_000, 29_700_000),
    ("6m", 50_313_000, 50_000_000, 54_000_000), ("4m", 70_154_000, 70_000_000, 70_500_000),
)

#: Width (Hz) per SH index; 0 = the roofing filter's default.
_SSB10 = (0, 300, 400, 600, 850, 1100, 1200, 1500, 1650, 1800, 1950, 2100, 2250, 2400, 2450, 2500, 2600, 2700, 2800,
          2900, 3000, 3200, 3500, 4000)
_CW10 = (0, 50, 100, 150, 200, 250, 300, 350, 400, 450, 500, 600, 800, 1200, 1400, 1700, 2000, 2400, 3000, 3200, 3500,
         4000)
_SSB101 = (0, 300, 400, 600, 850, 1100, 1200, 1500, 1650, 1800, 1950, 2100, 2200, 2300, 2400, 2500, 2600, 2700, 2800,
           2900, 3000, 3200)
_CW101 = (0, 50, 100, 150, 200, 250, 300, 350, 400, 450, 500, 600, 800, 1200, 1400, 1700, 2000, 2400, 3000)
#: The FTDX10's PSK column of the SH table (CAT manual, table 3), which DATA-L/DATA-U use too.
_DATA10 = _CW101

#: The FTDX10's TX audio menus (CAT manual 2308-F, table 2, as ShackAssistant uses them): key -> (EX menu, low, high,
#: digits). Digits 0 = a sign and two digits (+05, -20). Only on the FTDX10: on another model these numbers are other menus.
TX_MENUS: dict[str, tuple[str, int, int, int]] = {
    # MOD SOURCE 0 MIC / 1 REAR, REAR SELECT 0 DATA / 1 USB, RPORT GAIN; for SSB (01 01) and for DATA (01 04).
    "mod_src": ("010113", 0, 1, 1), "mod_rear": ("010114", 0, 1, 1), "mod_gain": ("010115", 0, 100, 3),
    "data_src": ("010415", 0, 1, 1), "data_rear": ("010416", 0, 1, 1), "data_gain": ("010417", 0, 100, 3),
    # TX BPF of SSB, AM and DATA/PSK: 0 50-3050, 1 100-2900, 2 200-2800, 3 300-2700, 4 400-2600 Hz.
    "bpf_ssb": ("010112", 0, 4, 1), "bpf_am": ("010212", 0, 4, 1), "bpf_data": ("010414", 0, 4, 1),
    # AMC release 0 FAST, 1 MID, 2 SLOW.
    "amc_release": ("030301", 0, 2, 1),
}
# The parametric mic EQ (03 03 02-10) and the processor EQ, used while PROC is on (11-19): per band frequency
# (0 = off, then 100 Hz steps from 100 / 700 / 1500 Hz), level -20..+10 dB and width 1..10.
for _first, _eq in ((2, "eq"), (11, "peq")):
    for _band, _top in ((1, 7), (2, 9), (3, 18)):
        _n = _first + (_band - 1) * 3
        TX_MENUS[f"{_eq}{_band}_f"] = (f"0303{_n:02d}", 0, _top, 2)
        TX_MENUS[f"{_eq}{_band}_l"] = (f"0303{_n + 1:02d}", -20, 10, 0)
        TX_MENUS[f"{_eq}{_band}_w"] = (f"0303{_n + 2:02d}", 1, 10, 2)
#: EX menu -> key, for the answers.
TX_MENU_KEYS = {menu: key for key, (menu, *_rest) in TX_MENUS.items()}

#: What the FTDX10 refuses per mode (measured): the panel greys these. Other models: nothing greyed.
#: VOX is refused in CW and RTTY (2026-12-21), which greys its gain and anti-VOX with it.
_DEAD_FTDX10 = {
    "CW": ("mic", "eq", "proc", "proc_level", "moni", "moni_level", "amc", "vox"),
    "FM": ("dnf", "nr", "notch", "notch_hz", "shift", "moni", "moni_level", "proc", "roofing", "width"),
    "AM": ("shift", "proc", "roofing", "width"),
    "RTTY": ("mic", "eq", "proc", "vox"),
    "DATA": ("eq", "proc"),
    "PSK": ("eq", "proc"),
}


@dataclass(frozen=True, slots=True)
class Model:
    name: str
    #: Two receivers, MAIN and SUB (FTDX101): receiver commands take P1 0/1, VS selects MAIN/SUB.
    two_rx: bool = False
    max_power: int = 100
    #: Roofing filters (name, RF set code); empty = no RF command.
    roofings: tuple[tuple[str, int], ...] = ()
    ssb_widths: tuple[int, ...] = _SSB10
    cw_widths: tuple[int, ...] = _CW10
    #: DATA-L/DATA-U; empty where not known (the FTDX101 and FT-710 manuals were not checked).
    data_widths: tuple[int, ...] = ()
    #: RT/RC/RU/RD (the FT-710 has only CF, which the panel does not use).
    rit: bool = True
    antennas: int = 0
    #: SV only selects the other VFO: A<->B is done by hand (FTDX10, FT-710).
    swap_by_hand: bool = True
    #: The FTDX10's EX menus (PROC/EQ/MONI/AMC): only on that model, the numbers mean something else elsewhere.
    tx_audio: bool = False
    #: The 4 m band.
    four_m: bool = True
    #: Starts (or stops) a tune with the internal tuner; the FT-710 uses AC003 (CAT manuals).
    tune: str = "AC002;"

    def dead(self, mode: str, data: bool) -> tuple[str, ...]:
        """The controls the radio refuses in this mode (measured on the FTDX10 only)."""
        if self.name != "FTDX10":
            return ()
        return _DEAD_FTDX10.get("DATA" if data and mode in ("LSB", "USB") else mode, ())

    def widths(self, mode: str, data: bool) -> tuple[int, ...]:
        """The SH table of this mode; empty where the manual gives none (AM, FM) or it is not known."""
        if mode in ("CW", "RTTY"):  # RTTY has the CW column of the SH table
            return self.cw_widths
        if mode in ("LSB", "USB"):
            return self.data_widths if data else self.ssb_widths
        return ()

    def info(self) -> dict:
        """For the page: what to show."""
        return {
            "name": self.name, "two_rx": self.two_rx, "max_power": self.max_power,
            "roofings": [list(r) for r in self.roofings], "rit": self.rit, "antennas": self.antennas,
            "tx_audio": self.tx_audio, "bands": [list(b) for b in BANDS if self.four_m or b[0] != "4m"],
            "modes": list(MODE_KEYS), "tones": list(TONES),
            "widths": {"ssb": list(self.ssb_widths), "cw": list(self.cw_widths), "data": list(self.data_widths)},
            "dead": {k: list(v) for k, v in _DEAD_FTDX10.items()} if self.name == "FTDX10" else {},
            "tx_menus": {k: [low, high] for k, (_m, low, high, _d) in TX_MENUS.items()} if self.tx_audio else {},
        }


MODELS = {
    "FTDX10": Model("FTDX10", roofings=(("12 kHz", 1), ("3 kHz", 2), ("500 Hz", 4), ("300 Hz", 5)), tx_audio=True,
                    data_widths=_DATA10),
    "FTDX101D": Model(
        "FTDX101D", two_rx=True, roofings=(("12 kHz", 1), ("3 kHz", 2), ("1.2 kHz", 3), ("600 Hz", 4), ("300 Hz", 5)),
        ssb_widths=_SSB101, cw_widths=_CW101, antennas=3, swap_by_hand=False,
    ),
    "FTDX101MP": Model(
        "FTDX101MP", two_rx=True, max_power=200,
        roofings=(("12 kHz", 1), ("3 kHz", 2), ("1.2 kHz", 3), ("600 Hz", 4), ("300 Hz", 5)),
        ssb_widths=_SSB101, cw_widths=_CW101, antennas=3, swap_by_hand=False,
    ),
    "FT-710": Model("FT-710", rit=False, four_m=False, tune="AC003;"),
}


def model(name: str) -> Model:
    return MODELS.get(name.upper(), MODELS["FTDX10"])
