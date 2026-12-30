"""Sending FT8 and FT4: WSJT-X's ft8code / ft4code makes the tones of a message, this makes the sound.

The Pi keys the radio itself, at the right moment, through the same PTT as the browser's microphone
(web/audio.py): so the longest transmission, the SWR guard and "Start control" count here too.
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from array import array
from collections.abc import Callable

from .audio import AudioHub, Listener

RATE = 16000
#: Per mode: samples per symbol, BT of the Gaussian filter, symbols, length of the ramp at both ends (samples).
WAVE = {"FT8": (2560, 2.0, 79, 320), "FT4": (768, 1.0, 105, 768)}
#: Both modes start this long after the start of the slot (s).
START = 0.5
#: aplay starts to play when its buffer of 200 ms is full: the sound goes in this much earlier (s).
LEAD = 0.22
#: Silence after the sound, so that all of it is played before the radio is unkeyed (s).
TAIL = 0.28
CHUNK = 320  # samples: 20 ms
#: The highest amplitude, at level 100.
TOP = 30000


def parse_code(output: str, count: int) -> tuple[str, list[int]]:
    """What ft8code / ft4code printed: the message as the other side will read it, and the tones."""
    line = next((x for x in output.splitlines() if re.match(r"\s*1\. ", x)), "")
    digits = [re.sub(r"\s", "", x) for x in output.splitlines() if re.fullmatch(r"[0-7 ]+", x)]
    tones = next((d for d in reversed(digits) if len(d) == count), "")
    if not line or not tones:
        raise ValueError("the encoder gave no tones")
    return line[41:78].strip(" *"), [int(d) for d in tones]


def _pulse(samples: int, bt: float) -> list[float]:
    """The Gaussian frequency pulse of one symbol, three symbols long."""
    c = math.pi * math.sqrt(2 / math.log(2)) * bt
    at = [(i - 1.5 * samples) / samples for i in range(3 * samples)]
    return [0.5 * (math.erf(c * (t + 0.5)) - math.erf(c * (t - 0.5))) for t in at]


class Wave:
    """The sound of a message, made in small pieces while it is sent. ``hz`` is asked for every piece: when it moves,
    the sound glides along, without a click."""

    def __init__(self, mode: str, tones: list[int], hz: Callable[[], float], amplitude: Callable[[], float], skip: int = 0) -> None:
        self.n, bt, count, self.ramp = WAVE[mode]
        if len(tones) != count:
            raise ValueError("a wrong number of tones")
        edge = [tones[0]], [tones[-1]]
        self._tones = edge[0] + tones + edge[1]
        self._pulse = _pulse(self.n, bt)
        self._hz = hz
        self._carrier = 2 * math.pi * hz() / RATE
        self._amplitude = amplitude
        self._phase = 0.0
        self.total = count * self.n
        self.at = self.first = min(skip, self.total)

    def change(self, tones: list[int]) -> None:
        """Another message from the next symbol on: where it would have been by now."""
        k = self.at // self.n + 3  # up to here the tones are in the symbol that is made now
        self._tones[k:] = (tones[:1] + tones + tones[-1:])[k:]

    def read(self, count: int) -> array:
        """The next samples (S16), empty at the end."""
        out = array("h")
        n, pulse, amplitude = self.n, self._pulse, self._amplitude()
        step = 2 * math.pi / n
        end = min(self.at + count, self.total)
        goal = 2 * math.pi * self._hz() / RATE
        glide = (goal - self._carrier) / max(1, end - self.at)
        for i in range(self.at, end):
            k, j = divmod(i, n)
            tone = self._tones[k] * pulse[2 * n + j] + self._tones[k + 1] * pulse[n + j] + self._tones[k + 2] * pulse[j]
            edge = min(i - self.first, self.total - 1 - i)
            level = amplitude if edge >= self.ramp else amplitude * (1 - math.cos(math.pi * edge / self.ramp)) / 2
            out.append(round(level * math.sin(self._phase)))
            self._carrier += glide
            self._phase += self._carrier + step * tone
        self._carrier = goal
        self.at += len(out)
        self._phase %= 2 * math.pi
        return out


class Tone:
    """A steady tone, for tuning; it follows ``hz`` as a message does."""

    def __init__(self, hz: Callable[[], float], amplitude: Callable[[], float], seconds: float) -> None:
        self._hz, self._amplitude, self._left, self._i = hz, amplitude, round(seconds * RATE), 0
        self._step, self._phase = 2 * math.pi * hz() / RATE, 0.0

    def read(self, count: int) -> array:
        count = min(count, self._left)
        self._left -= count
        level = self._amplitude()
        goal = 2 * math.pi * self._hz() / RATE
        glide, out = (goal - self._step) / max(1, count), array("h")
        for i in range(self._i, self._i + count):
            out.append(round(level * min(1, i / 320) * math.sin(self._phase)))
            self._step += glide
            self._phase += self._step
        self._step = goal
        self._phase %= 2 * math.pi
        self._i += count
        return out


class Transmitter:
    def __init__(self, hub: AudioHub) -> None:
        self.hub = hub
        self.key = Listener()  # never joined: it only keys

    async def send(self, sound: Wave | Tone, begin: float, wait: float = 0.0) -> None:
        """Keys the radio at ``begin`` (time.time) and plays, after ``wait`` seconds of silence; raises audio.Refused when the Pi will not or
        ends it. Cancel it to stop at once."""
        loop = asyncio.get_running_loop()
        start = loop.time() + begin - time.time()
        await asyncio.sleep(max(0.0, start - loop.time()))
        self.key.stopped = False
        self.hub.ptt(self.key, True)
        try:
            tail, n, silent = round(TAIL * RATE / CHUNK), 0, round(wait * RATE / CHUNK)
            while tail:
                pcm = sound.read(CHUNK) if n >= silent else array("h", bytes(2 * CHUNK))
                if len(pcm) < CHUNK:
                    pcm.extend(array("h", bytes(2 * (CHUNK - len(pcm)))))
                    tail -= 1
                if n % 10 == 0:
                    self.hub.ptt(self.key, True)  # still held; tells when the Pi stopped it
                self.hub.microphone(self.key, pcm.tobytes())
                n += 1
                await asyncio.sleep(max(0.0, start + n * CHUNK / RATE - loop.time()))
        finally:
            self.hub.ptt(self.key, False)
