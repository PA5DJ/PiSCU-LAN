"""RX audio sources. Each delivers 10 ms chunks: 640 bytes, 16 kHz, S16LE stereo."""

from __future__ import annotations

import asyncio
import logging
import math
import random
import shutil
import struct
import wave
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Protocol

from ..detect import AUTO, find_audio_device
from ..pacing import run_paced
from ..protocol.constants import AUDIO_CHANNELS, AUDIO_FRAMES_PER_PACKET, AUDIO_PCM_LEN, AUDIO_SAMPLE_RATE

log = logging.getLogger(__name__)

ChunkCallback = Callable[[bytes], None]
CHUNK_SECONDS = AUDIO_FRAMES_PER_PACKET / AUDIO_SAMPLE_RATE  # 0.01


class AudioSource(Protocol):
    async def start(self, on_chunk: ChunkCallback) -> None: ...
    async def stop(self) -> None: ...


def mono_to_stereo(pcm: bytes) -> bytes:
    """S16LE mono -> stereo with the signal on channel 0 and silence on channel 1."""
    samples = struct.unpack(f"<{len(pcm) // 2}h", pcm)
    out = []
    for s in samples:
        out += (s, 0)
    return struct.pack(f"<{len(out)}h", *out)


class _PacedSource:
    """Base for sources that make their own audio and need a clock."""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._on_chunk: ChunkCallback | None = None

    def next_chunk(self) -> bytes:
        raise NotImplementedError

    def _tick(self) -> None:
        if self._on_chunk is not None:
            self._on_chunk(self.next_chunk())

    async def start(self, on_chunk: ChunkCallback) -> None:
        self._on_chunk = on_chunk
        self._task = asyncio.create_task(run_paced(CHUNK_SECONDS, self._tick), name="audio-source")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None


class SimulatedAudio(_PacedSource):
    """A test tone plus a little noise on channel 0, near-silence on channel 1."""

    def __init__(self, tone_hz: float = 700.0, level: float = 0.2, noise: float = 0.01, seed: int | None = None):
        super().__init__()
        self.tone_hz = tone_hz
        self.level = level
        self.noise = noise
        self._phase = 0.0
        self._rng = random.Random(seed)

    def next_chunk(self) -> bytes:
        step = 2 * math.pi * self.tone_hz / AUDIO_SAMPLE_RATE
        samples = []
        for _ in range(AUDIO_FRAMES_PER_PACKET):
            v = self.level * math.sin(self._phase) + self.noise * self._rng.uniform(-1, 1)
            self._phase = (self._phase + step) % (2 * math.pi)
            samples += (int(v * 32767), int(self.noise * 0.1 * self._rng.uniform(-1, 1) * 32767))
        return struct.pack(f"<{len(samples)}h", *samples)


class WavFileAudio(_PacedSource):
    """Plays a 16 kHz, 16-bit WAV file (mono or stereo) in a loop."""

    def __init__(self, path: str | Path) -> None:
        super().__init__()
        with wave.open(str(path), "rb") as w:
            if w.getsampwidth() != 2 or w.getframerate() != AUDIO_SAMPLE_RATE or w.getnchannels() not in (1, 2):
                raise ValueError(
                    f"{path}: need 16-bit, {AUDIO_SAMPLE_RATE} Hz, mono or stereo; got "
                    f"{8 * w.getsampwidth()}-bit, {w.getframerate()} Hz, {w.getnchannels()} channels"
                )
            pcm = w.readframes(w.getnframes())
            if w.getnchannels() == 1:
                pcm = mono_to_stereo(pcm)
        if len(pcm) < AUDIO_PCM_LEN:
            raise ValueError(f"{path}: shorter than 10 ms")
        self._pcm = pcm[: len(pcm) - len(pcm) % AUDIO_PCM_LEN]
        self._pos = 0

    def chunks(self) -> Iterator[bytes]:
        """The file once, without looping."""
        for i in range(0, len(self._pcm), AUDIO_PCM_LEN):
            yield self._pcm[i : i + AUDIO_PCM_LEN]

    def next_chunk(self) -> bytes:
        chunk = self._pcm[self._pos : self._pos + AUDIO_PCM_LEN]
        self._pos = (self._pos + AUDIO_PCM_LEN) % len(self._pcm)
        return chunk


class ArecordAudio:
    """Captures from ALSA with ``arecord`` (Linux). ALSA's ``plughw`` converts
    the radio codec's rate to 16 kHz, so no resampling happens in Python.

    The device clock paces the audio. If arecord exits (radio off, codec
    unplugged) it is restarted every ``retry`` seconds.
    """

    #: One packet at a time. By default arecord hands over 125 ms at once, more
    #: than the 100 ms that clients buffer by default.
    PERIOD_US = 10_000
    BUFFER_US = 200_000

    def __init__(
        self,
        device: str = AUTO,
        retry: float = 2.0,
        command: Sequence[str] | None = None,
    ) -> None:
        self.device = device
        self.retry = retry
        self.command = list(command) if command else None
        self._task: asyncio.Task | None = None
        self._proc: asyncio.subprocess.Process | None = None

    def _argv(self) -> list[str]:
        if self.command:
            return self.command
        device = find_audio_device() if self.device == AUTO else self.device
        return [
            "arecord", "-q", "-D", device, "-t", "raw",
            "-f", "S16_LE", "-r", str(AUDIO_SAMPLE_RATE), "-c", str(AUDIO_CHANNELS),
            "-F", str(self.PERIOD_US), "-B", str(self.BUFFER_US),
        ]  # fmt: skip

    async def start(self, on_chunk: ChunkCallback) -> None:
        program = self.command[0] if self.command else "arecord"
        if command_missing(program):
            log.error("%s not found; install alsa-utils", program)
        self._task = asyncio.create_task(self._run(on_chunk), name="arecord")

    async def _run(self, on_chunk: ChunkCallback) -> None:
        while True:
            try:
                argv = self._argv()
                self._proc = await asyncio.create_subprocess_exec(
                    *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                )
            except OSError as exc:
                log.warning("cannot start audio capture: %s", exc)
                await asyncio.sleep(self.retry)
                continue
            log.info("audio capture from %s started", self.device)
            assert self._proc.stdout is not None
            messages = asyncio.create_task(_read_messages(self._proc.stderr))
            try:
                while True:
                    on_chunk(await self._proc.stdout.readexactly(AUDIO_PCM_LEN))
            except asyncio.IncompleteReadError:
                pass
            except asyncio.CancelledError:
                messages.cancel()
                raise
            err = await messages
            await self._proc.wait()
            log.warning(
                "audio capture stopped (exit %s) %s", self._proc.returncode, err.decode(errors="replace").strip()
            )
            self._proc = None
            await asyncio.sleep(self.retry)

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self._proc is not None and self._proc.returncode is None:
            self._proc.kill()
            await self._proc.wait()
        self._proc = None


async def _read_messages(stream: asyncio.StreamReader) -> bytes:
    """Reads along, as arecord reports every overrun and stops when nobody reads. Returns the last."""
    last = b""
    while data := await stream.read(4096):
        last = data
        if b"overrun" in data:
            log.warning("sound from the radio was lost: the Pi was too busy to read it")
    return last


def command_missing(name: str) -> bool:
    return shutil.which(name) is None and not Path(name).exists()
