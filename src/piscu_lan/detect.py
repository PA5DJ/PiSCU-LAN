"""Finds the radio's devices on the USB cable: the CAT port and the audio interface.

The radio's CP2105 gives two serial ports. "Enhanced" (USB interface 0) is
CAT. "Standard" (interface 1) is for PTT and keying with RTS/DTR: merely
opening it raises those lines and can put the radio on the air, so it is
never chosen, and never used as a fallback.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

AUTO = "auto"
CP2105_USB_ID = (0x10C4, 0xEA70)
ASOUND_CARDS = Path("/proc/asound/cards")
PIO_DEVICE = Path("/dev/pio0")


class DetectError(OSError):
    """No device found, or no way to choose between several."""


def is_cat_port(port) -> bool:
    """True if a pyserial ``ListPortInfo`` is a CP2105's Enhanced port."""
    if (port.vid, port.pid) != CP2105_USB_ID:
        return False
    # The name is in `interface` on Linux and in `description` on Windows.
    names = f"{port.interface or ''} {port.description or ''}".lower()
    if "enhanced" in names or "standard" in names:
        return "enhanced" in names
    return (port.location or "").endswith(":1.0")


def find_cat_port(ports: Iterable | None = None) -> str:
    if ports is None:
        from serial.tools import list_ports

        ports = list_ports.comports()
    found = sorted(p.device for p in ports if is_cat_port(p))
    if not found:
        raise DetectError("no radio found on USB (CP2105 Enhanced COM Port)")
    if len(found) > 1:
        raise DetectError(f"several radios found ({', '.join(found)}): set radio.port")
    return found[0]


def parse_usb_cards(text: str) -> list[str]:
    """Ids of the USB sound cards in the text of ``/proc/asound/cards``."""
    return re.findall(r"^\s*\d+\s+\[(\S+)\s*\]:\s*USB-Audio\b", text, re.MULTILINE)


def find_audio_device(cards_file: Path = ASOUND_CARDS) -> str:
    """ALSA name of the only USB sound card. ``plughw`` converts the rate."""
    try:
        cards = parse_usb_cards(cards_file.read_text(errors="replace"))
    except OSError:
        cards = []
    if not cards:
        raise DetectError("no USB audio interface found")
    if len(cards) > 1:
        raise DetectError(f"several USB audio interfaces found ({', '.join(cards)}): set audio.device and audio.tx_device")
    return f"plughw:CARD={cards[0]},DEV=0"


def report() -> str:
    """What ``auto`` would choose, for ``piscu-lan --detect``."""
    lines = []
    for name, find in (("CAT port", find_cat_port), ("audio", find_audio_device)):
        try:
            lines.append(f"{name + ':':<12}{find()}")
        except DetectError as exc:
            lines.append(f"{name + ':':<12}{exc}")
    pio = "ready" if PIO_DEVICE.exists() else f"no {PIO_DEVICE}: needs a Raspberry Pi 5 with current firmware"
    lines.append(f"{'scope PIO:':<12}{pio}")
    return "\n".join(lines)
