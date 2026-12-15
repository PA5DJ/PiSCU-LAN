"""u-Law and sample rate conversion."""

import math
import struct

import pytest

from piscu_lan.audio.formats import PCM, ULAW, AudioFormat, RxEncoder, TxDecoder, ulaw_decode_byte, ulaw_encode_sample


def test_ulaw_is_g711():
    assert [ulaw_decode_byte(u) for u in (0x00, 0x80, 0x7F, 0xFF, 0xF0)] == [-32124, 32124, 0, 0, 120]
    for u in range(256):
        if u != 0x7F:  # minus zero becomes zero
            assert ulaw_encode_sample(ulaw_decode_byte(u)) == u
    assert ulaw_encode_sample(32767) == 0x80 and ulaw_encode_sample(-32768) == 0x00


def tone(hz, rate=16000, frames=1600):
    """Stereo: the tone left, silence right."""
    return b"".join(struct.pack("<hh", round(10000 * math.sin(2 * math.pi * hz * n / rate)), 0) for n in range(frames))


def rms(pcm, channel):
    s = struct.unpack(f"<{len(pcm) // 2}h", pcm)[channel::2][200:]
    return math.sqrt(sum(v * v for v in s) / len(s))


def in_packets(convert, pcm, size=640):
    return b"".join(convert(pcm[i : i + size]) for i in range(0, len(pcm), size))


@pytest.mark.parametrize("codec", [PCM, ULAW])
def test_8khz_there_and_back(codec):
    fmt = AudioFormat(codec, 8000)
    sent = in_packets(RxEncoder(fmt), tone(1000))
    assert len(sent) == 800 * (2 if codec == ULAW else 4)
    decode = TxDecoder()
    back = in_packets(lambda d: decode(fmt, d), sent, 160 if codec == ULAW else 320)
    assert len(back) == 6400
    assert rms(back, 0) == pytest.approx(10000 / math.sqrt(2), rel=0.1)
    assert rms(back, 1) < 5


def test_8khz_does_not_fold_high_tones_back():
    assert rms(in_packets(RxEncoder(AudioFormat(PCM, 8000)), tone(6000)), 0) < 100
