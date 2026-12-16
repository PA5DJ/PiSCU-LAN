"""The Pi 5's ACC scope reader.

The PIO program is taken from ``native/piscu-acc-pio.c`` and run word by word
on a simulated scope signal, so this tests the instructions the Pi gets.
The wiring is that of a Pi 3 or 4: clock and data, no CS.
"""

import asyncio
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from piscu_lan.protocol.messages import find_spectrum_end, scope_main_row, scope_sub_row
from piscu_lan.scope.acc_pcm import FrameFinder
from piscu_lan.scope import AccPioScope
from piscu_lan.scope.acc_pio import HelperScope, describe_acc_frame

ROOT = Path(__file__).parents[1]
DATA = Path(__file__).parent / "data"
FTDX101_FRAME = (DATA / "ftdx101-frame.bin").read_bytes()


def ftdx10_frames():
    """The capture is 'YA' packets: type, flags, length, sequence, payload."""
    data, frames = (DATA / "ftdx10-ton-1k-excerpt.bin").read_bytes(), []
    while data:
        n = int.from_bytes(data[4:6], "little")
        if data[2:3] == b"F":
            frames.append(data[8 : 8 + n])
        data = data[8 + n :]
    return frames


# --------------------------------------------------------------- PIO program

SOURCE = (ROOT / "native" / "piscu-acc-pio.c").read_text()


def program(name):
    """The words of the helper's PIO program."""
    block = SOURCE.split(f"{name}[] = {{", 1)[1].split("};", 1)[0]
    return [int(w, 16) for w in re.findall(r"^\s+(0x[0-9a-f]{4}), /\*", block, re.MULTILINE)]


STREAM_PROGRAM = program("stream_instructions")
DATA_PIN, CLOCK_PIN = 1, 4
MASK = 0xFFFFFFFF


class Pio:
    """One state machine with the settings of the helper: IN left, OUT right, autopush at 32."""

    def __init__(self, program):
        self.program = program
        self.pc = self.x = self.y = self.isr = self.osr = self.count = 0
        self.fifo = []

    def step(self, pins):
        word = self.program[self.pc]
        op, kind, arg = word >> 13, word >> 5 & 7, word & 31
        assert word >> 8 & 31 == 0, "no delays or side-set in this program"
        next_pc = (self.pc + 1) % len(self.program)
        if op == 0:  # jmp
            if kind == 0:
                taken = True
            elif kind == 2:
                taken, self.x = self.x != 0, self.x - 1 & MASK
            elif kind == 4:
                taken, self.y = self.y != 0, self.y - 1 & MASK
            elif kind == 6:
                taken = bool(pins & CLOCK_PIN)
            else:
                raise NotImplementedError(hex(word))
            if taken:
                next_pc = arg
        elif op == 1:  # wait on an input pin
            assert kind & 3 == 1
            if bool(pins >> arg & 1) != bool(kind & 4):
                return
        elif op == 2:  # in
            n = arg or 32
            value = {0: pins, 2: self.y, 3: 0}[kind]
            self.isr = (self.isr << n | value & (1 << n) - 1) & MASK
            self.count += n
            if self.count >= 32:
                self.fifo.append(self.isr)
                self.isr = self.count = 0
        elif op == 3:  # out
            n = arg or 32
            value, self.osr = self.osr & (1 << n) - 1, self.osr >> n
            if kind == 2:
                self.y = value
            else:
                assert kind == 3
        elif op == 5:  # mov
            assert word >> 3 & 3 == 0
            value = {0: pins, 1: self.x, 3: 0, 6: self.isr}[word & 7]
            if kind == 6:
                self.isr, self.count = value, 0
            else:
                setattr(self, {1: "x", 2: "y", 7: "osr"}[kind], value)
        elif op == 7:  # set
            setattr(self, {1: "x", 2: "y"}[kind], arg)
        else:
            raise NotImplementedError(hex(word))
        self.pc = next_pc


HALF_BIT = 12  # steps per half clock; on the Pi it is about 50 (200 MHz against 2 MHz)


def play(pio, level, steps):
    for _ in range(steps):
        pio.step(level)


def test_program_fits_and_has_no_gaps():
    assert len(STREAM_PROGRAM) == 4  # RP1 has room for 32


# ------------------------------------------- every bit, and the frames found in them


def send_bits(pio, data, byte_pause=0, frame_pause=0, idle=CLOCK_PIN, drop=None):
    """As the radio may send it without CS: optional pauses after each byte and after the frame,
    the clock resting at ``idle``. ``drop``: the bit whose clock pulse the Pi misses."""
    every = [b >> i & 1 for b in data for i in range(7, -1, -1)]
    for i, bit in enumerate(every):
        play(pio, CLOCK_PIN | bit, HALF_BIT)  # the data is set while the clock is high
        play(pio, bit | (CLOCK_PIN if i == drop else 0), HALF_BIT)  # and taken when it falls
        if byte_pause and i % 8 == 7:
            play(pio, idle, byte_pause)
    play(pio, idle, frame_pause)


def stream_bytes(pio):
    """As the helper writes them: each word big-endian, the first bit on top."""
    return b"".join(w.to_bytes(4, "big") for w in pio.fifo)


@pytest.mark.parametrize(
    "how",
    [{"byte_pause": 300}, {}, {"frame_pause": 3000, "idle": 0}, {"frame_pause": 3000}],
    ids=["byte pauses", "no pauses", "clock low between frames", "clock high between frames"],
)
def test_without_cs_every_bit_and_the_frames_are_found(how):
    a, b, c = ftdx10_frames()  # the capture has three
    pio = Pio(STREAM_PROGRAM)
    send_bits(pio, a[1234:], **how)  # the radio was already sending
    for f in (b, c, a, b):
        send_bits(pio, f, **how)
    finder = FrameFinder(swap=False)
    found = []
    data = stream_bytes(pio)
    for i in range(0, len(data), 1000):
        found += finder.feed(data[i : i + 1000])
    # The last one is only passed on once the next one is in its place.
    assert found == [b, c, a] and finder.resyncs == 0


def test_without_cs_a_missed_clock_costs_frames_not_a_wrong_one():
    frames = ftdx10_frames() * 3
    pio = Pio(STREAM_PROGRAM)
    for i, f in enumerate(frames):
        send_bits(pio, f, byte_pause=300, drop=5000 if i == 3 else None)
    finder = FrameFinder(swap=False)
    found = finder.feed(stream_bytes(pio))
    assert set(found) <= set(frames) and 3 <= len(found) <= len(frames) - 3 and finder.resyncs >= 1


# ------------------------------------------------- the helper around the PIO

CC = os.environ.get("CC", "").split() or [c for c in [shutil.which("cc")] if c]


@pytest.fixture(scope="module")
def helper(tmp_path_factory):
    """The C program, compiled with a stand-in for piolib."""
    if not CC:
        pytest.skip("needs a C compiler")
    folder = tmp_path_factory.mktemp("helper")
    exe = folder / "helper.exe"
    args = ["-Wall", "-Werror", "-O1", "-I", str(ROOT / "tests/piolib"), "-o", str(exe), str(ROOT / "native/piscu-acc-pio.c")]
    subprocess.run([*CC, *args], check=True)

    def run(words, *args):
        words = words[: len(words) // 1032 * 1032]
        (folder / "dma").write_bytes(struct.pack(f"={len(words)}I", *words))
        env = {**os.environ, "PISCU_TEST_DMA": str(folder / "dma")}
        done = subprocess.run([str(exe), *args], env=env, capture_output=True)
        return done.stdout, done.stderr.decode()

    return run


def test_helper_passes_on_every_bit(helper):
    words = [*range(0x01020304, 0x01020304 + 1032 * 3)]
    out, log = helper(words)
    assert out == struct.pack(f">{len(words)}I", *words)  # in the order the bits came
    assert "GPIO 20 (data), 18 (clock)" in log and "receiving" in log


def test_helper_refuses_bad_arguments(helper):
    assert "usage" in helper([], "-x")[1]
    assert "usage" in helper([], "-g", "23")[1]  # the old wiring with CS is gone


# --------------------------------------------------------------- the frames


def test_ftdx10_frame_layout():
    """FTDX10: main row 0-849, no sub receiver (850-1699 zero), data ends at 3049."""
    frame = ftdx10_frames()[0]
    main = scope_main_row(frame)
    assert len(main) == 850
    assert not any(scope_sub_row(frame))
    assert not any(frame[3050:])
    assert 150 < sorted(main)[425] < 240  # noise floor (inverted)
    assert min(main) < 120  # the AM carrier
    # The spec's marker heuristic stops at the empty sub row: why it can't be used.
    assert find_spectrum_end(frame) == 850
    assert describe_acc_frame(frame).startswith("FTDX10  VFO 0.863000 MHz")


def test_ftdx101_frame_layout():
    """FTDX101: main and sub rows, byte 1700 (AF-FFT DC) is the 0x01 'marker'."""
    assert any(scope_sub_row(FTDX101_FRAME))
    assert FTDX101_FRAME[1700] == 0x01
    assert find_spectrum_end(FTDX101_FRAME) == 1700
    assert describe_acc_frame(FTDX101_FRAME).startswith("FTDX101")


# --------------------------------------------------------------- the source

FAKE_HELPER = """
import sys
sys.stderr.write("receiving\\n")
for i in range(3):
    sys.stdout.buffer.write(bytes([i]) * 4096)
sys.stdout.buffer.write(b"half a frame")
"""


def test_source_passes_frames_on_and_restarts_the_helper(caplog):
    caplog.set_level("INFO")

    async def main():
        got = []
        src = HelperScope([sys.executable, "-c", FAKE_HELPER], max_fps=0, retry=0.02)
        await src.start(got.append)
        for _ in range(500):
            if len(got) >= 6:
                break
            await asyncio.sleep(0.02)
        await src.stop()
        return got

    got = asyncio.run(main())
    assert got[:6] == [bytes([i]) * 4096 for i in (0, 1, 2)] * 2
    assert "receiving" in caplog.text


def test_missing_helper_is_reported_once(caplog):
    async def main():
        src = AccPioScope(retry=0.01, command=["/no/such/piscu-acc-pio"])
        await src.start(lambda f: None)
        await asyncio.sleep(0.2)
        await src.stop()

    asyncio.run(main())
    assert caplog.text.count("piscu-acc-pio:") == 1


def test_bad_transform_rejected():
    with pytest.raises(ValueError):
        AccPioScope(transform="nope")
