"""Tells PSK Reporter (pskreporter.info) which stations the Pi decoded, if the operator wants that.

As https://pskreporter.info/pskdev.html asks: IPFIX over UDP, at most one packet in five minutes unless it is full, not
in step with everybody's clock, and the same station on a band once an hour. Everything that is sent is public.
"""

from __future__ import annotations

import asyncio
import logging
import random
import socket
import struct
import time

from .. import __version__

log = logging.getLogger(__name__)

HOST, PORT = "report.pskreporter.info", 4739
EVERY = 300.0
AGAIN = 3600.0
#: Reports in a packet: with the longest callsigns it still fits in one Ethernet frame.
FULL = 40
#: The descriptors: callsign, locator and program of the receiver; and callsign, frequency, SNR, IMD, mode, source,
#: locator and time of a station that was heard.
RECEIVER = bytes.fromhex("00030024 99920003 0001 8002FFFF0000768F 8004FFFF0000768F 8008FFFF0000768F 0000")
SENDER = bytes.fromhex("00020044 99930008 8001FFFF0000768F 800500040000768F 800600010000768F 800700010000768F 800AFFFF0000768F "
                       "800B00010000768F 8003FFFF0000768F 00960004")  # fmt: skip


def _text(text: str) -> bytes:
    data = text.encode()[:254]
    return bytes([len(data)]) + data


def _set(number: int, data: bytes) -> bytes:
    data += bytes(-len(data) % 4)
    return struct.pack(">HH", number, len(data) + 4) + data


def _send(sock: socket.socket, packet: bytes) -> None:
    sock.sendto(packet, socket.getaddrinfo(HOST, PORT, socket.AF_INET, socket.SOCK_DGRAM)[0][4])


class Reporter:
    def __init__(self, send=_send) -> None:
        self._send = send
        self._socket: socket.socket | None = None  # one, so that all packets come from the same port
        self._id = random.getrandbits(32)
        self._number = 1  # counts records, not packets
        self._packets, self._told_how = 0, 0.0
        self._due = 0.0
        self._last: dict[tuple[str, str], float] = {}  # callsign, band -> when it was reported
        self._spots: list[tuple[str, int, int, str, str, int]] = []
        self.sent, self.at, self.problem = 0, 0.0, ""

    def state(self) -> dict:
        return {"sent": self.sent, "at": self.at, "waiting": len(self._spots), "problem": self.problem}

    def heard(self, call: str, band: str, hz: int, snr: int, mode: str, locator: str, at: float) -> None:
        now = time.monotonic()
        if now - self._last.get((call, band), -AGAIN) < AGAIN or len(self._spots) >= 1000:
            return
        self._last = {k: t for k, t in self._last.items() if now - t < AGAIN} if len(self._last) > 5000 else self._last
        self._last[call, band] = now
        self._spots.append((call, hz, max(-128, min(127, snr)), mode, locator, int(at)))

    def forget(self) -> None:
        """Nothing more goes out."""
        self._spots.clear()
        self._last.clear()
        self._due, self.problem = 0.0, ""

    def close(self) -> None:
        self.forget()
        if self._socket is not None:
            self._socket.close()
            self._socket = None

    def packet(self, call: str, locator: str) -> tuple[bytes, int]:
        """The next packet, and how many reports are in it."""
        spots, now = self._spots[:FULL], time.monotonic()
        body = b""
        if self._packets < 3 or now - self._told_how >= AGAIN - EVERY:
            body, self._told_how = RECEIVER + SENDER, now
        body += _set(0x9992, _text(call) + _text(locator) + _text(f"PiSCU-LAN {__version__}"))
        body += _set(0x9993, b"".join(
            _text(c) + struct.pack(">Ibb", hz, snr, 0) + _text(mode) + b"\x01" + _text(grid) + struct.pack(">I", at)
            for c, hz, snr, mode, grid, at in spots))  # fmt: skip
        head = struct.pack(">HHIII", 10, 16 + len(body), int(time.time()), self._number & 0xFFFFFFFF, self._id)
        return head + body, len(spots)

    async def tick(self, call: str, locator: str) -> None:
        """Called all the time: sends when it is due, or when a packet is full."""
        now = time.monotonic()
        if not self._due:
            self._due = now + random.uniform(60, 120)
        if not self._spots or not call or not locator or (now < self._due and len(self._spots) < FULL):
            return
        packet, count = self.packet(call, locator)
        self._due = now + EVERY + random.uniform(0, 30)
        try:
            if self._socket is None:
                self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            await asyncio.to_thread(self._send, self._socket, packet)
        except OSError as exc:
            if not self.problem:
                log.warning("PSK Reporter cannot be reached: %s", exc)
            self.problem = "PSK Reporter cannot be reached"  # they stay for the next time
            return
        del self._spots[:count]
        self._packets += 1
        self._number += count + 1
        self.sent, self.at, self.problem = self.sent + count, time.time(), ""
