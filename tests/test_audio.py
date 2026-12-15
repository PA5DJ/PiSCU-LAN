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


def test_arecord_missing_program_does_not_crash():
    async def main():
        src = ArecordAudio(command=["/no/such/arecord-piscu"], retry=0.05)
        await src.start(lambda c: None)
        await asyncio.sleep(0.15)
        await src.stop()

    asyncio.run(main())


# ------------------------------------------------------------------- TX sinks


def test_aplay_sink_one_process_per_transmission(tmp_path):
    """A stand-in for aplay that stores what it gets on stdin."""
    out = tmp_path / "out.bin"
    script = tmp_path / "fake_aplay.py"
    script.write_text(
        "import sys\n"
        "f = open(sys.argv[1], 'ab', buffering=0)\n"
        "f.write(b'<')\n"
        "while b := sys.stdin.buffer.read(640):\n"
        "    f.write(b)\n"
    )

    async def wait_size(n):
        for _ in range(500):
            if out.exists() and out.stat().st_size >= n:
                return
            await asyncio.sleep(0.01)
        raise AssertionError("no data")

    async def main():
        sink = AplayAudio(command=[sys.executable, str(script), str(out)])
        await sink.start()
        sink.write(b"x" * 640)  # not begun: dropped
        for i, fill in enumerate((b"a", b"b"), 1):
            sink.begin()
            sink.write(fill * 640)
            await wait_size(i * 641)
            sink.end()
        await sink.stop()

    asyncio.run(main())
    assert out.read_bytes() == b"<" + b"a" * 640 + b"<" + b"b" * 640


def test_aplay_sink_survives_missing_or_failing_player():
    async def main():
        for command in (["no-such-aplay-piscu"], [sys.executable, "-c", "raise SystemExit('no device')"]):
            sink = AplayAudio(command=command)
            await sink.start()
            sink.begin()
            for _ in range(200):  # more than the queue holds
                sink.write(bytes(640))
                await asyncio.sleep(0.002)
            sink.end()
            await sink.stop()

    asyncio.run(main())
