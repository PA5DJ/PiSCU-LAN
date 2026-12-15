"""Byte transports to the radio's CAT port."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Protocol

from ..detect import AUTO, find_cat_port
from ..protocol.constants import BINARY_CAT_LENGTHS

log = logging.getLogger(__name__)

DataCallback = Callable[[bytes], None]


class CatTransport(Protocol):
    async def open(self, on_data: DataCallback) -> None: ...
    async def write(self, data: bytes) -> None: ...
    async def close(self) -> None: ...


class FrameSplitter:
    """Turns a CAT byte stream into ``;``-terminated frames.

    Answers with binary data may have a ``;`` inside. Those have a fixed
    length, which ``set_binary`` gives per prefix. Frames are latin-1 text, so
    every byte survives.
    """

    def __init__(self, max_len: int = 1024) -> None:
        self._buf = bytearray()
        self._max_len = max_len
        self.set_binary(BINARY_CAT_LENGTHS)

    def set_binary(self, lengths: Mapping[str, int]) -> None:
        self._binary = [(prefix.encode("latin-1"), length) for prefix, length in lengths.items()]

    def _frame_end(self) -> int:
        """Length of the first frame in the buffer, 0 if it is not complete."""
        for prefix, length in self._binary:
            if self._buf.startswith(prefix):
                # An ordinary answer with the same first letters ends at its first ";",
                # with the next answer behind it.
                if len(self._buf) < length:
                    return 0
                if self._buf[length - 1 : length] == b";":
                    return length
                break
        return self._buf.find(b";") + 1

    def feed(self, data: bytes) -> list[str]:
        self._buf += data
        frames: list[str] = []
        while True:
            self._buf = self._buf.lstrip(b"\r\n\x00 ")
            end = self._frame_end()
            if not end:
                break
            text = self._buf[:end].decode("latin-1")
            del self._buf[:end]
            if text != ";":
                frames.append(text)
        longest = max((n for p, n in self._binary if self._buf.startswith(p)), default=0)
        if len(self._buf) > max(self._max_len, longest):
            log.warning("discarding %d bytes of unterminated CAT data", len(self._buf))
            self._buf.clear()
        return frames


class SerialTransport:
    """CAT over the radio's USB serial port (CP2105 "Enhanced COM Port").

    A reader thread feeds the asyncio loop. If the port disappears (radio
    switched off, cable pulled) it is reopened every ``retry`` seconds. With
    url "auto" the port is looked up again each time, as its name may change.
    """

    def __init__(
        self,
        url: str,
        baudrate: int = 38400,
        rtscts: bool = False,
        rts: bool | None = True,
        retry: float = 2.0,
    ) -> None:
        self.url = url
        self.baudrate = baudrate
        self.rtscts = rtscts
        self.rts = rts
        self.retry = retry
        self._serial = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cat-write")
        self._loop: asyncio.AbstractEventLoop | None = None
        self._on_data: DataCallback | None = None

    @property
    def connected(self) -> bool:
        return self._serial is not None

    async def open(self, on_data: DataCallback) -> None:
        self._loop = asyncio.get_running_loop()
        self._on_data = on_data
        self._try_open()
        self._thread = threading.Thread(target=self._reader, name="cat-read", daemon=True)
        self._thread.start()

    def _try_open(self) -> bool:
        import serial  # imported here so the rest works without pyserial

        try:
            url = find_cat_port() if self.url == AUTO else self.url
            ser = serial.serial_for_url(
                url,
                baudrate=self.baudrate,
                bytesize=8,
                parity="N",
                stopbits=1,
                rtscts=self.rtscts,
                timeout=0.05,
                write_timeout=1.0,
            )
            if self.rts is not None and not self.rtscts:
                ser.rts = self.rts
        except (serial.SerialException, OSError, ValueError) as exc:
            log.warning("cannot open CAT port %s: %s", self.url, exc)
            return False
        with self._lock:
            self._serial = ser
        log.info("CAT port %s open at %d Bd", url, self.baudrate)
        return True

    def _drop(self, exc: Exception) -> None:
        log.warning("CAT port %s lost: %s", self.url, exc)
        with self._lock:
            ser, self._serial = self._serial, None
        if ser is not None:
            try:
                ser.close()
            except Exception:  # noqa: BLE001
                pass

    def _reader(self) -> None:
        while not self._stop.is_set():
            ser = self._serial
            if ser is None:
                if self._stop.wait(self.retry):
                    break
                self._try_open()
                continue
            try:
                data = ser.read(ser.in_waiting or 1)
            except Exception as exc:  # noqa: BLE001  (SerialException, OSError, ...)
                if not self._stop.is_set():
                    self._drop(exc)
                continue
            if data and self._loop is not None and self._on_data is not None:
                self._loop.call_soon_threadsafe(self._on_data, data)

    def _write_blocking(self, data: bytes) -> None:
        ser = self._serial
        if ser is None:
            log.debug("CAT port closed, dropped %r", data)
            return
        try:
            ser.write(data)
        except Exception as exc:  # noqa: BLE001
            self._drop(exc)

    async def write(self, data: bytes) -> None:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(self._writer, self._write_blocking, data)

    async def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            await asyncio.get_running_loop().run_in_executor(None, self._thread.join, 2.0)
        with self._lock:
            ser, self._serial = self._serial, None
        if ser is not None:
            ser.close()
        self._writer.shutdown(wait=False)
