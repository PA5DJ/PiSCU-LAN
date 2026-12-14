"""Read spectrum scope frames from the radio's FTDI FT4222H (USB-to-SPI).

The radio exposes the FT4222 (VID:PID 0403:601c) only when its menu
OPERATION SETTING > GENERAL > SCU-LAN10 is ON. Settings below come from the
FT-710 write-up at https://www.vlsc.net/blog/ft710-usb-remote-control/ :
SPI master, single I/O, system clock 24 MHz / 64, CPOL idle high, CPHA
leading edge, slave select 0x01, 4096-byte reads, about 30 frames/s.

Uses FTDI's LibFT4222 through ctypes (Linux: ``libft4222.so``, which also
contains the D2XX calls; Windows: ``LibFT4222-64.dll`` + ``ftd2xx.dll``).

UNTESTED on hardware so far. Run this module on the Pi for phase 0::

    python -m piscu_lan.scope.ft4222 --frames 100 --out frames.bin
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import sys
import time
from pathlib import Path

FRAME_LEN = 4096

FT_OK = 0
FT_OPEN_BY_DESCRIPTION = 2

# FT4222 enums
SYS_CLK_60, SYS_CLK_24, SYS_CLK_48, SYS_CLK_80 = 0, 1, 2, 3
SPI_IO_SINGLE = 1
CLK_DIV = {2: 1, 4: 2, 8: 3, 16: 4, 32: 5, 64: 6, 128: 7, 256: 8, 512: 9}
CLK_IDLE_LOW, CLK_IDLE_HIGH = 0, 1
CLK_LEADING, CLK_TRAILING = 0, 1


class FT4222Error(OSError):
    pass


def _load_libraries(path: str | None) -> tuple[ctypes.CDLL, ctypes.CDLL]:
    """Return (libft4222, d2xx). On Linux they are the same library."""
    if path:
        lib = ctypes.CDLL(path)
        return lib, lib
    if sys.platform == "win32":
        lib = ctypes.WinDLL("LibFT4222-64.dll" if sys.maxsize > 2**32 else "LibFT4222.dll")
        return lib, ctypes.WinDLL("ftd2xx.dll")
    name = ctypes.util.find_library("ft4222") or "libft4222.so"
    lib = ctypes.CDLL(name)
    return lib, lib


class FT4222Device:
    """Thin ctypes wrapper. ``read_frame`` blocks for one 4096-byte SPI read."""

    def __init__(
        self,
        description: str = "FT4222 A",
        library: str | None = None,
        clock_div: int = 64,
        cpol: int = CLK_IDLE_HIGH,
        cpha: int = CLK_LEADING,
        slave_select: int = 0x01,
    ) -> None:
        self.description = description
        self.library = library
        self.clock_div = clock_div
        self.cpol = cpol
        self.cpha = cpha
        self.slave_select = slave_select
        self._lib: ctypes.CDLL | None = None
        self._d2xx: ctypes.CDLL | None = None
        self._handle = ctypes.c_void_p()
        self._buf = (ctypes.c_uint8 * FRAME_LEN)()

    def _check(self, status: int, what: str) -> None:
        if status != FT_OK:
            raise FT4222Error(f"{what} failed with status {status}")

    def open(self) -> None:
        try:
            self._lib, self._d2xx = _load_libraries(self.library)
        except OSError as exc:
            raise FT4222Error(f"cannot load LibFT4222: {exc}") from exc
        handle = ctypes.c_void_p()
        self._check(
            self._d2xx.FT_OpenEx(self.description.encode(), FT_OPEN_BY_DESCRIPTION, ctypes.byref(handle)),
            f"FT_OpenEx({self.description!r})",
        )
        self._handle = handle
        try:
            self._check(self._lib.FT4222_SetClock(handle, SYS_CLK_24), "FT4222_SetClock")
            self._check(
                self._lib.FT4222_SPIMaster_Init(
                    handle,
                    SPI_IO_SINGLE,
                    CLK_DIV[self.clock_div],
                    self.cpol,
                    self.cpha,
                    ctypes.c_uint8(self.slave_select),
                ),
                "FT4222_SPIMaster_Init",
            )
        except FT4222Error:
            self.close()
            raise

    def read_frame(self) -> bytes:
        if self._lib is None or not self._handle:
            raise FT4222Error("device not open")
        got = ctypes.c_uint16(0)
        self._check(
            self._lib.FT4222_SPIMaster_SingleRead(
                self._handle, self._buf, ctypes.c_uint16(FRAME_LEN), ctypes.byref(got), ctypes.c_int(1)
            ),
            "FT4222_SPIMaster_SingleRead",
        )
        if got.value != FRAME_LEN:
            raise FT4222Error(f"short SPI read: {got.value} bytes")
        return bytes(self._buf)

    def close(self) -> None:
        if self._lib is not None and self._handle:
            try:
                self._lib.FT4222_UnInitialize(self._handle)
            finally:
                if self._d2xx is not None:
                    self._d2xx.FT_Close(self._handle)
        self._handle = ctypes.c_void_p()


def describe_frame(frame: bytes) -> str:
    """One-line summary for phase 0 investigation."""
    from ..protocol.messages import find_spectrum_end

    lows = [i for i in range(len(frame)) if frame[i] <= 1]
    return (
        f"min={min(frame)} max={max(frame)} avg[0:850]={sum(frame[:850]) / 850:.0f} "
        f"avg[850:1700]={sum(frame[850:1700]) / 850:.0f} marker={find_spectrum_end(frame)} "
        f"bytes<=1 at {lows[:6]}{'...' if len(lows) > 6 else ''} tail={frame[-4:].hex()}"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Dump FT4222 scope frames (phase 0)")
    ap.add_argument("--frames", type=int, default=50)
    ap.add_argument("--out", type=Path, help="append raw 4096-byte frames to this file")
    ap.add_argument("--description", default="FT4222 A")
    ap.add_argument("--library", help="path to libft4222")
    ap.add_argument("--clock-div", type=int, default=64, choices=sorted(CLK_DIV))
    args = ap.parse_args(argv)

    dev = FT4222Device(args.description, args.library, args.clock_div)
    try:
        dev.open()
    except FT4222Error as exc:
        print(exc)
        print("Is the radio on, menu SCU-LAN10 = ON, and does `lsusb` show 0403:601c?")
        return 1
    out = args.out.open("ab") if args.out else None
    t0 = time.monotonic()
    try:
        for n in range(args.frames):
            frame = dev.read_frame()
            if out:
                out.write(frame)
            if n < 5 or n % 10 == 0:
                print(f"{n:4d} {describe_frame(frame)}")
    finally:
        dev.close()
        if out:
            out.close()
    dt = time.monotonic() - t0
    print(f"{args.frames} frames in {dt:.2f} s = {args.frames / dt:.1f} fps")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
