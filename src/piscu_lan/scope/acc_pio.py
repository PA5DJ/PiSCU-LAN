"""Scope frames from the ACC socket of an FTDX10 / FTDX101, on a Raspberry Pi 5.
(The Pi 3, 4 and Zero 2 W read them through their audio port: see acc_pcm.py.)

The scope leaves these radios on the 13-pin ACC socket as SPI, with the
radio as master: CS (pin 6) low about 25 times a second, a ~2 MHz clock
(pin 5), 4096 bytes per frame on DATA2 (pin 4). The radio only streams while
its once-a-second ``alive\\0`` on CNT TX (pin 12) is echoed back on CNT RX
(pin 11); a link between the two is enough.

Linux cannot follow that clock, but the PIO hardware in the Pi 5's RP1 chip
can. ``native/piscu-acc-pio.c`` programs it and writes the frames to its
stdout; this module runs that program. To check the wiring::

    piscu-acc-dump --frames 100
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import shutil
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from ..protocol.constants import SCOPE_BODY_LEN
from .sources import FrameCallback, RateLimiter, usb_to_network

log = logging.getLogger(__name__)

HELPER = "piscu-acc-pio"
DEFAULT_GPIO = 23  # DATA; CS and CLOCK are the next two


def helper_command(gpio: int = DEFAULT_GPIO, pcm_pins: bool = False) -> list[str]:
    """The installer puts the helper next to this program's Python.
    ``pcm_pins``: wired as a Pi 3 or 4 (clock GPIO 18, data GPIO 20, no CS)."""
    beside = Path(sys.executable).parent / HELPER
    program = str(beside) if beside.exists() else shutil.which(HELPER) or HELPER
    return [program, "-p"] if pcm_pins else [program, "-g", str(gpio)]


class AccPioScope:
    """Scope source. Implements ``ScopeSource``; restarts the helper when it stops."""

    def __init__(
        self,
        gpio: int = DEFAULT_GPIO,
        transform: str = "passthrough",
        max_fps: float = 25.0,
        retry: float = 2.0,
        command: Sequence[str] | None = None,
    ) -> None:
        usb_to_network(bytes(SCOPE_BODY_LEN), transform)  # validate early
        self.command = list(command or helper_command(gpio))
        self.transform = transform
        self.limiter = RateLimiter(max_fps)
        self.retry = retry
        self.frames = 0
        self._task: asyncio.Task | None = None

    async def start(self, on_frame: FrameCallback) -> None:
        self._task = asyncio.create_task(self._run(on_frame), name="acc-scope")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _run(self, on_frame: FrameCallback) -> None:
        last_error = ""
        while True:
            try:
                await self._run_once(on_frame)
                error = "stopped"
            except OSError as exc:
                error = str(exc)
            if error != last_error:
                log.warning("ACC scope: %s: %s", Path(self.command[0]).name, error)
                last_error = error
            await asyncio.sleep(self.retry)

    async def _run_once(self, on_frame: FrameCallback) -> None:
        proc = await asyncio.create_subprocess_exec(
            *self.command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        messages = asyncio.create_task(self._log_messages(proc.stderr))
        try:
            await self._read(proc.stdout, on_frame)
        except asyncio.IncompleteReadError:
            await messages  # why it stopped
        finally:
            messages.cancel()
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await proc.wait()

    async def _read(self, stream: asyncio.StreamReader, on_frame: FrameCallback) -> None:
        """Until the stream ends, with IncompleteReadError. The helper writes whole frames."""
        while True:
            self._pass_on(await stream.readexactly(SCOPE_BODY_LEN), on_frame)

    def _pass_on(self, frame: bytes, on_frame: FrameCallback) -> None:
        self.frames += 1
        if self.limiter.allow():
            on_frame(usb_to_network(frame, self.transform))

    @staticmethod
    async def _log_messages(stream: asyncio.StreamReader) -> None:
        while line := await stream.readline():
            log.info("ACC scope: %s", line.decode(errors="replace").strip())


def describe_acc_frame(frame: bytes) -> str:
    """One-line summary of an ACC frame (FTDX101 / FTDX10 layout)."""
    main = frame[:850]
    sub = frame[850:1700]
    vfo = int.from_bytes(frame[3038:3042], "big")
    radio = "FTDX10" if not any(sub) and 30_000 <= vfo <= 75_000_000 else "FTDX101"
    if radio == "FTDX101":
        vfo = int.from_bytes(frame[3068:3072], "big")
    return (
        f"{radio:7s} VFO {vfo / 1e6:.6f} MHz  main: floor {255 - sorted(main)[425]} peak {255 - min(main)}"
        f"  sub: {'on' if any(sub) else 'none'}"
    )


async def dump(scope: AccPioScope, count: int, out: Path | None) -> int:
    frames: asyncio.Queue[bytes] = asyncio.Queue()
    file = out.open("ab") if out else None
    await scope.start(frames.put_nowait)
    n, t0 = 0, time.monotonic()
    try:
        while n < count:
            try:
                frame = await asyncio.wait_for(frames.get(), 5.0)
            except TimeoutError:
                print("No frames: is the radio on, and is the link between ACC pins 11 and 12 in place?")
                break
            if n == 0:
                t0 = time.monotonic()
            if file:
                file.write(frame)
            if n < 5 or n % 25 == 0:
                print(f"{n:4d}  {describe_acc_frame(frame)}")
            n += 1
    finally:
        await scope.stop()
        if file:
            file.close()
    if n > 1:
        print(f"{n} frames, {(n - 1) / max(time.monotonic() - t0, 1e-3):.1f} per second")
    return 0 if n else 1


def main(argv: list[str] | None = None) -> int:
    from .. import detect
    from .acc_pcm import AccPcmScope, AccPioStreamScope

    ap = argparse.ArgumentParser(description="Show scope frames from the radio's ACC socket")
    ap.add_argument("--method", choices=["auto", detect.PIO, detect.PCM], default="auto",
                    help="pio: Raspberry Pi 5; pcm: Pi 3, 4 or Zero 2 W (default: as this Pi)")
    ap.add_argument("--gpio", type=int, default=DEFAULT_GPIO, help="pio: GPIO of DATA; CS and CLOCK are the next two")
    ap.add_argument("--pcm-pins", action="store_true", help="pio: wired as a Pi 3 or 4 (pins 12 and 38, no CS)")
    ap.add_argument("--frames", type=int, default=50)
    ap.add_argument("--out", type=Path, help="append raw 4096-byte frames to this file")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    method = args.method if args.method != "auto" else detect.scope_method(detect.pi_model()) or detect.PIO
    print(f"Reading through the {'audio port (PCM)' if method == detect.PCM else 'PIO'}.")
    print("Stop the service first if it runs: sudo systemctl stop piscu-lan")
    if method == detect.PCM:
        scope = AccPcmScope(max_fps=0)
    elif args.pcm_pins:
        scope = AccPioStreamScope(max_fps=0)
    else:
        scope = AccPioScope(args.gpio, max_fps=0)
    return asyncio.run(dump(scope, args.frames, args.out))


if __name__ == "__main__":
    raise SystemExit(main())
