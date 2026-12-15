"""Scope sources and the FT4222 reader (with a fake device)."""

import asyncio

import pytest

from piscu_lan.client import scope_ascii
from piscu_lan.protocol.messages import find_spectrum_end, scope_main_row
from piscu_lan.scope import FT4222Scope, SimulatedScope, usb_to_network
from piscu_lan.scope.ft4222 import FT4222Device, FT4222Error, describe_frame
from piscu_lan.scope.sources import RateLimiter


def test_simulated_frame_layout_matches_network_format():
    f = SimulatedScope(seed=1).next_frame()
    assert len(f) == 4096
    assert find_spectrum_end(f) == 1700
    bins = scope_main_row(f)
    assert len(bins) == 850
    assert min(bins) < 100  # some strong signals
    assert 190 < sorted(bins)[425] < 240  # median at the noise floor


def test_transform():
    frame = bytes(range(256)) * 16
    assert usb_to_network(frame) is frame
    assert usb_to_network(frame, "invert")[:3] == bytes([255, 254, 253])
    with pytest.raises(ValueError):
        usb_to_network(frame[:-1])
    with pytest.raises(ValueError):
        usb_to_network(frame, "rotate")


def test_rate_limiter():
    t = [0.0]
    rl = RateLimiter(25, clock=lambda: t[0])
    allowed = 0
    for i in range(300):  # 30 fps for 10 s
        t[0] = i / 30
        allowed += rl.allow()
    assert 240 <= allowed <= 260


def test_rate_limiter_passes_every_frame_of_a_radio_that_is_a_little_fast():
    """An FTDX10 sends 25.002 fps, so a limit of exactly 25 cost a frame every six minutes."""
    t = [0.0]
    rl = RateLimiter(25, clock=lambda: t[0])
    for i in range(25 * 1800):
        t[0] = i * 0.0399965 + (i % 3) * 0.002
        assert rl.allow(), i


def test_scope_ascii():
    line = scope_ascii(SimulatedScope(seed=1).next_frame(), width=40)
    assert len(line) == 40
    assert set(line) & set("#%@")  # a strong signal shows up
    assert sum(line.count(c) for c in " .:") > 20  # mostly noise floor


class FakeDevice:
    """Stands in for FT4222Device."""

    opens = 0

    def __init__(self, frames, fail_open=0):
        self.frames = frames
        self.fail_open = fail_open

    def open(self):
        FakeDevice.opens += 1
        if FakeDevice.opens <= self.fail_open:
            raise FT4222Error("no device")

    def read_frame(self):
        if not self.frames:
            raise FT4222Error("unplugged")
        return self.frames.pop(0)

    def close(self):
        pass


def test_ft4222_scope_reads_transforms_and_recovers():
    FakeDevice.opens = 0
    frames = [bytes([i]) * 4096 for i in range(3)]

    async def main():
        got = []
        src = FT4222Scope(lambda: FakeDevice(frames, fail_open=1), transform="invert", max_fps=0, retry=0.02)
        await src.start(got.append)
        for _ in range(100):
            if len(got) >= 3:
                break
            await asyncio.sleep(0.02)
        await src.stop()
        return got

    got = asyncio.run(main())
    assert got[:3] == [bytes([255 - i]) * 4096 for i in range(3)]
    assert FakeDevice.opens >= 2  # first open failed, then retried


def test_ft4222_scope_pause_drops_frames():
    FakeDevice.opens = 0

    async def main():
        got = []
        src = FT4222Scope(lambda: FakeDevice([bytes(4096)] * 5), max_fps=0, retry=10)
        src.paused.set()
        await src.start(got.append)
        await asyncio.sleep(0.1)
        await src.stop()
        return got

    assert asyncio.run(main()) == []


def test_ft4222_scope_rejects_bad_transform():
    with pytest.raises(ValueError):
        FT4222Scope(lambda: None, transform="nope")


def test_ft4222_device_without_library():
    dev = FT4222Device(library="/no/such/libft4222.so")
    with pytest.raises(FT4222Error, match="cannot load"):
        dev.open()
    with pytest.raises(FT4222Error):
        dev.read_frame()
    dev.close()  # no-op


def test_describe_frame():
    text = describe_frame(SimulatedScope(seed=2).next_frame())
    assert "marker=1700" in text and "tail=e9e9e9e9" in text


def test_rate_limiter_unlimited_and_after_gap():
    assert all(RateLimiter(0).allow() for _ in range(100))
    t = [0.0]
    rl = RateLimiter(10, clock=lambda: t[0])
    assert rl.allow()
    t[0] = 5.0  # long gap: at most one frame of catch-up, no burst
    assert rl.allow()
    t[0] = 5.01
    assert rl.allow()
    t[0] = 5.02
    assert not rl.allow()
