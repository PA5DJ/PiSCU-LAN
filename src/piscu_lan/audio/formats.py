"""The four audio formats a client can choose, to and from 16 kHz stereo S16LE.

On this side everything is PCM 16 kHz. What each format looks like on the
wire comes from two clients, RemoteShareManaged and ShackAssistant:

=============  ==========================  =================================
Choice         Radio to client             Client to radio
=============  ==========================  =================================
PCM 16 kHz     PCM 16 kHz                  PCM 16 kHz
PCM 8 kHz      PCM 8 kHz                   PCM 16 kHz (the header says so)
u-Law 16 kHz   PCM 16 kHz                  u-Law 16 kHz, 20 ms per packet
u-Law 8 kHz    u-Law 8 kHz                 u-Law 8 kHz
=============  ==========================  =================================

Every packet names its own format, so both sides follow that.
"""

from __future__ import annotations

import math
from array import array
from dataclasses import dataclass
from functools import lru_cache

PCM = 1
ULAW = 3


@dataclass(frozen=True, slots=True)
class AudioFormat:
    codec: int = PCM
    rate: int = 16000

    @property
    def supported(self) -> bool:
        return self.codec in (PCM, ULAW) and self.rate in (8000, 16000)

    def __str__(self) -> str:
        name = {PCM: "PCM", ULAW: "u-Law"}.get(self.codec, f"format {self.codec}")
        return f"{name} {self.rate / 1000:g} kHz"


def _samples(pcm: bytes) -> array:
    a = array("h")
    a.frombytes(pcm)  # little endian, like every machine this runs on
    return a


def ulaw_decode_byte(u: int) -> int:
    """G.711 u-Law."""
    u = ~u & 0xFF
    value = (((u & 0x0F) << 3) + 0x84) << ((u >> 4) & 7)
    return 0x84 - value if u & 0x80 else value - 0x84


_DECODE = tuple(ulaw_decode_byte(u) for u in range(256))


@lru_cache(maxsize=None)  # at most 65536 entries
def ulaw_encode_sample(s: int) -> int:
    sign = 0x80 if s < 0 else 0
    value = min(abs(s), 32635) + 0x84
    exponent = value.bit_length() - 8
    return ~(sign | exponent << 4 | (value >> (exponent + 3)) & 0x0F) & 0xFF


def ulaw_to_pcm(data: bytes) -> bytes:
    return array("h", (_DECODE[u] for u in data)).tobytes()


def pcm_to_ulaw(pcm: bytes) -> bytes:
    return bytes(ulaw_encode_sample(s) for s in _samples(pcm))


class Upsampler:
    """8 to 16 kHz stereo, linear interpolation. Keeps the last frame between calls."""

    def __init__(self) -> None:
        self._last = (0, 0)

    def __call__(self, pcm: bytes) -> bytes:
        out = array("h")
        l0, r0 = self._last
        s = _samples(pcm)
        for l1, r1 in zip(s[0::2], s[1::2]):
            out.extend(((l0 + l1) // 2, (r0 + r1) // 2, l1, r1))
            l0, r0 = l1, r1
        self._last = (l0, r0)
        return out.tobytes()


def _half_band(taps: int = 31) -> list[tuple[int, float]]:
    """Low-pass at a quarter of the sample rate: (index, weight), zeros left out."""
    mid = taps // 2
    h = []
    for i in range(taps):
        k = i - mid
        if k and k % 2 == 0:
            continue
        sinc = 0.5 if k == 0 else math.sin(math.pi * k / 2) / (math.pi * k)
        h.append((i, sinc * (0.54 - 0.46 * math.cos(2 * math.pi * i / (taps - 1)))))
    total = sum(w for _, w in h)
    return [(i, w / total) for i, w in h]


class Downsampler:
    """16 to 8 kHz stereo with a low-pass, so nothing above 4 kHz folds back."""

    TAPS = 31
    FILTER = _half_band(TAPS)

    def __init__(self) -> None:
        self._history = [array("h", bytes(2 * (self.TAPS - 1))) for _ in range(2)]

    def __call__(self, pcm: bytes) -> bytes:
        s = _samples(pcm)
        channels = []
        for ch in (0, 1):
            x = self._history[ch] + s[ch::2]
            self._history[ch] = x[-(self.TAPS - 1) :]
            channels.append(
                [
                    max(-32768, min(32767, round(sum(w * x[n + i] for i, w in self.FILTER))))
                    for n in range(0, len(x) - self.TAPS + 1, 2)
                ]
            )
        return array("h", (v for frame in zip(*channels) for v in frame)).tobytes()


class RxEncoder:
    """Radio to client, in the format the client chose."""

    def __init__(self, chosen: AudioFormat) -> None:
        self.format = AudioFormat() if chosen.rate == 16000 else chosen
        self._down = Downsampler()

    def __call__(self, pcm16k: bytes) -> bytes:
        if self.format.rate == 16000:
            return pcm16k
        pcm = self._down(pcm16k)
        return pcm_to_ulaw(pcm) if self.format.codec == ULAW else pcm


class TxDecoder:
    """Client to radio, following what each packet says it is."""

    def __init__(self) -> None:
        self._up = Upsampler()

    def __call__(self, fmt: AudioFormat, data: bytes) -> bytes:
        pcm = ulaw_to_pcm(data) if fmt.codec == ULAW else data
        return self._up(pcm) if fmt.rate == 8000 else pcm
