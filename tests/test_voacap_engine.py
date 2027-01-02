"""The VOACAP engine in C (native/piscu-voacap.c), against the numbers that VOACAP itself printed."""

import json
import math
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
DATA = ROOT / "native" / "piscu-voacap.bin"
CASES = json.loads((ROOT / "tests" / "voacap-cases.json").read_text())
ROWS = ["TANGLE", "DELAY", "V HITE", "MUFday", "LOSS", "DBU", "S DBW", "N DBW", "SNR", "RPWRG", "REL", "SIG LW", "SIG UP", "SNR LW", "SNR UP"]
CC = os.environ.get("CC", "").split() or [c for c in [shutil.which("cc") or shutil.which("gcc")] if c]
#: As the installer builds it: without this the sums of an ARM differ in the last digit from those of VOACAP.
FLAGS = ["-O2", "-ffp-contract=off", "-Wall", "-Wextra", "-Werror", "-Wno-unused-function"]


def build(source: Path, exe: Path) -> Path:
    if not CC:
        pytest.skip("needs a C compiler")
    subprocess.run([*CC, *FLAGS, "-o", str(exe), str(source), "-lm"], check=True)
    return exe


@pytest.fixture(scope="module")
def ask(tmp_path_factory):
    exe = build(ROOT / "tests" / "voacap_cases.c", tmp_path_factory.mktemp("voacap") / "cases.exe")

    def run(lines):
        done = subprocess.run([str(exe), str(DATA)], input="\n".join(lines) + "\n", capture_output=True, text=True, check=True)
        return [[float(x) for x in line.split()] for line in done.stdout.splitlines()]

    return run


def table(name, gain):
    """Loss and 91 gains; those of the cases are the same on every frequency."""
    if name in ("isotrope", "sample.00"):
        return " ".join(map(str, [0, *[gain] * 91]))
    a = CASES["antennas"][name]
    return " ".join(map(str, [a["eff"], *[g + a["max"] for g in a["gain"]]]))


def line(c, pole=None):
    fp = c["fp"] if isinstance(c.get("fp"), list) else [1, 1, 1, 0]
    numbers = [c["kw"], c["noise"], c["ang"], c["snr"], int(c["rel"]), int(c["long"]), pole or c["pole"], *fp, *c["tx"], *c["rx"], int(c["mon"]), c["ssn"], c["hour"] or 24]
    return " ".join(["path", *map(str, numbers), table(c["ta"], c["tag"]), table(c["ra"], c["rag"]), *map(str, (c["freq"] + [0] * 11)[:11])])


def wrong(ask, cases, pole=None):
    """(how many values, those that differ more than one of the last digit that VOACAP printed)"""
    cases = [c for c in cases if any(c["freq"])]
    n, bad = 0, []
    for c, got in zip(cases, ask([line(c, pole) for c in cases]), strict=True):
        frequencies = [got[11], *got[:11]]
        for name, printed in c["rows"].items():
            row = got[12 * (ROWS.index(name) + 1) :][:12]
            for text, f, value in zip(printed, frequencies, [row[11], *row[:11]], strict=False):
                if f == 0 or f > 30:  # the antenna ends there, and VOACAP prints 999
                    continue
                try:
                    want = float(text)
                except ValueError:
                    continue
                n += 1
                if not abs(want - value) <= 1.01 * 10 ** -len(text.partition(".")[2]):
                    bad.append((c["case"], c["hour"], name, text, value))
    return n, bad


def test_the_numbers_of_voacap(ask):
    n, bad = wrong(ask, CASES["cases"])
    assert n > 4000 and not bad


def test_with_another_pole_they_do_not_come_out(ask):
    """So the test does see a difference."""
    assert len(wrong(ask, [c for c in CASES["cases"] if c["case"] != "test01"], pole=79.5)[1]) > 50


def test_the_dipole_that_voacap_printed(ask):
    gains = CASES["dipole"]["gains"]
    lines = [f"dipole -0.20551 -0.53036 4 5 228.647 {mhz} {el}" for mhz in range(1, 32) for el in range(91)]
    # It starts at 2 MHz; above 30 there is none.
    known = {tuple(map(int, text.split()[-2:])): got for text, (got,) in zip(lines, ask(lines), strict=True)}

    def between(f, angle):
        m, el = int(f), int(angle)
        x, y = f - m, angle - el
        low, high = (known[m, e] + x * (known[min(m + 1, 30), e] - known[m, e]) for e in (el, min(el + 1, 90)))
        return low + y * (high - low)

    for f, angle, gain in gains:
        # The angle is printed in tenths.
        may = [between(f, max(angle + k / 100, 0)) for k in range(-5, 6)]
        assert min(may) - 0.06 <= gain <= max(may) + 0.06


def test_dipole_and_vertical_against_iongain(ask):
    gains = CASES["ionGain"]["gains"]
    lines = [f"gain {kind} {height or 10} 0 0 0 {er} {sigma} {off} {mhz} {el}" for kind, er, sigma, mhz, el, off, height, _ in gains]
    assert len(gains) > 200 and all(abs(got - g[-1]) < 0.01 for g, (got,) in zip(gains, ask(lines), strict=True))


def test_the_other_antennas(ask):
    def gain(kind, off=0, height=15.0, over=0.0, back=0.0, loss=0.0, ground="13 0.005", mhz=14, el=5):
        return ask([f"gain {kind} {height} {over} {back} {loss} {ground} {off} {mhz} {el}"])[0][0]

    dipole = gain("dipole")
    front, behind = gain("beam", over=6, back=20), gain("beam", 180, over=6, back=20)
    assert front - dipole == pytest.approx(6, abs=0.01) and front - behind == pytest.approx(20, abs=0.01)
    around = [gain("beam", off, over=6, back=20) for off in range(0, 91, 15)]
    assert around == sorted(around, reverse=True)
    assert gain("loop") - dipole == pytest.approx(1, abs=0.01)
    assert gain("skyloop", 0) == gain("skyloop", 77)
    # What physics says of a perfect ground.
    assert gain("vertical", ground="1 1e6", el=1) + 0.58 == pytest.approx(5.15, abs=0.05)
    assert gain("magnetic", height=0.01, ground="1 1e6", el=1) == pytest.approx(4.77, abs=0.05)
    assert gain("magnetic", loss=3) == pytest.approx(gain("magnetic") - 3, abs=0.001)


@pytest.fixture(scope="module")
def program(tmp_path_factory):
    return build(ROOT / "native" / "piscu-voacap.c", tmp_path_factory.mktemp("voacap") / "piscu-voacap.exe")


def records(program, *args, step=10):
    done = subprocess.run([str(program), str(DATA), f"step={step}", *args], capture_output=True, check=True)
    size = 1 + 360 // step
    assert len(done.stdout) % size == 0
    return {done.stdout[i]: done.stdout[i + 1 : i + size] for i in range(0, len(done.stdout), size)}


@pytest.mark.parametrize("args", [(), ("long=1", "antenna=beam", "toward=300", "power=1000", "snr=10", "hour=8"), ("lat=90", "lon=0"), ("lat=-90", "month=7"), ("lat=0", "lon=180", "antenna=vertical", "mhz=3.65"), ("mhz=30",)])
def test_the_whole_world(program, args):
    world = records(program, *args)
    assert sorted(world) == list(range(19))
    assert len(set(world[0])) == len(set(world[18])) == 1  # a pole is one place
    assert max(map(max, world.values())) > 0


def test_parts_are_the_whole(program):
    world = records(program, "lat=52", "lon=5", "antenna=beam", "toward=90")
    parts = [records(program, "lat=52", "lon=5", "antenna=beam", "toward=90", f"part={i}", "parts=3") for i in range(3)]
    assert [sorted(p) for p in parts] == [list(range(i, 19, 3)) for i in range(3)]
    assert parts[0] | parts[1] | parts[2] == world  # nothing stays behind of the place before


def test_a_beam_has_a_front(program):
    east, west = (records(program, "lat=52", "lon=5", "antenna=beam", "gain=8", "power=10", "snr=40", f"toward={t}") for t in (90, 270))
    america = [(r, c) for r in range(12, 15) for c in range(7, 11)]
    assert sum(west[r][c] for r, c in america) > sum(east[r][c] for r, c in america)


@pytest.mark.parametrize("wrong", ["mhz=1.8", "mhz=50", "mhz=nan", "step=7", "month=0", "month=1.5", "part=1", "antenna=yagi", "foo=1", "lat", "lat=", "power=1x", "long=2"])
def test_wrong_questions(program, wrong):
    done = subprocess.run([str(program), str(DATA), wrong], capture_output=True)
    assert done.returncode == 2 and not done.stdout and b"wrong" in done.stderr


def test_damaged_coefficients(program, tmp_path):
    (tmp_path / "short").write_bytes(DATA.read_bytes()[:-1])
    for name in ("short", "none"):
        assert subprocess.run([str(program), str(tmp_path / name)], capture_output=True).returncode == 1
    assert math.isclose(DATA.stat().st_size, 556608)
