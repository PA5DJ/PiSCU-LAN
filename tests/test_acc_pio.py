"""The Pi 5's ACC scope reader.

The PIO program is taken from ``native/piscu-acc-pio.c`` and run word by word
on a simulated scope signal, so this tests the instructions the Pi gets.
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
from piscu_lan.scope.acc_pio import AccPioScope, describe_acc_frame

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
    """The words of one of the helper's PIO programs."""
    block = SOURCE.split(f"{name}[] = {{", 1)[1].split("};", 1)[0]
    return [int(w, 16) for w in re.findall(r"^\s+(0x[0-9a-f]{4}), /\*", block, re.MULTILINE)]


PROGRAM = program("acc_instructions")
GAP_PROGRAM = program("gap_instructions")  # wired as a Pi 3 or 4: no CS
DATA_PIN, CS_PIN, CLOCK_PIN = 1, 2, 4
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


IDLE = CS_PIN | CLOCK_PIN
HALF_BIT = 12  # steps per half clock; on the Pi it is about 50 (200 MHz against 2 MHz)


def play(pio, level, steps):
    for _ in range(steps):
        pio.step(level)


def send(pio, data, bits=None, skip=0):
    """A frame as the radio sends it in SPI mode 2."""
    every = [b >> i & 1 for b in data for i in range(7, -1, -1)][skip:bits]
    if not skip:
        play(pio, CLOCK_PIN | every[0], HALF_BIT)
    for i, bit in enumerate(every):
        play(pio, bit, HALF_BIT)
        play(pio, CLOCK_PIN | (every[i + 1] if i + 1 < len(every) else 0), HALF_BIT)
    play(pio, IDLE, 5000 if bits is None else 80000)


def transfers(pio):
    """What DMA delivers: 4096 bytes, and True or how many bits are missing."""
    assert len(pio.fifo) % 1032 == 0
    for i in range(0, len(pio.fifo), 1032):
        words = pio.fifo[i : i + 1032]
        assert len(set(words[1024:])) == 1
        assert words[-1] == MASK or words[-1] < 32768
        yield b"".join(w.to_bytes(4, "big") for w in words[:1024]), words[-1] == MASK or words[-1] + 1


def test_program_fits_and_has_no_gaps():
    assert len(PROGRAM) == 24  # RP1 has room for 32
    assert len(GAP_PROGRAM) == 24


def test_pio_reads_real_frames():
    frames = ftdx10_frames()[:2]
    pio = Pio(PROGRAM)
    play(pio, IDLE, 100)
    for f in frames:
        send(pio, f)
    assert list(transfers(pio)) == [(f, True) for f in frames]


def test_pio_recovers_from_short_frames_and_a_late_start():
    """Started halfway a frame; then a cut frame. The next ones are right again."""
    good = ftdx10_frames()[0]
    pio = Pio(PROGRAM)
    send(pio, good, skip=20000)  # nothing: it waits for CS to go high first
    assert pio.fifo == []
    send(pio, good, bits=10005)
    send(pio, good)
    first, second = transfers(pio)
    assert first[1] == 32768 - 10005 and first[0][:1250] == good[:1250] and not any(first[0][1251:])
    assert second == (good, True)


def test_pio_ignores_lines_that_stay_low():
    """Radio off: CS and clock may drop to 0 V."""
    pio = Pio(PROGRAM)
    play(pio, 0, 5000)
    assert pio.fifo == []
    play(pio, IDLE, 80000)
    send(pio, ftdx10_frames()[0])
    assert [good for _, good in transfers(pio)][-1] is True


@pytest.mark.parametrize("bits", [1, 32767])
def test_pio_counts_the_missing_bits(bits):
    pio = Pio(PROGRAM)
    play(pio, IDLE, 100)
    send(pio, ftdx10_frames()[0], bits=bits)
    assert [missing for _, missing in transfers(pio)] == [32768 - bits]


# ------------------------------------- without CS, on the pins of a Pi 3 or 4

PAUSE = 140_000  # steps of clock high between frames: 3.5 ms on the Pi would be 700 000
BYTE_PAUSE = 1_000  # after every 8 clock pulses: about 5 us


def send_bytes(pio, data, skip_bits=0, drop=None):
    """As the radio sends it, without CS: a pause after every byte, a long one after the frame.
    ``drop``: the bit whose clock pulse the Pi misses."""
    every = [b >> i & 1 for b in data for i in range(7, -1, -1)]
    for i, bit in enumerate(every):
        if i < skip_bits:
            continue
        if i == drop:
            play(pio, CLOCK_PIN | bit, 2 * HALF_BIT)
        else:
            play(pio, bit, HALF_BIT)
            play(pio, CLOCK_PIN | bit, HALF_BIT)
        if i % 8 == 7:
            play(pio, CLOCK_PIN, BYTE_PAUSE)
    play(pio, CLOCK_PIN, PAUSE)


def gap_transfers(pio):
    """Frames as DMA delivers them; the status words are always all ones."""
    assert len(pio.fifo) % 1032 == 0
    out = []
    for i in range(0, len(pio.fifo), 1032):
        words = pio.fifo[i : i + 1032]
        assert words[1024:] == [MASK] * 8
        out.append(b"".join(w.to_bytes(4, "big") for w in words[:1024]))
    return out


def ends_right(frame):
    """As the helper checks it: the zeros every frame ends with."""
    return not any(frame[-240 * 4 :])


def test_without_cs_the_pause_marks_the_frames():
    frames = ftdx10_frames()[:2]
    pio = Pio(GAP_PROGRAM)
    play(pio, CLOCK_PIN, PAUSE)
    for f in frames:
        send_bytes(pio, f)
    assert gap_transfers(pio) == frames and all(ends_right(f) for f in frames)


def test_without_cs_a_start_halfway_waits_for_the_pause():
    good = ftdx10_frames()[0]
    pio = Pio(GAP_PROGRAM)
    send_bytes(pio, good, skip_bits=20000)  # radio was already sending: nothing yet
    assert pio.fifo == []
    send_bytes(pio, good)
    assert gap_transfers(pio) == [good]


def test_without_cs_a_missed_clock_spoils_two_frames_that_the_helper_refuses():
    a, b, c = ftdx10_frames()[:3]
    pio = Pio(GAP_PROGRAM)
    play(pio, CLOCK_PIN, PAUSE)
    send_bytes(pio, a, drop=5000)
    send_bytes(pio, b)
    send_bytes(pio, c)
    got = gap_transfers(pio)
    # The spoiled one takes the start of the next frame: it does not end in zeros.
    assert not ends_right(got[0]) and got[-1] == c and all(ends_right(f) == (f in (b, c)) for f in got)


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
        out = done.stdout
        assert len(out) % 4096 == 0
        return [out[i : i + 4096] for i in range(0, len(out), 4096)], done.stderr.decode()

    return run


def dma(frame, missing=0):
    return [*struct.unpack(">1024I", frame), *[missing - 1 & MASK] * 8]


def test_helper_passes_on_good_frames_only(helper):
    a, b, c = ftdx10_frames()[:3]
    frames, log = helper(dma(a) + dma(b, missing=5) + dma(c))
    assert frames == [a, c] and "in step" not in log


@pytest.mark.parametrize("old", [8, 3, 600])
def test_helper_gets_in_step_by_itself(helper, old):
    """Seen on a real Pi 5: 8 old words come first, so that every frame seemed short."""
    a, b, c = ftdx10_frames()[:3]
    silent = b"\xff" * 850 + bytes(850) + b"\xff" * 1200 + b[2900:]  # looks like status words
    words = [0x12345678] * old
    for f in (a, b, silent, c, a, b, c):
        words += dma(f)
    frames, log = helper(words)
    assert frames == [a, b, silent, c, a, b], log
    assert log.count("in step") == 1
    frames, _ = helper(words[:-2064] + dma(a, missing=1) + dma(b) + dma(c) + dma(a))
    assert frames == [a, b, silent, c, a, b, c]


def test_helper_without_cs_refuses_frames_out_of_step(helper):
    a, b, c = ftdx10_frames()[:3]
    shifted = a[1:] + b[:1]  # as a missed clock pulse leaves it: the end is the start of the next
    frames, log = helper(dma(a, missing=0) + dma(shifted) + dma(b) + dma(c), "-p")
    assert frames == [a, b, c]
    assert "1 frames out of step" in log and "without CS" in log


def test_helper_refuses_bad_arguments(helper):
    assert "usage" in helper([], "-x")[1]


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
        src = AccPioScope(max_fps=0, retry=0.02, command=[sys.executable, "-c", FAKE_HELPER])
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
