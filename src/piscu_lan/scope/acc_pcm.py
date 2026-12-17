"""Scope frames from the ACC socket of an FTDX10 / FTDX101, on any Raspberry Pi.

A Pi 3, 4 or Zero 2 W has no PIO, but its audio port (PCM/I2S) can follow a clock
from outside. ``deploy/piscu-scope-overlay.dts`` sets it up as the sound card
``piscuscope``: the radio's scope clock (ACC pin 5) on GPIO 18, its data
(ACC pin 4) on GPIO 20. CS is not used, so the frames are found in the stream
of bits: every frame ends with 994 zero bytes, and has a mark at byte 1699
that differs between the FTDX10 and FTDX101.

``arecord`` reads the card; the clock comes from the radio, so the sample
rate given to it is only a label. Tested on a Pi 3 B+ and a Pi 4 with an
FTDX10 (tools/pi34-scope-test).

A Pi 5 takes the same pins with its PIO (``piscu-acc-pio``), which passes
on every bit, and the frames are found in the same way.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence
from pathlib import Path

from .. import detect
from ..protocol.constants import SCOPE_BODY_LEN
from .acc_pio import HelperScope, helper_command
from .sources import HEALTH

FRAME = SCOPE_BODY_LEN
FRAME_BITS = FRAME * 8
TAIL_BITS = (FRAME - 3102) * 8  # every frame ends with this many zeros
MARK = 1699 * 8  # where the radio's mark starts, in bits from the start of a frame
LOOK = 1702 * 8  # bits needed after a start to know whether it is one
SLACK = 250  # a strong signal at the left edge makes a frame begin with up to this many zeros
ZERO_RUN = bytes((TAIL_BITS - SLACK) // 8 - 2)  # surely inside the zeros at the end of a frame
RATE = 32000  # only a label: the radio sets the pace
NOT_ZERO = re.compile(rb"[^\0]")


def arecord_command(card: str = detect.PCM_CARD) -> list[str]:
    return ["arecord", "-q", "-D", f"hw:CARD={card}", "-t", "raw", "-f", "S16_LE", "-c", "2", "-r", str(RATE),
            "--period-size=512", "--buffer-size=16384"]


def bits_at(buf: bytes | bytearray, p: int, n: int) -> int:
    """``n`` bits of ``buf`` from bit ``p`` on, the first bit on top."""
    first, last = p // 8, (p + n + 7) // 8
    return int.from_bytes(buf[first:last], "big") >> (last * 8 - p - n) & ((1 << n) - 1)


class FrameFinder:
    """Finds the radio's frames in a stream of bits. From ``arecord`` (``swap``) they come as 16-bit
    little-endian words, so every two bytes are the wrong way round; from a Pi 5's PIO in order.

    Once a frame is found, the next one starts exactly 4096 bytes later. A
    frame is only passed on when the one after it is in its place, so a clock
    that was missed or counted twice costs a few frames but gives no wrong one.
    """

    def __init__(self, swap: bool = True) -> None:
        self.swap = swap
        self.buf = bytearray()  # the bits in the order they came in
        self.start: int | None = None  # bit where the next frame starts, once found
        self.search = 0  # byte from which to look for a frame
        self.missed: int | None = None  # bit where a frame should have started, but did not
        self.frames = 0
        self.resyncs = 0
        self._odd = b""

    def feed(self, data: bytes) -> list[bytes]:
        if self.swap:
            data = self._odd + data
            cut = len(data) // 2 * 2
            self._odd = data[cut:]
            words = bytearray(data[:cut])
            words[0::2], words[1::2] = data[1:cut:2], data[0:cut:2]
            self.buf += words
        else:
            self.buf += data
        found = []
        while self.start is not None or self._hunt():
            frame = self._next()
            if frame is None:
                break
            if frame:
                found.append(frame)
        self._trim()
        return found

    def radio_at(self, p: int) -> str:
        """The radio whose frame can start at bit ``p``, or "": zeros before it, and the radio's mark."""
        if p < TAIL_BITS or bits_at(self.buf, p - TAIL_BITS, TAIL_BITS):
            return ""
        mark = bits_at(self.buf, p + MARK, 24)
        if mark >> 8 == 0x00FF:
            return "FTDX10"
        shifted_ftdx10 = mark >> 16 == 0 and mark >> 4 & 0xF == 0xF
        return "FTDX101" if mark >> 8 & 0xFF == 0x01 and not shifted_ftdx10 else ""

    def _hunt(self) -> bool:
        """Looks for the start of a frame; False if more data is needed."""
        buf = self.buf
        while True:
            zeros = buf.find(ZERO_RUN, self.search)
            if zeros < 0:
                self.search = max(self.search, len(buf) - len(ZERO_RUN))
                return False
            end = NOT_ZERO.search(buf, zeros + len(ZERO_RUN))
            if end is None:  # zeros up to the end: only the last of them matter
                self.search = max(zeros, len(buf) - len(ZERO_RUN))
                return False
            byte = end.start()
            one = byte * 8 + 8 - buf[byte].bit_length()
            if (one + LOOK + 7) // 8 > len(buf):
                self.search = zeros
                return False
            # The mark of the FTDX10 is the surest, so that goes first.
            found = {radio: p for p in range(one - SLACK + 1, one + 1) if (radio := self.radio_at(p))}
            start = found.get("FTDX10", found.get("FTDX101"))
            if start is not None and self.missed is not None and 0 < abs(start - self.missed) < SLACK:
                # A few clocks off: the fault may be in this very frame. Start again at the next.
                start, self.missed = None, None
            if start is None:
                self.search = byte + 1
                continue
            self.start, self.missed = start, None
            return True

    def _next(self) -> bytes | None:
        """The frame at ``start`` if the next one follows it; b"" if it does not, None if more data is needed."""
        start = self.start
        following = start + FRAME_BITS
        if (following + LOOK + 7) // 8 > len(self.buf):
            return None
        if not self.radio_at(following):
            self.resyncs += 1
            self.start, self.missed = None, following
            self.search = (start + LOOK) // 8
            return b""
        self.start = following
        self.frames += 1
        return bits_at(self.buf, start, FRAME_BITS).to_bytes(FRAME, "big")

    def _trim(self) -> None:
        """Forgets what is no longer needed: all before the zeros in front of the next frame."""
        keep = (self.start - TAIL_BITS) // 8 - 1 if self.start is not None else self.search - TAIL_BITS // 8 - 1
        if keep <= 0:
            return
        del self.buf[:keep]
        self.search = max(0, self.search - keep)
        if self.start is not None:
            self.start -= keep * 8
        if self.missed is not None:
            self.missed -= keep * 8


class AccPcmScope(HelperScope):
    """Scope source for the Pi 3, 4 and Zero 2 W. Implements ``ScopeSource``; restarts ``arecord`` when it stops."""

    def __init__(
        self,
        transform: str = "passthrough",
        max_fps: float = 25.0,
        retry: float = 2.0,
        command: Sequence[str] | None = None,
        cards_file: Path = detect.ASOUND_CARDS,
    ) -> None:
        super().__init__(command or arecord_command(), transform=transform, max_fps=max_fps, retry=retry)
        self.cards_file = cards_file if command is None else None  # another command needs no sound card
        self.finder = FrameFinder(self.swap)

    swap = True  # arecord's 16-bit words

    async def _run_once(self, on_frame) -> None:
        if self.cards_file is not None:
            ready, why = detect.scope_ready(detect.PCM, self.cards_file)
            if not ready:
                raise OSError(why)
        self.finder = FrameFinder(self.swap)  # after a restart, the bits do not follow on
        await super()._run_once(on_frame)

    async def _read(self, stream: asyncio.StreamReader, on_frame) -> None:
        while data := await stream.read(65536):
            HEALTH.data()
            resyncs = self.finder.resyncs
            for frame in self.finder.feed(data):
                self._pass_on(frame, on_frame)
            if self.finder.resyncs != resyncs:
                HEALTH.bad()
        raise asyncio.IncompleteReadError(b"", None)


class AccPioScope(AccPcmScope):
    """Scope source for the Pi 5: its PIO passes on every bit (``piscu-acc-pio``),
    and the frames are found as on a Pi 3 or 4."""

    swap = False

    def __init__(
        self,
        transform: str = "passthrough",
        max_fps: float = 25.0,
        retry: float = 2.0,
        command: Sequence[str] | None = None,
    ) -> None:
        super().__init__(transform=transform, max_fps=max_fps, retry=retry, command=command or helper_command())
