"""A BCD controller on a serial port of this computer: it gets the band as a number from 0 to 15, for a filter or an amplifier.

It is the one of Station Manager: 9600 baud, "SET <number>". Some say READY when the port opens, others answer OK to HELLO.

The radio's own serial ports are never offered and never opened: opening the second one of a CP2105 can key the transmitter.
So a port is kept by what is plugged in, not by its name: that can be the radio's after a restart.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import threading
from collections.abc import Callable

from ..detect import CP2105_USB_ID
from .base import Log, PluginError

BANDS = (("160m", 1_800_000, 2_000_000), ("80m", 3_500_000, 4_000_000), ("60m", 5_250_000, 5_450_000), ("40m", 7_000_000, 7_300_000),
         ("30m", 10_100_000, 10_150_000), ("20m", 14_000_000, 14_350_000), ("17m", 18_068_000, 18_168_000), ("15m", 21_000_000, 21_450_000),
         ("12m", 24_890_000, 24_990_000), ("10m", 28_000_000, 29_700_000), ("6m", 50_000_000, 54_000_000), ("4m", 70_000_000, 70_500_000),
         ("2m", 144_000_000, 148_000_000), ("70cm", 430_000_000, 440_000_000), ("23cm", 1_240_000_000, 1_300_000_000))  # fmt: skip
#: How long to wait for READY, and then for the answer to HELLO (s). An Arduino starts again when its port opens.
READY_WAIT, HELLO_WAIT = 4.0, 2.0
#: How often to see whether it is still plugged in (s).
LOOK = 1.0


def _all() -> list:
    from serial.tools import list_ports

    return list(list_ports.comports())


def _identity(port: object) -> str:
    usb, _, part = (port.location or "").partition(":")
    return f"{port.vid:04x}:{port.pid:04x}:{port.serial_number or usb or port.device}:{part}"


def ports(radio_port: str) -> list[dict[str, str]]:
    """The USB serial ports that are not the radio's: {"id", "name"}. Blocks."""
    radio = os.path.realpath(radio_port) if radio_port.startswith("/") else radio_port
    found, out = _all(), []
    # A radio with other USB than we know: no other port of the same device either.
    its = {(p.location or "").partition(":")[0] for p in found if p.device in (radio, radio_port)} - {""}
    for p in found:
        words = f"{p.interface or ''} {p.description or ''}".lower()
        if p.vid is None or p.device in (radio, radio_port) or (p.location or "").partition(":")[0] in its:
            continue
        if (p.vid, p.pid) == CP2105_USB_ID or "enhanced" in words or "standard com" in words:
            continue
        out.append({"id": _identity(p), "name": f"{p.description or p.product or 'Serial port'} ({p.device})"[:100], "device": p.device})
    return sorted(out, key=lambda p: p["device"])


def _open(device: str) -> object:
    import serial

    return serial.Serial(device, 9600, timeout=0.2, write_timeout=1.0, **({"exclusive": True} if os.name == "posix" else {}))


class Bcd:
    title = "BCD controller"

    def __init__(self, identity: str, radio_port: Callable[[], str], log: Log) -> None:
        self._identity, self._radio_port, self.log = identity, radio_port, log
        self.connected = False
        self.problem = ""
        self.value: int | None = None  # what it was told, since it was connected
        self._serial = None
        self._one = threading.Lock()
        self._end = threading.Event()

    async def run(self) -> None:
        self._end.clear()
        opening = asyncio.ensure_future(asyncio.to_thread(self._connect))
        try:
            await asyncio.shield(opening)
        except asyncio.CancelledError:
            self._end.set()  # the thread closes the port
            with contextlib.suppress(PluginError):
                await opening
            await asyncio.to_thread(self._close)
            raise
        try:
            self.value, self.connected = None, True
            self.log.add("info", "BCD: connected")
            while True:
                await asyncio.sleep(LOOK)
                await asyncio.to_thread(self._alive)
        finally:
            self.value, self.connected = None, False
            await asyncio.to_thread(self._close)

    def _connect(self) -> None:
        try:
            found = next((p for p in ports(self._radio_port()) if p["id"] == self._identity), None)
            if found is None:
                raise PluginError("the BCD controller is not plugged in")
            self._serial = _open(found["device"])
            self._hello()
        except (OSError, ValueError) as exc:  # SerialException is an OSError
            self._close()
            raise PluginError(f"the serial port of the BCD controller cannot be used: {exc}") from None
        except PluginError:
            self._close()
            raise

    def _hello(self) -> None:
        if self._hears(b"READY", READY_WAIT) or self._end.is_set():
            return
        self._serial.write(b"HELLO\n")
        if not self._hears(b"OK", HELLO_WAIT):
            self.log.add("info", "BCD: it does not say anything; going on")

    def _hears(self, word: bytes, wait: float) -> bool:
        heard = b""
        for _ in range(round(wait / 0.2)):
            if self._end.is_set():
                break
            heard = (heard + self._serial.read(64))[-200:]
            if word in heard:
                return True
        return False

    def _alive(self) -> None:
        try:
            with self._one:
                if self._serial is not None:
                    self._serial.read(self._serial.in_waiting)  # raises when it was pulled out
        except OSError:
            raise PluginError("the BCD controller was unplugged") from None

    def _close(self) -> None:
        with self._one, contextlib.suppress(Exception):
            ser, self._serial = self._serial, None
            if ser is not None:
                ser.close()

    async def set(self, value: object) -> None:
        def write() -> None:
            with self._one:
                if self._serial is None:
                    raise PluginError("there is no connection with the BCD controller")
                self._serial.write(f"SET {value}\n".encode("ascii"))

        try:
            await asyncio.to_thread(write)
        except OSError as exc:
            raise PluginError(f"the BCD controller cannot be reached: {exc}") from None
        self.value = value
        self.log.add("tx", f"BCD: SET {value}")


def wish(hz: int | None, numbers: tuple[int, ...], zero: bool) -> int | None:
    """What it should be told for a frequency; None: nothing."""
    if not hz:
        return None
    return next((numbers[i] for i, (_, start, stop) in enumerate(BANDS) if start <= hz <= stop), 0 if zero else None)
