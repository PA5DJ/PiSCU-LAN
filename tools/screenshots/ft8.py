"""FT8 for the screenshots: the same example stations as sound, for the waterfall, and as decoded messages.

serve.py runs it as the decoder and as the encoder of WSJT-X, which the example server does not have:

    python ft8.py jt9 WORKDIR OPTIONS...        python ft8.py code WORKDIR MESSAGE
"""

import math
import random
import sys
import time
from pathlib import Path

SLOT, SYMBOL, TONES = 15.0, 0.16, 6.25
#: Audio frequency (Hz), SNR (dB) and what each says in an even and in an odd slot; "" for nothing.
STATIONS = (
    (431, -4, "CQ G0AAA IO91", ""), (612, -13, "", "CQ DX JA0TST PM95"), (790, 3, "DL0TST SP0AB -07", "SP0AB DL0TST R-11"),
    (1002, -18, "F0XXX EA0ZZ IM98", ""), (1234, -7, "CQ K1ABC FN42", ""), (1480, -10, "", "CQ OH0TT KP00"),
    (1705, 8, "I0TST ON0AB RR73", "ON0AB I0TST 73"), (1933, -15, "CQ VK0TST QF22", ""), (2160, -1, "", "CQ SM0TST JO89"),
    (2388, -20, "PY0TST W9XYZ EN37", "W9XYZ PY0TST -16"), (2590, -9, "CQ ZS0TST KG33", ""),
)  # fmt: skip
WITH = 1234  # the one that answers us

COUNTRIES = """
England: 14: 27: EU: 52.77: 1.47: 0.0: G: G;
Japan: 25: 45: AS: 36.40: -138.38: -9.0: JA: JA;
Fed. Rep. of Germany: 14: 28: EU: 51.00: -10.00: -1.0: DL: DL;
Poland: 15: 28: EU: 52.28: -18.67: -1.0: SP: SP;
France: 14: 27: EU: 46.00: -2.00: -1.0: F: F;
Spain: 14: 37: EU: 40.37: 4.88: -1.0: EA: EA;
United States: 05: 08: NA: 37.60: 91.87: 5.0: K: K,W;
Finland: 15: 18: EU: 63.78: -27.08: -2.0: OH: OH;
Belgium: 14: 27: EU: 50.70: -4.85: -1.0: ON: ON;
Italy: 15: 28: EU: 42.82: -12.58: -1.0: I: I;
Australia: 30: 59: OC: -23.70: -132.33: -10.0: VK: VK;
Sweden: 14: 18: EU: 61.20: -14.57: -1.0: SM: SM;
Brazil: 11: 15: SA: -10.00: 53.00: 3.0: PY: PY;
South Africa: 38: 57: AF: -29.07: -22.63: -2.0: ZS: ZS;
Netherlands: 14: 27: EU: 52.28: -5.47: -1.0: PA: PA;
"""


def on_air(slot: int) -> list[tuple[int, int, str]]:
    return [(hz, snr, says[slot % 2]) for hz, snr, *says in STATIONS if says[slot % 2]]


class Sound:
    """The stations of now, a chunk of samples at a time."""

    def __init__(self, rate: int) -> None:
        self.rate, self.phases = rate, dict.fromkeys((s[0] for s in STATIONS), 0.0)
        self.noise = random.Random(1)

    def samples(self, count: int) -> list[int]:
        slot, into = divmod(time.time(), SLOT)
        out = [self.noise.gauss(0, 60) for _ in range(count)]
        symbol = int((into - 0.5) / SYMBOL)
        if into >= 0.5 and symbol < 79:
            for hz, snr, _ in on_air(int(slot)):
                step = 2 * math.pi * (hz + TONES * random.Random(f"{hz} {slot} {symbol}").randrange(8)) / self.rate
                phase, level = self.phases[hz], 40 * 10 ** ((snr + 20) / 28)
                for n in range(count):
                    out[n] += level * math.sin(phase + n * step)
                self.phases[hz] = (phase + count * step) % (2 * math.pi)
        return [max(-32000, min(32000, int(v))) for v in out]


def jt9(work: Path, options: list[str]) -> None:
    low, high = (int(options[options.index(o) + 1]) for o in ("-L", "-H"))
    slot = int(time.time() // SLOT)
    try:
        said = (work / "said.txt").read_text().split()
    except OSError:
        said = []
    for hz, snr, text in on_air(slot):
        if hz == WITH and said[:1] == ["K1ABC"]:
            text = f"{said[1]} K1ABC " + ("RR73" if said[2].startswith("R") else "-09" if len(said[2]) == 4 else "73")
        if low <= hz < high:
            print(f"000000 {snr:3d} {(hz % 7) / 10 - 0.2:4.1f} {hz:4d} ~  {text}", flush=True)


def code(work: Path, text: str) -> None:
    (work / "said.txt").write_text(text)
    print(f"    Message\n{'-' * 100}\n 1. {text:<37} {text:<37}   1.1 Standard msg\n\nChannel symbols")
    print("".join(str(random.randrange(8)) for _ in range(79)))


if __name__ == "__main__":
    what, folder, *rest = sys.argv[1:]
    jt9(Path(folder), rest) if what == "jt9" else code(Path(folder), rest[0])
