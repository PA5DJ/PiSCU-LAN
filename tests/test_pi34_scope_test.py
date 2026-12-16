"""tools/pi34-scope-test, with real frames in the form the audio port of a Pi 3 or 4 would give them."""

import importlib.util
import shutil
import subprocess
from pathlib import Path

import pytest

from test_acc_pio import FTDX101_FRAME, ROOT, ftdx10_frames

spec = importlib.util.spec_from_file_location("pi34", ROOT / "tools" / "pi34-scope-test" / "pi34_scope_test.py")
pi34 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pi34)

SETS = {"ftdx10": ftdx10_frames() * 4, "ftdx101": [FTDX101_FRAME] * 12}


def stream(frames):
    return "".join(f"{byte:08b}" for frame in frames for byte in frame)


def recorded(bits, skip=0):
    """Bits to 16-bit words, the first bit on top, and those little-endian in memory."""
    bits = bits[skip:]
    words = [bits[i : i + 16] for i in range(0, len(bits) // 32 * 32, 16)]
    return b"".join(int(w, 2).to_bytes(2, "little") for w in words)


@pytest.mark.parametrize("radio", SETS)
@pytest.mark.parametrize("skip", [0, 1, 7, 16, 12345, 32767])
def test_finds_the_frames_wherever_the_recording_starts(radio, skip):
    frames = SETS[radio]
    found, lost = pi34.find_frames(pi34.to_bits(recorded(stream(frames), skip)))
    assert lost == 0
    assert len(found) >= len(frames) - 3
    assert set(found) <= set(frames)


@pytest.mark.parametrize("zeros", [1, 2, 20])
def test_strong_signal_at_the_left_edge(zeros):
    """The scope row is inverted, so the strongest signal is a zero."""
    frames = [bytes(zeros) + f[zeros:] for f in SETS["ftdx10"]]
    found, lost = pi34.find_frames(pi34.to_bits(recorded(stream(frames), 99)))
    assert lost == 0 and len(found) >= 9 and set(found) <= set(frames)


def test_a_missed_clock_costs_a_few_frames_but_gives_no_wrong_one():
    frames = SETS["ftdx10"]
    bits = stream(frames)
    at = 5 * pi34.FRAME_BITS + 1000
    found, lost = pi34.find_frames(pi34.to_bits(recorded(bits[:at] + bits[at + 1 :], 99)))
    assert 1 <= lost <= 3 and set(found) <= set(frames)


def test_verdicts(tmp_path, capsys):
    good = recorded(stream(SETS["ftdx10"]), 5)
    assert pi34.judge(good, None)[0] == "good"
    assert "FTDX10, 0.863000 MHz" in capsys.readouterr().out
    assert pi34.judge(b"", 0.0)[0] == "no-clock"
    assert pi34.judge(bytes(100_000), 1.0)[0] == "no-data"
    assert pi34.judge(b"\xff" * 100_000, 1.0)[0] == "no-data"
    assert pi34.judge(b"\x5a\x33" * 50_000, 1.0)[0] == "no-frames"
    (tmp_path / "x.raw").write_bytes(good)
    assert pi34.main(["--file", str(tmp_path / "x.raw"), "--out", str(tmp_path)]) == 0
    assert (tmp_path / "scope.png").read_bytes().startswith(b"\x89PNG")


def test_only_on_the_right_pi(tmp_path):
    model = tmp_path / "model"
    for name, ok in [("Raspberry Pi 4 Model B Rev 1.5", True), ("Raspberry Pi 3 Model B Plus Rev 1.3", True),
                     ("Raspberry Pi Zero 2 W Rev 1.0", True), ("Raspberry Pi 5 Model B Rev 1.0", False)]:
        model.write_bytes(name.encode() + b"\0")
        if ok:
            assert pi34.check_pi(model) == name
        else:
            with pytest.raises(SystemExit, match="Raspberry Pi 5"):
                pi34.check_pi(model)


@pytest.mark.skipif(not shutil.which("dtc"), reason="needs the device tree compiler")
@pytest.mark.parametrize("edge", ["falling", "rising"])
def test_overlay_compiles(edge, tmp_path):
    source = tmp_path / "x.dts"
    source.write_text(pi34.overlay_source(edge))
    subprocess.run(["dtc", "-@", "-I", "dts", "-O", "dtb", "-o", str(tmp_path / "x.dtbo"), str(source)], check=True)
