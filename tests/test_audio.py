"""RX audio sources."""

import asyncio
import struct
import sys
import wave

import pytest

from piscu_lan.audio import AplayAudio, ArecordAudio, SimulatedAudio, WavFileAudio
from piscu_lan.audio.sources import mono_to_stereo
from piscu_lan.pacing import run_paced


def test_simulated_chunk_format():
    a = SimulatedAudio(seed=1)
    chunk = a.next_chunk()
    assert len(chunk) == 640
    left = struct.unpack("<320h", chunk)[0::2]
    right = struct.unpack("<320h", chunk)[1::2]
    assert max(map(abs, left)) > 5000  # tone on channel 0
    assert max(map(abs, right)) < 100  # near-silence on channel 1


def test_simulated_tone_is_continuous_across_chunks():
    a = SimulatedAudio(noise=0, seed=1)
    left = [s for _ in range(3) for s in struct.unpack("<320h", a.next_chunk())[0::2]]
    jumps = [abs(b - x) for x, b in zip(left, left[1:])]
    assert max(jumps) < 2000  # no clicks at chunk boundaries (700 Hz at 16 kHz)


def test_mono_to_stereo():
    assert mono_to_stereo(struct.pack("<3h", 1, -2, 3)) == struct.pack("<6h", 1, 0, -2, 0, 3, 0)


def _write_wav(path, rate=16000, channels=1, frames=480):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{frames * channels}h", *range(frames * channels)))


def test_wav_source_loops_and_converts_mono(tmp_path):
    p = tmp_path / "t.wav"
    _write_wav(p, frames=480)  # 30 ms mono -> 3 chunks
    src = WavFileAudio(p)
    chunks = [src.next_chunk() for _ in range(4)]
    assert all(len(c) == 640 for c in chunks)
    assert chunks[3] == chunks[0]
    assert struct.unpack("<4h", chunks[0][:8]) == (0, 0, 1, 0)


@pytest.mark.parametrize("rate, channels", [(48000, 1), (16000, 3)])
def test_wav_source_rejects_wrong_format(tmp_path, rate, channels):
    p = tmp_path / "bad.wav"
    _write_wav(p, rate=rate, channels=channels)
    with pytest.raises(ValueError):
        WavFileAudio(p)


def test_paced_rate():
    async def main():
        n = 0

        def tick():
            nonlocal n
            n += 1

        task = asyncio.create_task(run_paced(0.01, tick))
        await asyncio.sleep(0.5)
        task.cancel()
        return n

    n = asyncio.run(main())
    assert 40 <= n <= 60  # 100/s, even with a 15 ms timer


FAKE_ARECORD = (
    "import sys, time\n"
    "for i in range(5):\n"
    "    sys.stdout.buffer.write(bytes([i]) * 640); sys.stdout.buffer.flush()\n"
    "sys.stdout.buffer.write(b'xx'); sys.stdout.buffer.flush()\n"  # partial chunk at exit
    "sys.stderr.write('device gone')\n"
)


def test_arecord_source_reads_chunks_and_restarts():
    async def main():
        got = []
        src = ArecordAudio(command=[sys.executable, "-c", FAKE_ARECORD], retry=0.05)
        await src.start(got.append)
        for _ in range(100):
            if len(got) >= 10:
                break
            await asyncio.sleep(0.05)
        await src.stop()
        return got

    got = asyncio.run(main())
    assert len(got) >= 10  # 5 per run, so it restarted
    assert got[:5] == [bytes([i]) * 640 for i in range(5)]
    assert got[5] == bytes(640)


def test_arecord_that_complains_a_lot_keeps_running(caplog):
    """It reports every overrun, and would stop for good on a full pipe."""
    code = (
        "import sys\n"
        "for i in range(4):\n"
        "    sys.stderr.write('overrun!!! (at least 12.3 ms long)\\n' * 5000); sys.stderr.flush()\n"
        "    sys.stdout.buffer.write(bytes([i]) * 640); sys.stdout.buffer.flush()\n"
    )

    async def main():
        got = []
        src = ArecordAudio(command=[sys.executable, "-c", code], retry=60)
        await src.start(got.append)
        for _ in range(200):
            if len(got) >= 4:
                break
            await asyncio.sleep(0.05)
        await src.stop()
        return got

    assert len(asyncio.run(main())) == 4
    assert "was lost" in caplog.text


def test_arecord_missing_program_does_not_crash():
    async def main():
        src = ArecordAudio(command=["/no/such/arecord-piscu"], retry=0.05)
        await src.start(lambda c: None)
        await asyncio.sleep(0.15)
        await src.stop()

    asyncio.run(main())


# ------------------------------------------------------------------- TX sinks


FAKE_APLAY = """
import sys
f = open(sys.argv[1], "ab", buffering=0)
f.write(b"<")
while b := sys.stdin.buffer.read(640):
    f.write(b)
    if b[:1] == b"!":
        sys.exit("device gone")
    sys.stderr.write("underrun!!! " * 100)
    sys.stderr.flush()
"""


def test_aplay_sink_streams_and_restarts(tmp_path):
    """With a stand-in for aplay that stores what it gets, and complains a lot."""
    out = tmp_path / "out.bin"
    script = tmp_path / "fake_aplay.py"
    script.write_text(FAKE_APLAY)

    async def wait_size(n):
        for _ in range(500):
            if out.exists() and out.stat().st_size >= n:
                return
            await asyncio.sleep(0.01)
        raise AssertionError("no data")

    async def main():
        sink = AplayAudio(retry=0.05, command=[sys.executable, str(script), str(out)])
        sink.write(b"x" * 640)  # not started: dropped
        await sink.start()
        await wait_size(1)
        for i in range(1, 201):  # 240 kB of messages: more than a pipe holds
            sink.write(b"a" * 640)
            await wait_size(1 + i * 640)
        sink.write(b"!" * 640)
        await wait_size(1 + 201 * 640 + 1)  # restarted
        sink.write(b"b" * 640)
        await wait_size(1 + 201 * 640 + 1 + 640)
        await sink.stop()

    asyncio.run(main())
    assert out.read_bytes() == b"<" + b"a" * 128000 + b"!" * 640 + b"<" + b"b" * 640


def test_aplay_sink_never_blocks_or_piles_up():
    async def main():
        sink = AplayAudio(command=[sys.executable, "-c", "import time; time.sleep(30)"])  # reads nothing
        await sink.start()
        for _ in range(500):
            if sink._pipe is not None:
                break
            await asyncio.sleep(0.01)
        for _ in range(1000):  # 10 s of audio
            sink.write(bytes(640))
        assert sink.dropped > 800
        await sink.stop()

    asyncio.run(main())


def test_aplay_sink_survives_missing_player():
    async def main():
        sink = AplayAudio(retry=0.01, command=["no-such-aplay-piscu"])
        await sink.start()
        for _ in range(20):
            sink.write(bytes(640))
            await asyncio.sleep(0.005)
        await sink.stop()

    asyncio.run(main())
