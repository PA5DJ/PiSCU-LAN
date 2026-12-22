"""What the radio panel can do per model: FTDX10, FTDX101D/MP and FT-710.

From the radios' CAT manuals (FTDX10 2308-F, FT-710 2306-C, FTDX101D/MP 2308-L) and what ShackAssistant
measured on PA5DJ's FTDX10 (docs/RIG-CONTROL-ONDERZOEK.md, chapters 3 and 4). The FTDX101 and FT-710
rest on their manuals only: nobody has tried the panel on one yet.
"""

from __future__ import annotations

from dataclasses import dataclass, field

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

#: One EX menu: (number, low, high, digits). Digits 0 = a sign and two digits (+05, -20).
Menu = tuple[str, int, int, int]


def _tx_menus(menus: dict[str, Menu], eq: int, peq: int, width_low: int = 1) -> dict[str, Menu]:
    """``menus`` and the parametric EQs of 03 03: the mic EQ from item ``eq``, the processor EQ (used while
    PROC is on) from ``peq``. Per band frequency (0 = off, then 100 Hz steps from 100 / 700 / 1500 Hz),
    level -20..+10 dB and width."""
    out = dict(menus)
    for first, name in ((eq, "eq"), (peq, "peq")):
        for band, top in ((1, 7), (2, 9), (3, 18)):
            n = first + (band - 1) * 3
            out[f"{name}{band}_f"] = (f"0303{n:02d}", 0, top, 2)
            out[f"{name}{band}_l"] = (f"0303{n + 1:02d}", -20, 10, 0)
            out[f"{name}{band}_w"] = (f"0303{n + 2:02d}", width_low, 10, 2)
    return out


# The TX audio menus per model (CAT manuals, table 2). The same number is another menu on another model.
# MOD SOURCE 0 MIC / 1 REAR, REAR SELECT 0 DATA / 1 USB, RPORT GAIN; for SSB (01 01) and for DATA (01 04).
# TX BPF of SSB, AM and DATA/PSK: 0 50-3050, 1 100-2900, 2 200-2800, 3 300-2700, 4 400-2600 Hz.
# AMC release 0 FAST, 1 MID, 2 SLOW.
_MENUS10 = _tx_menus({
    "mod_src": ("010113", 0, 1, 1), "mod_rear": ("010114", 0, 1, 1), "mod_gain": ("010115", 0, 100, 3),
    "data_src": ("010415", 0, 1, 1), "data_rear": ("010416", 0, 1, 1), "data_gain": ("010417", 0, 100, 3),
    "bpf_ssb": ("010112", 0, 4, 1), "bpf_am": ("010212", 0, 4, 1), "bpf_data": ("010414", 0, 4, 1),
    "amc_release": ("030301", 0, 2, 1),
}, eq=2, peq=11)
# The FTDX101 also has PROC TYPE: 0 COMP, 1 AMC.
_MENUS101 = _tx_menus({
    "mod_src": ("010111", 0, 1, 1), "mod_rear": ("010112", 0, 1, 1), "mod_gain": ("010113", 0, 100, 3),
    "data_src": ("010413", 0, 1, 1), "data_rear": ("010414", 0, 1, 1), "data_gain": ("010415", 0, 100, 3),
    "bpf_ssb": ("010110", 0, 4, 1), "bpf_am": ("010210", 0, 4, 1), "bpf_data": ("010412", 0, 4, 1),
    "proc_type": ("030301", 0, 1, 1), "amc_release": ("030302", 0, 2, 1),
}, eq=3, peq=12)
# The FT-710 has one MOD SOURCE menu (0 MIC, 1 USB, 2 REAR, 3 AUTO) and a gain for USB and for REAR.
_MENUS710 = _tx_menus({
    "mod_src": ("010114", 0, 3, 1), "mod_usb_gain": ("010115", 0, 100, 3), "mod_gain": ("010116", 0, 100, 3),
    "data_src": ("010414", 0, 3, 1), "data_usb_gain": ("010415", 0, 100, 3), "data_gain": ("010416", 0, 100, 3),
    "bpf_ssb": ("010113", 0, 4, 1), "bpf_am": ("010213", 0, 4, 1), "bpf_data": ("010413", 0, 4, 1),
    "amc_release": ("030301", 0, 2, 1),
}, eq=2, peq=11, width_low=0)
#: The panel's modulation inputs MIC, REAR, USB, AUTO as the FT-710's MOD SOURCE.
MOD_SOURCE_710 = (0, 2, 1, 3)

#: What the FTDX10 refuses per mode (measured): the panel greys these.
#: VOX is refused in CW and RTTY (2026-12-21), which greys its gain and anti-VOX with it.
_DEAD_FTDX10 = {
    "CW": ("mic", "eq", "proc", "proc_level", "moni", "moni_level", "amc", "vox"),
    "FM": ("dnf", "nr", "notch", "notch_hz", "shift", "moni", "moni_level", "proc", "roofing", "width"),
    "AM": ("shift", "proc", "roofing", "width"),
    "RTTY": ("mic", "eq", "proc", "vox"),
    "DATA": ("eq", "proc"),
    "PSK": ("eq", "proc"),
}
#: The FTDX101 and FT-710, not measured: only what cannot do anything in the mode (no microphone in CW and
#: RTTY) and the processor in AM, FM and RTTY, which Hamlib knows them to refuse.
_DEAD_OTHERS = {
    "CW": ("mic", "eq", "proc", "proc_level", "amc"),
    "FM": ("proc",),
    "AM": ("proc",),
    "RTTY": ("mic", "eq", "proc"),
}


#: The SWR meter (RM6, 0-255) as SWR: the calibration Hamlib has for the FTDX10, FTDX101 and FT-710.
SWR_POINTS = ((0, 1.0), (26, 1.2), (52, 1.5), (89, 2.0), (126, 3.0), (173, 4.0), (236, 5.0))
#: From here on the SWR is too high: 3.0.
SWR_LIMIT = 126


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
    #: RIT/XIT: RT/XT/RC/RU/RD, or the one command CF (FT-710, which has none of those).
    clar_cf: bool = False
    antennas: int = 0
    #: SV only selects the other VFO: A<->B is done by hand (FTDX10, FT-710).
    swap_by_hand: bool = True
    #: The EX menus of the TX audio: never sent to another model.
    tx_menus: dict[str, Menu] = field(default_factory=lambda: _MENUS10)
    #: The lowest PL: on the FT-710 000 is only an answer (processor off).
    proc_low: int = 0
    #: Starts a tune with the internal tuner (CAT manuals), and stops one that runs; "" = the same command.
    tune: str = "AC002;"
    tune_stop: str = ""
    #: The VDD meter as volts: taken from the 13.8 V radios, the FTDX101MP has a supply of its own.
    volts: bool = True
    refuses: dict[str, tuple[str, ...]] = field(default_factory=lambda: _DEAD_OTHERS)

    def dead(self, mode: str, data: bool) -> tuple[str, ...]:
        """The controls that do nothing in this mode."""
        return self.refuses.get("DATA" if data and mode in ("LSB", "USB") else mode, ())

    def widths(self, mode: str, data: bool) -> tuple[int, ...]:
        """The SH table of this mode; empty where the width is fixed (AM, FM)."""
        # RTTY and PSK have the CW column in all three manuals, and DATA-L/DATA-U use it too.
        if mode in ("CW", "RTTY") or data and mode in ("LSB", "USB"):
            return self.cw_widths
        return self.ssb_widths if mode in ("LSB", "USB") else ()

    def info(self) -> dict:
        """For the page: what to show."""
        return {
            "name": self.name, "two_rx": self.two_rx, "max_power": self.max_power,
            "roofings": [list(r) for r in self.roofings], "antennas": self.antennas,
            "bands": [list(b) for b in BANDS], "modes": list(MODE_KEYS), "tones": list(TONES),
            "widths": {"ssb": list(self.ssb_widths), "cw": list(self.cw_widths), "data": list(self.cw_widths)},
            "dead": {k: list(v) for k, v in self.refuses.items()}, "proc_low": self.proc_low, "volts": self.volts,
            "swr_points": [list(p) for p in SWR_POINTS], "swr_limit": SWR_LIMIT,
            "tx_menus": {k: [low, high] for k, (_m, low, high, _d) in self.tx_menus.items()},
        }


_ROOFINGS101 = (("12 kHz", 1), ("3 kHz", 2), ("1.2 kHz", 3), ("600 Hz", 4), ("300 Hz", 5))

MODELS = {
    "FTDX10": Model("FTDX10", roofings=(("12 kHz", 1), ("3 kHz", 2), ("500 Hz", 4), ("300 Hz", 5)), refuses=_DEAD_FTDX10),
    "FTDX101D": Model(
        "FTDX101D", two_rx=True, roofings=_ROOFINGS101, ssb_widths=_SSB101, cw_widths=_CW101, antennas=3,
        swap_by_hand=False, tx_menus=_MENUS101,
    ),
    "FTDX101MP": Model(
        "FTDX101MP", two_rx=True, max_power=200, roofings=_ROOFINGS101, ssb_widths=_SSB101, cw_widths=_CW101,
        antennas=3, swap_by_hand=False, tx_menus=_MENUS101, volts=False,
    ),
    "FT-710": Model("FT-710", clar_cf=True, tx_menus=_MENUS710, proc_low=1, tune="AC003;", tune_stop="AC000;"),
}


def model(name: str) -> Model:
    return MODELS.get(name.upper(), MODELS["FTDX10"])
