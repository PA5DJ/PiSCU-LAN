"""TX audio sinks: they play the client's audio into the radio.

``begin`` is called at key-down, ``write`` for every 10 ms packet (640 bytes,
16 kHz, S16LE stereo) and ``end`` at key-up. None of them block.
"""

from __future__ import annotations

import asyncio
import logging
import wave
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from ..protocol.constants import AUDIO_CHANNELS, AUDIO_SAMPLE_RATE
from .sources import command_missing

log = logging.getLogger(__name__)


class AudioSink(Protocol):
    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    def begin(self) -> None: ...
    def write(self, pcm: bytes) -> None: ...
    def end(self) -> None: ...


class AplayAudio:
    """Plays to ALSA with ``aplay`` (Linux), one process per transmission.

    ALSA's own buffer is the jitter buffer: aplay starts playing once
    ``buffer_ms`` of audio is in, and fills up again after an underrun.
    """

    #: Packets held while aplay starts or stalls (500 ms); beyond that the oldest go.
    QUEUE_LEN = 50

    def __init__(
        self,
        device: str = "plughw:CARD=CODEC,DEV=0",
        buffer_ms: int = 100,
        command: Sequence[str] | None = None,
    ) -> None:
        self.device = device
        self.command = list(command) if command else [
            "aplay", "-q", "-D", device, "-t", "raw",
            "-f", "S16_LE", "-r", str(AUDIO_SAMPLE_RATE), "-c", str(AUDIO_CHANNELS),
            "-B", str(buffer_ms * 1000),
        ]  # fmt: skip
        self._task: asyncio.Task | None = None
        self._queue: asyncio.Queue[bytes] | None = None

    async def start(self) -> None:
        if command_missing(self.command[0]):
            log.error("%s not found; install alsa-utils", self.command[0])

    async def stop(self) -> None:
        self.end()
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    def begin(self) -> None:
        self.end()
        self._queue = asyncio.Queue(self.QUEUE_LEN)
        self._task = asyncio.create_task(self._play(self._queue, self._task), name="aplay")

    def write(self, pcm: bytes) -> None:
        if self._queue is None:
            return
        if self._queue.full():
            self._queue.get_nowait()
        self._queue.put_nowait(pcm)

    def end(self) -> None:
        self._queue = None
        if self._task is not None:
            self._task.cancel()

    async def _play(self, queue: asyncio.Queue[bytes], previous: asyncio.Task | None) -> None:
        if previous is not None:  # it must let go of the device first
            await asyncio.gather(previous, return_exceptions=True)
        try:
            proc = await asyncio.create_subprocess_exec(
                *self.command, stdin=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
        except OSError as exc:
            log.warning("cannot start %s: %s", self.command[0], exc)
            return
        assert proc.stdin is not None and proc.stderr is not None
        try:
            while True:
                proc.stdin.write(await queue.get())
                await proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            err = (await proc.stderr.read()).decode(errors="replace").strip()
            log.warning("TX audio playback stopped: %s", err or "aplay exited")
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await proc.wait()


class WavFileSink:
    """Records the TX audio to a WAV file, for testing without a radio."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self._wav: wave.Wave_write | None = None

    async def start(self) -> None:
        self._wav = wave.open(self.path, "wb")
        self._wav.setnchannels(AUDIO_CHANNELS)
        self._wav.setsampwidth(2)
        self._wav.setframerate(AUDIO_SAMPLE_RATE)

    async def stop(self) -> None:
        if self._wav is not None:
            self._wav.close()
            self._wav = None

    def begin(self) -> None:
        pass

    def write(self, pcm: bytes) -> None:
        if self._wav is not None:
            self._wav.writeframes(pcm)

    def end(self) -> None:
        pass
