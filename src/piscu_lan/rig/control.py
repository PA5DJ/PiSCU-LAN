"""The panel's requests as CAT commands, and the questions that fill the state.

Only fixed commands, built here from checked values: the browser never sends CAT text itself.
Nothing that transmits, but for a tune (AC002, AC003 on the FT-710): the radio's tuner keys the transmitter for a few
seconds and stops by itself, and the same command stops it. No TX/MX, no CW or voice memory: PTT
goes through the dead man's switch (docs/RIG-CONTROL-ONDERZOEK.md, chapter 7).
"""

from __future__ import annotations

from .models import BANDS, DATA_CODES, MODE_CODES, MODE_KEYS, MODE_OF, MOD_SOURCE_710, TONES, Model


class Refused(ValueError):
    """A request the panel may not make, or a value out of range."""


def _int(value: object, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Refused("a number expected")
    v = int(round(value))
    if not low <= v <= high:
        raise Refused(f"{v} is not within {low}..{high}")
    return v


def _rx(model: Model, rx: object) -> str:
    if rx in (0, None):
        return "0"
    if rx == 1 and model.two_rx:
        return "1"
    raise Refused("no such receiver")


def _vfo(model: Model, values: dict, request: dict, r: str) -> str:
    """FA or FB: the one the page names ("vfo": "a"/"b"), else SUB's on the FTDX101, else the selected one."""
    which = request.get("vfo")
    if which in ("a", "b"):
        return "FA" if which == "a" else "FB"
    return "FB" if (r == "1" if model.two_rx else values.get("vfo") == 1) else "FA"


def reads(model: Model) -> list[str]:
    """Everything the panel shows, asked once (at the start, and now and then)."""
    rxs = "01" if model.two_rx else "0"
    out = ["PS;", "ID;", "FA;", "FB;", "VS;", "IF;", "OI;", "ST;", "PC;", "MG;", "VX;", "VG;", "AV;", "AC;", "TX;", "KP;",
           "PR0;", "PR1;", "PL;", "ML0;", "ML1;", "AO;"]
    for r in rxs:
        out += [f"MD{r};", f"AG{r};", f"RG{r};", f"SQ{r};", f"GT{r};", f"NB{r};", f"NR{r};", f"BC{r};",
                f"RA{r};", f"PA{r};", f"SH{r};", f"IS{r};", f"BP{r}0;", f"BP{r}1;",
                f"OS{r};", f"CT{r};", f"CN{r}0;", f"SS{r}5;", f"SS{r}6;"]
        if model.roofings:
            out.append(f"RF{r};")
    if not model.two_rx:
        out.append("MD1;")
    if model.two_rx:
        out.append("FR;")
    if model.antennas:
        out += [f"AN{r};" for r in rxs]
    if model.clar_cf:
        out += ["CF000;", "CF001;"]
    return out + [f"EX{menu};" for menu, *_rest in model.tx_menus.values()]


def _menu(model: Model, key: str, value: object) -> str:
    menu, low, high, digits = model.tx_menus[key]
    v = _int(value, low, high)
    return f"EX{menu}{('-' if v < 0 else '+') + f'{abs(v):02d}' if digits == 0 else f'{v:0{digits}d}'};"


def meters(model: Model, slow: bool) -> list[str]:
    """Asked several times a second: S, power, ALC, SWR and whether the tuner tunes; ``slow`` adds COMP, current and voltage."""
    out = ["SM0;"] + (["SM1;"] if model.two_rx else []) + ["AC;", "RM5;", "RM4;", "RM6;", "TX;"]
    if slow:
        out += ["RM3;", "RM7;", "RM8;", "FA;", "FB;"]
    return out


def command(model: Model, values: dict, request: dict) -> tuple[list[str], list[str]]:
    """The CAT commands for one request from the page, and what to read back after them.

    ``request`` is {"set": name, "value": v, "rx": 0/1}. ``values`` is the state, for the swap.
    """
    name, value = request.get("set"), request.get("value")
    r = _rx(model, request.get("rx"))
    match name:
        case "freq":
            hz = _int(value, 30_000, 75_000_000)
            vfo = _vfo(model, values, request, r)
            return [f"{vfo}{hz:09d};"], [f"{vfo};"]
        case "band":
            band = next((b for b in BANDS if b[0] == value), None)
            if band is None:
                raise Refused("no such band")
            vfo = _vfo(model, values, request, r)
            return [f"{vfo}{band[1]:09d};"], [f"{vfo};", f"MD{r};"]
        case "mode":
            if value not in MODE_CODES:
                raise Refused("no such mode")
            return [f"MD{r}{MODE_CODES[value]};"], [f"MD{r};"]
        case "data":
            code = str(values.get("mode" + r, "2"))
            key, _ = MODE_OF.get(code, ("USB", False))
            if value and key not in DATA_CODES:
                raise Refused(f"{key} has no DATA")
            return [f"MD{r}{DATA_CODES[key] if value else MODE_KEYS[key]};"], [f"MD{r};"]
        case "vfo":
            v = _int(value, 0, 1)
            return [f"VS{v};"], ["VS;", "FA;", "FB;", "MD0;", "MD1;"]
        case "a_to_b":
            return ["AB;"], ["FA;", "FB;", "MD0;", "MD1;"]
        case "swap":
            if not model.swap_by_hand:
                return ["SV;"], ["VS;", "FA;", "FB;", "MD0;", "MD1;"]
            # SV only selects the other VFO here: swap by hand. IF is always A, OI always B; MD0 is the
            # selected VFO's mode, MD1 the other's. Modes first, then the frequencies crossed.
            fa, fb = values.get("freq_a"), values.get("freq_b")
            ma, mb, vs = values.get("mode_a"), values.get("mode_b"), values.get("vfo")
            if not (isinstance(fa, int) and isinstance(fb, int) and ma and mb and vs in (0, 1)):
                raise Refused("not read yet: try again")
            on_b = vs == 1
            return [f"MD0{ma if on_b else mb};", f"MD1{mb if on_b else ma};", f"FA{fb:09d};", f"FB{fa:09d};"], \
                ["IF;", "OI;", "FA;", "FB;", "MD0;", "MD1;"]
        case "split":
            return [f"ST{_int(value, 0, 1)};"], ["ST;"]
        case "dual":
            if not model.two_rx:
                raise Refused("one receiver")
            v = _int(value, 0, 2)  # 0 MAIN, 1 SUB, 2 both
            return [("FR01;", "FR10;", "FR00;")[v]], ["FR;", "VS;"]
        case "af" | "rf":
            p = "AG" if name == "af" else "RG"
            return [f"{p}{r}{_int(value, 0, 255):03d};"], [f"{p}{r};"]
        case "sql":
            return [f"SQ{r}{_int(value, 0, 100):03d};"], [f"SQ{r};"]
        case "agc":
            return [f"GT{r}{_int(value, 0, 4)};"], [f"GT{r};"]
        case "nb" | "nr" | "dnf":
            p = {"nb": "NB", "nr": "NR", "dnf": "BC"}[name]
            return [f"{p}{r}{_int(value, 0, 1)};"], [f"{p}{r};"]
        case "att":
            return [f"RA{r}{_int(value, 0, 3)};"], [f"RA{r};"]
        case "preamp":
            return [f"PA{r}{_int(value, 0, 2)};"], [f"PA{r};"]
        case "width":
            return [f"SH{r}0{_int(value, 0, len(model.ssb_widths) - 1):02d};"], [f"SH{r};"]
        case "shift":
            hz = _int(value, -1200, 1200) // 20 * 20
            return [f"IS{r}0{'-' if hz < 0 else '+'}{abs(hz):04d};"], [f"IS{r};"]
        case "roofing":
            if not model.roofings or _int(value, 0, 9) not in [c for _, c in model.roofings]:
                raise Refused("no such roofing filter")
            return [f"RF{r}{value};"], [f"RF{r};", f"SH{r};"]
        case "notch":
            return [f"BP{r}0{_int(value, 0, 1):03d};"], [f"BP{r}0;"]
        case "pitch":
            # The CW key pitch in Hz: KP00 = 300 Hz .. KP75 = 1050 Hz, in 10 Hz steps.
            return [f"KP{(_int(value, 300, 1050) - 300) // 10:02d};"], ["KP;"]
        case "notch_hz":
            return [f"BP{r}1{_int(value, 1, 320):03d};"], [f"BP{r}1;"]
        case "power":
            return [f"PC{_int(value, 5, model.max_power):03d};"], ["PC;"]
        case "mic":
            return [f"MG{_int(value, 0, 100):03d};"], ["MG;"]
        case "vox":
            return [f"VX{_int(value, 0, 1)};"], ["VX;"]
        case "vox_gain":
            return [f"VG{_int(value, 0, 100):03d};"], ["VG;"]
        case "anti_vox":
            return [f"AV{_int(value, 1, 100):03d};"], ["AV;"]
        case "tuner":
            # 0 or 1 only: a tune is the "tune" request, so that switching on never transmits.
            return [f"AC00{_int(value, 0, 1)};"], ["AC;"]
        case "tune":
            # Starts a tune, or stops one that runs. The tuner transmits a few seconds and stops by itself.
            stop = model.tune_stop and values.get("tuner") == 2
            return [model.tune_stop if stop else model.tune], ["AC;"]
        case "ant":
            if not model.antennas:
                raise Refused("one antenna")
            return [f"AN{r}{_int(value, 1, model.antennas)};"], [f"AN{r};"]
        case "rit" | "xit":
            if model.clar_cf:  # one command sets both
                on = {"rit": values.get("rit", 0), "xit": values.get("xit", 0), name: _int(value, 0, 1)}
                return [f"CF000{on['rit']}{on['xit']}000;"], ["CF000;"]
            return [f"{'RT' if name == 'rit' else 'XT'}{_int(value, 0, 1)};"], ["IF;"]
        case "clar":
            hz = _int(value, -9990, 9990) // 10 * 10
            if model.clar_cf:
                return [f"CF001{'-' if hz < 0 else '+'}{abs(hz):04d};"], ["CF001;"]
            return ["RC;"] + ([f"{'RU' if hz > 0 else 'RD'}{abs(hz):04d};"] if hz else []), ["IF;"]
        case "duplex":
            return [f"OS{r}{_int(value, 0, 2)};"], [f"OS{r};"]
        case "tone_mode":
            return [f"CT{r}{_int(value, 0, 2)};"], [f"CT{r};"]
        case "tone":
            return [f"CN{r}0{_int(value, 0, len(TONES) - 1):03d};"], [f"CN{r}0;"]
        case "proc" | "eq":
            # 0 off, 1 on. The manuals say 1 and 2, but the FTDX10 takes 0 and 1 (measured), and so do the
            # FTDX101 and FT-710 according to Hamlib.
            return [f"PR{'0' if name == 'proc' else '1'}{_int(value, 0, 1)};"], ["PR0;" if name == "proc" else "PR1;"]
        case "proc_level":
            return [f"PL{_int(value, model.proc_low, 100):03d};"], ["PL;"]
        case "moni":
            # MONI on sets the level to 50 on the FTDX10: send the level that was shown again after it.
            on = _int(value, 0, 1)
            level = values.get("moni_level")
            again = [f"ML1{level:03d};"] if on and isinstance(level, int) and level > 0 else []
            return [f"ML0{on:03d};", *again], ["ML0;", "ML1;"]
        case "moni_level":
            if values.get("moni") == 0:
                raise Refused("switch MONI on first: setting the level switches it on")
            return [f"ML1{_int(value, 0, 100):03d};"], ["ML1;"]
        case "amc":
            return [f"AO{_int(value, 1, 100):03d};"], ["AO;"]
        case "menu":
            # One of the model's TX audio menus, by name: never a menu number from the page.
            key = request.get("key")
            if key not in model.tx_menus:
                raise Refused("no such setting")
            return [_menu(model, key, value)], [f"EX{model.tx_menus[key][0]};"]
        case "mod_input":
            # Where the modulation comes from: 0 MIC, 1 REAR (DATA jack), 2 USB, 3 AUTO (FT-710); for SSB,
            # or with "data" for DATA. The FT-710 has one menu for it, the others two.
            src, rear = ("data_src", "data_rear") if request.get("data") else ("mod_src", "mod_rear")
            back = [f"EX{model.tx_menus[k][0]};" for k in (src, rear) if k in model.tx_menus]
            if rear not in model.tx_menus:
                return [_menu(model, src, MOD_SOURCE_710[_int(value, 0, 3)])], back
            v = _int(value, 0, 2)
            return [_menu(model, src, min(v, 1))] + ([_menu(model, rear, v - 1)] if v else []), back
        case "radio_power":
            # PS1 / PS0. Switching on sends PS1 twice (see web/rig.py): the first only wakes the CAT port.
            return [f"PS{_int(value, 0, 1)};"], ["PS;"]
        case "span":
            return [f"SS{r}5{_int(value, 0, 9)}0000;"], [f"SS{r}5;"]
        case "scope_mode":
            # SS06 P3: 0..2 3DSS CENTER/CURSOR/FIX, 3..5 waterfall CENTER (L/N/S), 6..8 CURSOR, 9..B FIX.
            # Keep the radio's display (3DSS or waterfall, and its size), change only the mode.
            mode, raw = _int(value, 0, 2), values.get("scope_raw1" if r == "1" else "scope_raw", 3)
            raw = raw if isinstance(raw, int) else 3
            return [f"SS{r}6{mode if raw < 3 else 3 + mode * 3 + (raw - 3) % 3:X}0000;"], [f"SS{r}6;"]
    raise Refused(f"unknown request {name!r}")
