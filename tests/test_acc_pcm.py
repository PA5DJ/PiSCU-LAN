"""The scope through the audio port of a Pi 3, 4 or Zero 2 W, and how each Pi is wired.

The frames are real ones, recorded as the audio port gives them; the frame
finder must agree with tools/pi34-scope-test, which worked on a real Pi 3 B+ and Pi 4.
"""

import asyncio
import random
import re
import shutil
import subprocess
import sys
import tomllib

import pytest

from piscu_lan import detect
from piscu_lan.config import ConfigError, parse
from piscu_lan.daemon import make_scope
from piscu_lan.scope import AccPcmScope, AccPioScope
from piscu_lan.scope.acc_pcm import FRAME_BITS, FrameFinder
from test_acc_pio import ROOT
from test_pi34_scope_test import SETS, pi34, recorded, stream


def find_all(raw: bytes, chunk: int | None = None, seed: int = 1) -> tuple[list[bytes], FrameFinder]:
    finder, found, rng, at = FrameFinder(), [], random.Random(seed), 0
    while at < len(raw):
        n = chunk or rng.randint(1, 20000)
        found += finder.feed(raw[at : at + n])
        at += n
    return found, finder


@pytest.mark.parametrize("radio", SETS)
@pytest.mark.parametrize("skip", [0, 1, 7, 16, 12345, 32767])
@pytest.mark.parametrize("chunk", [None, 4096, 65536])
def test_finds_the_same_frames_as_the_tested_tool(radio, skip, chunk):
    raw = recorded(stream(SETS[radio]), skip)
    expected, _ = pi34.find_frames(pi34.to_bits(raw))
    found, finder = find_all(raw, chunk)
    assert found == expected and finder.resyncs == 0
    assert len(found) >= len(SETS[radio]) - 3


@pytest.mark.parametrize("zeros", [1, 2, 20])
def test_strong_signal_at_the_left_edge(zeros):
    frames = [bytes(zeros) + f[zeros:] for f in SETS["ftdx10"]]
    found, _ = find_all(recorded(stream(frames), 99))
    assert len(found) >= 9 and set(found) <= set(frames)


@pytest.mark.parametrize("change", ["missed", "doubled"])
def test_a_wrong_clock_costs_a_few_frames_but_gives_no_wrong_one(change):
    frames = SETS["ftdx10"] * 2
    bits = stream(frames)
    at = 5 * FRAME_BITS + 1000
    bits = bits[:at] + bits[at + 1 :] if change == "missed" else bits[:at] + bits[at] + bits[at:]
    found, finder = find_all(recorded(bits, 99))
    assert set(found) <= set(frames)
    assert len(frames) - 6 <= len(found) <= len(frames) - 2
    assert finder.resyncs >= 1


def test_noise_gives_nothing_and_little_memory():
    rng = random.Random(5)
    finder = FrameFinder()
    for _ in range(50):
        assert finder.feed(rng.randbytes(65536)) == []
        assert len(finder.buf) < 2 * 4096
    assert finder.feed(bytes(200_000)) == [] and len(finder.buf) < 4 * 4096


def test_memory_stays_small_while_reading():
    finder = FrameFinder()
    raw = recorded(stream(SETS["ftdx10"] * 3))
    for at in range(0, len(raw), 8192):
        finder.feed(raw[at : at + 8192])
        assert len(finder.buf) < 3 * 4096


# --------------------------------------------------------------- the source


def fake_arecord(raw: bytes, folder) -> list[str]:
    """Writes the recording in pieces, as arecord would, then stops."""
    (folder / "rec.raw").write_bytes(raw)
    code = "import sys\ndata = open(sys.argv[1], 'rb').read()\nfor i in range(0, len(data), 3000):\n    sys.stdout.buffer.write(data[i:i + 3000])\n"
    return [sys.executable, "-c", code, str(folder / "rec.raw")]


def test_source_passes_the_frames_on(tmp_path):
    frames = SETS["ftdx101"]
    command = fake_arecord(recorded(stream(frames), 3), tmp_path)

    async def main():
        got = []
        src = AccPcmScope(max_fps=0, retry=10, command=command)
        await src.start(got.append)
        for _ in range(250):
            if len(got) >= len(frames) - 3:
                break
            await asyncio.sleep(0.02)
        await src.stop()
        return got

    got = asyncio.run(main())
    assert len(got) >= len(frames) - 3 and set(got) <= set(frames)


def test_without_the_sound_card_it_says_what_to_do(tmp_path, caplog):
    cards = tmp_path / "cards"
    cards.write_text(" 0 [Headphones     ]: bcm2835_headphonbcm2835 Headphones - bcm2835 Headphones\n")

    async def main():
        src = AccPcmScope(retry=0.01, cards_file=cards)
        await src.start(lambda f: None)
        await asyncio.sleep(0.1)
        await src.stop()

    asyncio.run(main())
    assert caplog.text.count("Restart the Pi") == 1


# ----------------------------------------------------------- which Pi, which pins

MODELS = {
    "Raspberry Pi 5 Model B Rev 1.0": "pio",
    "Raspberry Pi 500 Rev 1.0": "pio",
    "Raspberry Pi Compute Module 5 Rev 1.0": "pio",
    "Raspberry Pi 4 Model B Rev 1.1": "pcm",
    "Raspberry Pi 400 Rev 1.0": "pcm",
    "Raspberry Pi Compute Module 4 Rev 1.0": "pcm",
    "Raspberry Pi 3 Model B Plus Rev 1.3": "pcm",
    "Raspberry Pi 3 Model A Plus Rev 1.0": "pcm",
    "Raspberry Pi Zero 2 W Rev 1.0": "pcm",
    "Raspberry Pi Zero W Rev 1.1": "",
    "Raspberry Pi 2 Model B Rev 1.1": "",
    "": "",
}


@pytest.mark.parametrize("model", MODELS)
def test_each_pi_has_its_method(model, tmp_path):
    file = tmp_path / "model"
    file.write_bytes(model.encode() + b"\0")
    assert detect.pi_model(file) == model
    assert detect.scope_method(model) == MODELS[model]
    assert detect.acc_method("auto", model) == (MODELS[model] or "pio")
    assert detect.acc_method("pcm", model) == "pcm"


def test_bluetooth_only_with_an_adapter(tmp_path):
    folder = tmp_path / "bluetooth"
    assert not detect.has_bluetooth(folder)  # no Bluetooth at all in Linux
    folder.mkdir()
    assert not detect.has_bluetooth(folder)
    (folder / "hci0").mkdir()
    assert detect.has_bluetooth(folder)


def test_pi5_reads_the_same_wiring_as_a_pi3():
    scope = make_scope(parse(tomllib.loads('[scope]\nsource = "acc"\nmethod = "pio"\n')).scope)
    assert type(scope) is AccPioScope and scope.command[1:] == [] and not scope.finder.swap
    # What an older version wrote for a Pi 5 does no harm.
    old = parse(tomllib.loads('[scope]\nsource = "acc"\nmethod = "pio"\ngpio = 23\npins = "pi5"\n'))
    assert type(make_scope(old.scope)) is AccPioScope


def test_no_model_file_is_no_pi(tmp_path):
    assert detect.pi_model(tmp_path / "none") == ""


def test_one_wiring_for_every_pi():
    pcm = dict((signal, pi) for signal, _, pi in detect.scope_wiring())
    assert pcm == {"Clock": "pin 12 (GPIO 18)", "Data (DATA2)": "pin 38 (GPIO 20)", "CS": "not connected",
                   "Ground, no resistor": "pin 14 (GND)"}
    # The same as the tested tool tells.
    readme = (ROOT / "tools/pi34-scope-test/README.md").read_text("utf-8")
    assert "**12** (GPIO 18)" in readme and "**38** (GPIO 20)" in readme and "**14** (GND)" in readme
    # All three on the outer row (even pins), the ground right beside the clock.
    assert all(int(pi.split()[1]) % 2 == 0 for pi in pcm.values() if pi.startswith("pin"))


def test_ready_when_the_overlay_made_the_sound_card(tmp_path):
    cards = tmp_path / "cards"
    cards.write_text(" 0 [Headphones     ]: bcm2835_headphonbcm2835 Headphones - bcm2835 Headphones\n")
    assert not detect.scope_ready("pcm", cards)[0]
    cards.write_text(cards.read_text() + " 1 [piscuscope     ]: simple-card - piscuscope\n                      piscuscope\n")
    assert detect.scope_ready("pcm", cards)[0]
    # It is no USB sound card, so never taken for the radio's audio.
    cards.write_text(cards.read_text() + " 2 [CODEC          ]: USB-Audio - USB Audio CODEC\n")
    assert detect.find_audio_device(cards) == "plughw:CARD=CODEC,DEV=0"
    assert "Raspberry Pi 3, 4, 5" in detect.scope_ready("", cards)[1]


def test_config_and_daemon_choose_the_reader():
    cfg = parse(tomllib.loads('[scope]\nsource = "acc"\nmethod = "pcm"\n'))
    assert cfg.scope.method == "pcm" and isinstance(make_scope(cfg.scope), AccPcmScope)
    cfg = parse(tomllib.loads('[scope]\nsource = "acc"\nmethod = "pio"\n'))
    assert type(make_scope(cfg.scope)) is AccPioScope
    assert parse({}).scope.method == "auto"
    with pytest.raises(ConfigError):
        parse(tomllib.loads('[scope]\nmethod = "spi"\n'))


# ------------------------------------------------------------------ the overlay

OVERLAY = ROOT / "deploy" / "piscu-scope-overlay.dts"


def statements(dts: str) -> list[str]:
    return [line.strip() for line in dts.splitlines() if line.strip() and not line.strip().startswith("//")]


def test_overlay_is_the_one_that_was_tested():
    assert statements(OVERLAY.read_text()) == statements(pi34.overlay_source("falling"))
    assert f'name = "{detect.PCM_CARD}"' in OVERLAY.read_text()


@pytest.mark.skipif(not shutil.which("dtc"), reason="needs the device tree compiler")
def test_overlay_compiles(tmp_path):
    subprocess.run(["dtc", "-q", "-@", "-I", "dts", "-O", "dtb", "-o", str(tmp_path / "x.dtbo"), str(OVERLAY)], check=True)


@pytest.mark.skipif(not shutil.which("bash") or sys.platform == "win32", reason="needs bash")
@pytest.mark.parametrize("scope", ["pcm", "both", "pio"])
def test_installer_puts_the_overlay_in_config_txt_once(tmp_path, scope):
    script = (ROOT / "deploy" / "install.sh").read_text("utf-8")
    function = "\n".join(re.search(rf"^{name}\(\) \{{.*?^\}}$", script, re.MULTILINE | re.DOTALL).group(0) for name in ("boot_part", "scope_overlay", "fan_overlay"))
    boot = tmp_path / "boot"
    (boot / "overlays").mkdir(parents=True)
    (boot / "config.txt").write_text("dtparam=audio=on\n[all]\nenable_uart=1")  # no line end at the end
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "dtc").write_text('#!/bin/sh\nwhile [ "$1" != -o ]; do shift; done\necho dtbo > "$2"\n')
    (fake / "dtc").chmod(0o755)
    test = f'set -eu\nBOOT={boot}\nWORK={tmp_path}\nIMAGE=1\nOVERLAY=piscu-scope\nCARD=piscuscope\n{function}\n'
    test += f"for i in 1 2 3; do scope_overlay {ROOT} {scope}; done\n"
    subprocess.run(["bash", "-c", test], check=True, env={"PATH": f"{fake}:/usr/bin:/bin"})
    config = (boot / "config.txt").read_text()
    # A Pi that loses its power while this file is written does not start any more: what is right already is left alone.
    both = test + f"fan_overlay; stat -c '%i %y' {boot}/config.txt; scope_overlay {ROOT} {scope}; fan_overlay; stat -c '%i %y' {boot}/config.txt\n"
    before, after = subprocess.run(["bash", "-c", both], check=True, env={"PATH": f"{fake}:/usr/bin:/bin"}, capture_output=True, text=True).stdout.splitlines()
    assert before == after and not (boot / "config.txt.new").exists() and (boot / "config.txt").read_text().startswith(config)
    if scope == "pio":
        assert config == "dtparam=audio=on\n[all]\nenable_uart=1" and not (boot / "overlays/piscu-scope.dtbo").exists()
        return
    assert (boot / "overlays/piscu-scope.dtbo").read_text() == "dtbo\n"
    assert config == (
        "dtparam=audio=on\n[all]\nenable_uart=1\n# PiSCU-LAN: the scope through the audio port\n"
        "[pi3]\ndtoverlay=piscu-scope\n[pi4]\ndtoverlay=piscu-scope\n[pi02]\ndtoverlay=piscu-scope\n[all]\n# PiSCU-LAN end\n"
    )
