"""GPIO lines of the Raspberry Pi through the kernel's character device (GPIO v2 uAPI).

No library needed: a few ioctls on ``/dev/gpiochipN``, the same on a Pi 3, 4 and 5.
The chip with the 40-pin header is found by its label. Lines given back (or the
program stopping) return to inputs.
"""

from __future__ import annotations

import ctypes
import fcntl
import os
from collections.abc import Iterable
from pathlib import Path

#: Labels of the chip with the header's GPIOs: Pi 3 / Zero 2 W, Pi 4, Pi 5.
HEADER_CHIPS = ("pinctrl-bcm2835", "pinctrl-bcm2711", "pinctrl-rp1")

FLAG_INPUT = 1 << 2
FLAG_OUTPUT = 1 << 3
FLAG_EDGE_RISING = 1 << 4
FLAG_EDGE_FALLING = 1 << 5
FLAG_BIAS_PULL_UP = 1 << 8
FLAG_BIAS_PULL_DOWN = 1 << 9

ATTR_ID_OUTPUT_VALUES = 2
MAX_LINES = 64
EVENT_SIZE = 48  # struct gpio_v2_line_event


def _iowr(nr: int, size: int, read_only: bool = False) -> int:
    return ((2 if read_only else 3) << 30) | (size << 16) | (0xB4 << 8) | nr


class _ChipInfo(ctypes.Structure):
    _fields_ = [("name", ctypes.c_char * 32), ("label", ctypes.c_char * 32), ("lines", ctypes.c_uint32)]


class _Attribute(ctypes.Structure):
    _fields_ = [("id", ctypes.c_uint32), ("padding", ctypes.c_uint32), ("value", ctypes.c_uint64)]


class _ConfigAttribute(ctypes.Structure):
    _fields_ = [("attr", _Attribute), ("mask", ctypes.c_uint64)]


class _LineConfig(ctypes.Structure):
    _fields_ = [
        ("flags", ctypes.c_uint64),
        ("num_attrs", ctypes.c_uint32),
        ("padding", ctypes.c_uint32 * 5),
        ("attrs", _ConfigAttribute * 10),
    ]


class _LineRequest(ctypes.Structure):
    _fields_ = [
        ("offsets", ctypes.c_uint32 * MAX_LINES),
        ("consumer", ctypes.c_char * 32),
        ("config", _LineConfig),
        ("num_lines", ctypes.c_uint32),
        ("event_buffer_size", ctypes.c_uint32),
        ("padding", ctypes.c_uint32 * 5),
        ("fd", ctypes.c_int32),
    ]


class _LineValues(ctypes.Structure):
    _fields_ = [("bits", ctypes.c_uint64), ("mask", ctypes.c_uint64)]


GET_CHIPINFO = _iowr(0x01, ctypes.sizeof(_ChipInfo), read_only=True)
GET_LINE = _iowr(0x07, ctypes.sizeof(_LineRequest))
LINE_SET_VALUES = _iowr(0x0F, ctypes.sizeof(_LineValues))


class GpioError(OSError):
    pass


def chip_label(path: Path) -> str:
    info = _ChipInfo()
    fd = os.open(path, os.O_RDONLY)
    try:
        fcntl.ioctl(fd, GET_CHIPINFO, info)
    finally:
        os.close(fd)
    return info.label.decode(errors="replace")


def header_chip(dev: Path = Path("/dev")) -> Path:
    """The gpiochip with the 40-pin header."""
    found = []
    for path in sorted(dev.glob("gpiochip*")):
        try:
            label = chip_label(path)
        except OSError:
            continue
        found.append(label)
        if label in HEADER_CHIPS:
            return path
    raise GpioError(f"no GPIO chip of a Raspberry Pi (found: {', '.join(found) or 'none'})")


class Lines:
    """A set of lines of one chip, as asked: outputs or inputs, with edges if wanted."""

    def __init__(self, offsets: Iterable[int], flags: int, consumer: str = "piscu-lan",
                 values: Iterable[int] = (), chip: Path | None = None) -> None:
        self.offsets = list(offsets)
        req = _LineRequest()
        for i, off in enumerate(self.offsets):
            req.offsets[i] = off
        req.num_lines = len(self.offsets)
        req.consumer = consumer.encode()[:31]
        req.config.flags = flags
        values = list(values)
        if flags & FLAG_OUTPUT:
            bits = sum(1 << i for i, v in enumerate(values) if v)
            req.config.num_attrs = 1
            req.config.attrs[0].attr.id = ATTR_ID_OUTPUT_VALUES
            req.config.attrs[0].attr.value = bits
            req.config.attrs[0].mask = (1 << len(self.offsets)) - 1
        chip_path = chip or header_chip()
        fd = os.open(chip_path, os.O_RDONLY)
        try:
            fcntl.ioctl(fd, GET_LINE, req)
        except OSError as exc:
            raise GpioError(exc.errno, f"GPIO {', '.join(map(str, self.offsets))}: {exc.strerror}") from exc
        finally:
            os.close(fd)
        self.fd = req.fd
        if flags & (FLAG_EDGE_RISING | FLAG_EDGE_FALLING):
            os.set_blocking(self.fd, False)

    def set(self, values: dict[int, int]) -> None:
        """Sets output lines, by GPIO number."""
        v = _LineValues()
        for gpio, value in values.items():
            bit = 1 << self.offsets.index(gpio)
            v.mask |= bit
            if value:
                v.bits |= bit
        fcntl.ioctl(self.fd, LINE_SET_VALUES, v)

    def read_events(self) -> int:
        """Edge events waiting (non-blocking); returns how many."""
        n = 0
        while True:
            try:
                data = os.read(self.fd, EVENT_SIZE * 16)
            except BlockingIOError:
                return n
            if not data:
                return n
            n += len(data) // EVENT_SIZE
            if len(data) < EVENT_SIZE * 16:
                return n

    def close(self) -> None:
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

