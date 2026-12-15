"""TX audio sinks: they play the network client's audio into the radio.

The stream is transparent and always on, like RX audio in the other
direction: whatever the client sends is played. Whether the radio transmits
it is up to CAT. ``write`` takes 10 or 20 ms of 16 kHz S16LE stereo and never
blocks.
"""

from __future__ import annotations

import asyncio
import logging
import os
import wave
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from ..detect import AUTO, find_audio_device
from ..protocol.constants import AUDIO_CHANNELS, AUDIO_SAMPLE_RATE
from .sources import command_missing

log = logging.getLogger(__name__)


class AudioSink(Protocol):
    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    def write(self, pcm: bytes) -> None: ...


class AplayAudio:
    """Plays to ALSA with ``aplay`` (Linux), which keeps running.

    ALSA's own buffer is the jitter buffer: playback starts once ``buffer_ms``
    of audio is in, and again after the client paused. Between us and aplay
    is only a small pipe; when that is full, packets are dropped. So the delay
    cannot grow, even if the PC's sound clock runs faster than the radio's.

    If aplay exits (radio off, codec unplugged) it is restarted every
    ``retry`` seconds.
    """

    #: 128 ms of audio.
    PIPE_SIZE = 8192

    def __init__(
        self,
        device: str = AUTO,
        buffer_ms: int = 200,
        retry: float = 2.0,
        command: Sequence[str] | None = None,
    ) -> None:
        self.device = device
        self.buffer_ms = buffer_ms
        self.retry = retry
        self.command = list(command) if command else None
        self.dropped = 0
        self._task: asyncio.Task | None = None
        self._pipe: int | None = None  # write end, while aplay runs

    def _argv(self) -> list[str]:
        if self.command:
            return self.command
        device = find_audio_device() if self.device == AUTO else self.device
        return [
            "aplay", "-q", "-D", device, "-t", "raw",
            "-f", "S16_LE", "-r", str(AUDIO_SAMPLE_RATE), "-c", str(AUDIO_CHANNELS),
            "-B", str(self.buffer_ms * 1000),
        ]  # fmt: skip

    async def start(self) -> None:
        program = self.command[0] if self.command else "aplay"
        if command_missing(program):
            log.error("%s not found; install alsa-utils", program)
        self._task = asyncio.create_task(self._run(), name="aplay")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    def write(self, pcm: bytes) -> None:
        if self._pipe is None:
            return
        try:
            # At most PIPE_BUF bytes, so all of it is written or nothing.
            os.write(self._pipe, pcm)
        except BlockingIOError:
            self.dropped += 1
        except OSError:
            pass  # aplay just exited; _run notices

    async def _run(self) -> None:
        while True:
            try:
                await self._play()
            except OSError as exc:
                log.warning("cannot start TX audio: %s", exc)
            await asyncio.sleep(self.retry)

    async def _play(self) -> None:
        argv = self._argv()
        read_end, write_end = os.pipe()
        try:
            os.set_blocking(write_end, False)
            _limit_pipe(write_end, self.PIPE_SIZE)
            proc = await asyncio.create_subprocess_exec(*argv, stdin=read_end, stderr=asyncio.subprocess.PIPE)
        except BaseException:
            os.close(write_end)
            raise
        finally:
            os.close(read_end)
        self._pipe = write_end
        log.info("TX audio playback started")
        assert proc.stderr is not None
        last = b""
        try:
            # Keep reading: aplay reports every underrun, also with -q, and
            # would block on a full pipe.
            while data := await proc.stderr.read(4096):
                last = data
            await proc.wait()
            log.warning("TX audio playback stopped (exit %s) %s", proc.returncode, last.decode(errors="replace").strip())
        finally:
            self._pipe = None
            os.close(write_end)
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await proc.wait()


def _limit_pipe(fd: int, size: int) -> None:
    try:
        import fcntl

        fcntl.fcntl(fd, fcntl.F_SETPIPE_SZ, size)
    except (ImportError, AttributeError, OSError):
        pass  # not Linux: the system's own size applies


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

    def write(self, pcm: bytes) -> None:
        if self._wav is not None:
            self._wav.writeframes(pcm)
