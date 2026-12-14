"""The ESP32 ACC pipe reader, on real captures from an FTDX10 and an FTdx101."""

import asyncio
from pathlib import Path

import pytest

from piscu_lan.protocol.messages import find_spectrum_end, scope_main_row, scope_sub_row
from piscu_lan.scope.acc_serial import (
    TYPE_FRAME,
    TYPE_TEXT,
    AccPacket,
    AccPacketReader,
    AccSerialScope,
    describe_acc_frame,
)

DATA = Path(__file__).parent / "data"
FTDX10_STREAM = (DATA / "ftdx10-ton-1k-excerpt.bin").read_bytes()
FTDX101_FRAME = (DATA / "ftdx101-frame.bin").read_bytes()


def packet(ptype: bytes, payload: bytes, seq: int, flags: int = 0) -> bytes:
    return b"YA" + ptype + bytes([flags]) + len(payload).to_bytes(2, "little") + seq.to_bytes(2, "little") + payload


def ftdx10_packets():
    return AccPacketReader().feed(FTDX10_STREAM)


# --------------------------------------------------------------- the captures


def test_ftdx10_capture_parses():
    pkts = ftdx10_packets()
    assert [chr(p.type) for p in pkts] == ["F", "T", "F", "F"]
    assert all(len(p.payload) == 4096 for p in pkts if p.is_frame)
    assert pkts[1].text.startswith("ACC pipe: version 2.0.1, SPI mode 2")


def test_ftdx10_frame_layout():
    """FTDX10: main row 0-849, no sub receiver (850-1699 zero), data ends at 3049."""
    frame = ftdx10_packets()[0].payload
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
    """FTdx101: main and sub rows, byte 1700 (AF-FFT DC) is the 0x01 'marker'."""
    main, sub = scope_main_row(FTDX101_FRAME), scope_sub_row(FTDX101_FRAME)
    assert any(sub)
    assert FTDX101_FRAME[1700] == 0x01
    assert find_spectrum_end(FTDX101_FRAME) == 1700
    assert describe_acc_frame(FTDX101_FRAME).startswith("FTdx101")


# ----------------------------------------------------------------- the reader


def test_reader_handles_any_chunking():
    whole = [(p.type, p.seq, p.payload) for p in ftdx10_packets()]
    for size in (1, 7, 100, 4103, 5000):
        r = AccPacketReader()
        got = []
        for i in range(0, len(FTDX10_STREAM), size):
            got += r.feed(FTDX10_STREAM[i : i + size])
        assert [(p.type, p.seq, p.payload) for p in got] == whole


def test_reader_resyncs_after_garbage_and_false_magic():
    stream = b"\x00garbage YA\xff\x00 YAZ" + packet(b"F", b"x" * 10, 7) + packet(b"T", b"hello", 8)
    r = AccPacketReader()
    pkts = r.feed(stream)
    assert [(chr(p.type), p.seq) for p in pkts] == [("F", 7), ("T", 8)]
    assert pkts[1].text == "hello"
    assert r.skipped_bytes > 0 and r.lost == 0


def test_reader_counts_lost_packets_and_wraps():
    r = AccPacketReader()
    r.feed(packet(b"F", b"", 0xFFFE) + packet(b"F", b"", 0x0001))
    assert r.lost == 2  # 0xFFFF and 0x0000 missing


def test_reader_rejects_oversized_length():
    bogus = b"YAF\x00" + (60000).to_bytes(2, "little") + b"\x00\x00"
    r = AccPacketReader()
    assert r.feed(bogus + packet(b"T", b"ok", 1))[0].text == "ok"


# ----------------------------------------------------------------- the source


def test_handle_packet_filters_and_counts():
    src = AccSerialScope(max_fps=0)
    good = AccPacket(TYPE_FRAME, 0, 1, bytes(4096))
    assert src.handle_packet(good) == bytes(4096)
    assert src.handle_packet(AccPacket(TYPE_FRAME, 1, 2, bytes(4096))) is None  # cut short
    assert src.handle_packet(AccPacket(TYPE_FRAME, 0, 3, bytes(100))) is None
    assert src.handle_packet(AccPacket(TYPE_TEXT, 0, 4, b"ACC pipe: up")) is None
    assert (src.frames, src.bad_frames, src.last_status) == (1, 2, "ACC pipe: up")
    src.paused.set()
    assert src.handle_packet(good) is None


class FakePort:
    """Plays a byte stream back in chunks, then raises like an unplugged port."""

    opened = 0

    def __init__(self, data: bytes, chunk: int = 3000):
        self.chunks = [data[i : i + chunk] for i in range(0, len(data), chunk)]
        self.port = "FAKE"

    def read(self, n):
        if not self.chunks:
            raise OSError("device disconnected")
        return self.chunks.pop(0)

    def close(self):
        pass


def test_source_streams_capture_and_reconnects():
    FakePort.opened = 0

    def opener(port):
        FakePort.opened += 1
        if FakePort.opened == 1:
            raise OSError("no ESP32-S3 found")
        return FakePort(FTDX10_STREAM)

    async def main():
        got = []
        src = AccSerialScope("auto", max_fps=0, retry=0.02, opener=opener)
        await src.start(got.append)
        for _ in range(100):
            if len(got) >= 6:
                break
            await asyncio.sleep(0.02)
        await src.stop()
        return got

    got = asyncio.run(main())
    frames = [p.payload for p in ftdx10_packets() if p.is_frame]
    assert got[:3] == frames  # passed through unchanged
    assert got[3:6] == frames  # after the "unplug", it reopened and continued
    assert FakePort.opened >= 3


def test_bad_transform_rejected():
    with pytest.raises(ValueError):
        AccSerialScope(transform="nope")
