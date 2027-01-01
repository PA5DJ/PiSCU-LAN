"""The rows of the FT8 waterfall: the radio's sound as levels per 3.9 Hz, eight rows a second.

The transform takes 18 ms of a Pi 4's processor, too long to do between the packets of the radio
link: so ``python -m piscu_lan.web.waterfall`` does it, as a program of its own at the lowest priority.
In: 16 kHz S16LE mono. Out: rows of BINS bytes, half a dB per step.
"""

from __future__ import annotations

import asyncio
import cmath
import logging
import math
import sys
from array import array
from collections.abc import Callable

log = logging.getLogger(__name__)

RATE = 16000
SIZE = 4096
#: From one row to the next (samples).
STEP = 2048
#: From 0 up to 3.5 kHz.
BINS = 896
HZ_PER_BIN = RATE / SIZE
#: Sound waiting for the program at most (bytes); more is dropped.
BEHIND = 64000

_TWIDDLE = {2**i: [cmath.exp(-2j * math.pi * k / 2**i) for k in range(2 ** (i - 1))] for i in range(1, 13)}
_WINDOW = [0.5 - 0.5 * math.cos(2 * math.pi * i / SIZE) for i in range(SIZE)]


def _fft(x: list[complex]) -> list[complex]:
    n = len(x)
    if n == 2:
        return [x[0] + x[1], x[0] - x[1]]
    even, odd = _fft(x[::2]), _fft(x[1::2])
    turned = [a * b for a, b in zip(_TWIDDLE[n], odd)]
    return [a + b for a, b in zip(even, turned)] + [a - b for a, b in zip(even, turned)]


def row(samples: array) -> bytes:
    """One row of SIZE samples. A full-scale tone gives about 255 - 2 * 6; 0 is 127 dB lower."""
    x = [s * w for s, w in zip(samples, _WINDOW)]
    half = _fft([complex(a, b) for a, b in zip(x[::2], x[1::2])])  # real sound: half the size does
    out = bytearray(BINS)
    top = len(half)
    for k in range(BINS):
        a, b = half[k], half[-k % top].conjugate()
        value = (a + b) / 2 - 1j * _TWIDDLE[SIZE][k] * (a - b) / 2
        power = (value.real * value.real + value.imag * value.imag) / (SIZE / 4 * 32768) ** 2
        out[k] = max(0, min(255, round(243 + 20 * math.log10(power + 1e-20))))
    return bytes(out)


class Waterfall:
    """Runs the program while someone watches, and gives each row to ``tell``."""

    def __init__(self, tell: Callable[[bytes], None]) -> None:
        self._tell = tell
        self._task: asyncio.Task | None = None
        self._proc: asyncio.subprocess.Process | None = None

    def command(self) -> list[str]:
        # The service runs at nice -10: this ends up at 19. -I would leave out the program's own folder.
        return [*(["nice", "-n", "29"] if sys.platform != "win32" else []), sys.executable, "-m", __name__]

    def watch(self, on: bool) -> None:
        if on and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._run(), name="waterfall")
        elif not on and self._task is not None:
            self._task.cancel()

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    def feed(self, mono: bytes) -> None:
        pipe = self._proc.stdin if self._proc is not None else None
        if pipe is not None and not pipe.is_closing() and pipe.transport.get_write_buffer_size() < BEHIND:
            pipe.write(mono)

    async def _run(self) -> None:
        proc = None
        try:
            proc = self._proc = await asyncio.create_subprocess_exec(
                *self.command(), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)  # fmt: skip
            while True:
                self._tell(await proc.stdout.readexactly(BINS))
        except (OSError, asyncio.IncompleteReadError) as exc:
            log.error("the waterfall stopped: %s", exc)
        finally:
            if self._proc is proc:
                self._proc = None
            if proc is not None:
                if proc.returncode is None:
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                await proc.wait()


def main() -> None:
    sound = bytes(2 * SIZE)
    while len(data := sys.stdin.buffer.read(2 * STEP)) == 2 * STEP:
        sound = sound[2 * STEP :] + data
        sys.stdout.buffer.write(row(array("h", sound)))
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
