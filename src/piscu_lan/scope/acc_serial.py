"""Scope frames from the radio's ACC socket, through an ESP32-S3 "ACC pipe".

On the FTDX10 and FTdx101 the scope leaves the radio on the 13-pin ACC
socket as SPI, with the radio as master: CS (pin 6) low 25 times a second,
a ~2 MHz clock (pin 5), 4096 bytes per frame on DATA2 (pin 4). The radio
only streams while its once-a-second ``alive\\0`` heartbeat on CNT TX
(pin 12, 115200 Bd) is echoed back on CNT RX (pin 11); a wire link between
the two is enough.

A Raspberry Pi cannot reliably be an SPI *slave* at 2 MHz, so an ESP32-S3
running the firmware of https://github.com/mm5agm/Yaesu_ACC_Spectrum
(GPL-3.0) reads the SPI and sends each frame over its native USB port
(USB ID 303A:1001) in packets of::

    'Y' 'A' | type ('F' frame, 'T' status text) | flags (bit 0: cut short)
    | length (u16 LE) | sequence (u16 LE) | payload

This module reads that stream. Run it on its own to check the board::

    python -m piscu_lan.scope.acc_serial --port auto --frames 100
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..protocol.constants import SCOPE_BODY_LEN
from .sources import FrameCallback, RateLimiter, usb_to_network

log = logging.getLogger(__name__)

MAGIC = b"YA"
TYPE_FRAME = 0x46  # 'F'
TYPE_TEXT = 0x54  # 'T'
FLAG_CUT_SHORT = 0x01
HEADER_LEN = 8
MAX_PAYLOAD = 9000  # the firmware's buffer is 8192

#: USB ID of the ESP32-S3's native USB (CDC) port.
ESP32S3_USB_ID = (0x303A, 0x1001)


@dataclass(frozen=True, slots=True)
class AccPacket:
    type: int
    flags: int
    seq: int
    payload: bytes

    @property
    def is_frame(self) -> bool:
        return self.type == TYPE_FRAME

    @property
    def text(self) -> str:
        return self.payload.decode("ascii", errors="replace")


class AccPacketReader:
    """Incremental parser for the board's byte stream, with resynchronisation."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self._last_seq: int | None = None
        self.lost = 0  # packets missing according to the sequence numbers
        self.skipped_bytes = 0  # garbage skipped while resynchronising

    def feed(self, data: bytes) -> list[AccPacket]:
        self._buf += data
        out: list[AccPacket] = []
        buf = self._buf
        while True:
            start = buf.find(MAGIC)
            if start < 0:
                keep = 1 if buf.endswith(b"Y") else 0
                self.skipped_bytes += len(buf) - keep
                del buf[: len(buf) - keep]
                break
            if start:
                self.skipped_bytes += start
                del buf[:start]
            if len(buf) < HEADER_LEN:
                break
            ptype, flags = buf[2], buf[3]
            length = int.from_bytes(buf[4:6], "little")
            if ptype not in (TYPE_FRAME, TYPE_TEXT) or length > MAX_PAYLOAD:
                # Not a real header: "YA" inside frame data. Skip one byte.
                self.skipped_bytes += 1
                del buf[:1]
                continue
            if len(buf) < HEADER_LEN + length:
                break
            seq = int.from_bytes(buf[6:8], "little")
            payload = bytes(buf[HEADER_LEN : HEADER_LEN + length])
            del buf[: HEADER_LEN + length]
            if self._last_seq is not None:
                self.lost += (seq - self._last_seq - 1) & 0xFFFF
            self._last_seq = seq
            out.append(AccPacket(ptype, flags, seq, payload))
        return out


def find_board_port() -> str | None:
    """The first serial port with the ESP32-S3's native USB ID, if any."""
    from serial.tools import list_ports

    for p in list_ports.comports():
        if (p.vid, p.pid) == ESP32S3_USB_ID:
            return p.device
    return None


def open_board(port: str):
    """Open the board's port with DTR and RTS low: toggling them resets an ESP32-S3."""
    import serial

    if port == "auto":
        found = find_board_port()
        if found is None:
            raise OSError("no ESP32-S3 (USB 303A:1001) found")
        port = found
    ser = serial.Serial()
    ser.port = port
    ser.baudrate = 115200  # ignored by USB CDC
    ser.timeout = 0.1
    ser.dtr = False
    ser.rts = False
    ser.open()
    return ser


class AccSerialScope:
    """Scope source reading the ESP32 ACC pipe. Implements ``ScopeSource``.

    ``opener`` returns an object with ``read(n)`` and ``close()`` (a pyserial
    port); it is retried every ``retry`` seconds when the board is missing.
    """

    def __init__(
        self,
        port: str = "auto",
        transform: str = "passthrough",
        max_fps: float = 25.0,
        retry: float = 2.0,
        opener: Callable[[str], object] = open_board,
    ) -> None:
        usb_to_network(bytes(SCOPE_BODY_LEN), transform)  # validate early
        self.port = port
        self.transform = transform
        self.limiter = RateLimiter(max_fps)
        self.retry = retry
        self.opener = opener
        self.paused = threading.Event()  # set while transmitting (phase 4)
        self.frames = 0
        self.bad_frames = 0
        self.last_status = ""
        self.reader = AccPacketReader()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._on_frame: FrameCallback | None = None

    async def start(self, on_frame: FrameCallback) -> None:
        self._loop = asyncio.get_running_loop()
        self._on_frame = on_frame
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="acc-scope", daemon=True)
        self._thread.start()

    def handle_packet(self, pkt: AccPacket) -> bytes | None:
        """Process one packet; returns a network scope body to send, or None."""
        if not pkt.is_frame:
            self.last_status = pkt.text
            log.debug("ACC board: %s", pkt.text)
            return None
        if len(pkt.payload) != SCOPE_BODY_LEN or pkt.flags & FLAG_CUT_SHORT:
            self.bad_frames += 1
            log.debug("ACC frame of %d bytes (flags %d) dropped", len(pkt.payload), pkt.flags)
            return None
        self.frames += 1
        if self.paused.is_set() or not self.limiter.allow():
            return None
        return usb_to_network(pkt.payload, self.transform)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                ser = self.opener(self.port)
            except OSError as exc:
                log.warning("ACC scope board: %s", exc)
                self._stop.wait(self.retry)
                continue
            log.info("ACC scope board open on %s", getattr(ser, "port", self.port))
            self.reader = AccPacketReader()
            try:
                while not self._stop.is_set():
                    data = ser.read(8192)
                    if not data:
                        continue
                    for pkt in self.reader.feed(data):
                        body = self.handle_packet(pkt)
                        if body is not None and self._loop is not None and self._on_frame is not None:
                            self._loop.call_soon_threadsafe(self._on_frame, body)
            except OSError as exc:  # SerialException is an OSError
                log.warning("ACC scope board lost: %s", exc)
                self._stop.wait(self.retry)
            finally:
                try:
                    ser.close()
                except OSError:
                    pass

    async def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            await asyncio.get_running_loop().run_in_executor(None, self._thread.join, 3.0)
            self._thread = None


def describe_acc_frame(frame: bytes) -> str:
    """One-line summary of an ACC frame (FTdx101 / FTDX10 layout)."""
    main = frame[:850]
    sub = frame[850:1700]
    radio = "FTDX10" if not any(sub) and not any(frame[3050:3102]) else "FTdx101"
    vfo = int.from_bytes(frame[3038:3042] if radio == "FTDX10" else frame[3068:3072], "big")
    return (
        f"{radio:7s} VFO {vfo / 1e6:.6f} MHz  main: floor {255 - sorted(main)[425]} peak {255 - min(main)}"
        f"  sub: {'on' if any(sub) else 'none'}  byte1700=0x{frame[1700]:02x}"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read scope frames from an ESP32 ACC pipe")
    ap.add_argument("--port", default="auto", help="serial port, or auto (USB 303A:1001)")
    ap.add_argument("--frames", type=int, default=50)
    ap.add_argument("--out", type=Path, help="append raw 4096-byte frames to this file")
    args = ap.parse_args(argv)

    try:
        ser = open_board(args.port)
    except OSError as exc:
        print(exc)
        return 1
    reader = AccPacketReader()
    out = args.out.open("ab") if args.out else None
    n = 0
    t0 = time.monotonic()
    deadline = t0 + max(5.0, args.frames / 10)
    try:
        while n < args.frames and time.monotonic() < deadline:
            for pkt in reader.feed(ser.read(8192)):
                if not pkt.is_frame:
                    print(f"status: {pkt.text}")
                    continue
                if out:
                    out.write(pkt.payload)
                if n < 5 or n % 25 == 0:
                    print(f"{n:4d} {len(pkt.payload)} B  {describe_acc_frame(pkt.payload)}")
                n += 1
    finally:
        ser.close()
        if out:
            out.close()
    dt = time.monotonic() - t0
    print(f"{n} frames in {dt:.1f} s = {n / dt:.1f} fps, lost {reader.lost}, skipped {reader.skipped_bytes} bytes")
    if n == 0:
        print("No frames: is the pin 11-12 heartbeat link in place, and the radio on?")
    return 0 if n else 1


if __name__ == "__main__":
    raise SystemExit(main())
