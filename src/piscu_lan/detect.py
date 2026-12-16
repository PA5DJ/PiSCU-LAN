"""Finds the radio's devices on the USB cable: the CAT port and the audio interface.
Also which Raspberry Pi this is, which decides how the scope is read.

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
BLUETOOTH = Path("/sys/class/bluetooth")
MODEL_FILE = Path("/proc/device-tree/model")
#: The sound card that deploy/piscu-scope-overlay.dts makes of the audio port.
PCM_CARD = "piscuscope"

# How each Raspberry Pi reads the scope from the ACC socket (first match of the model's start).
PIO, PCM = "pio", "pcm"
SCOPE_METHODS = (
    ("Raspberry Pi 5", PIO),  # also the Pi 500
    ("Raspberry Pi Compute Module 5", PIO),
    ("Raspberry Pi 4", PCM),  # also the Pi 400
    ("Raspberry Pi 3", PCM),
    ("Raspberry Pi Compute Module 4", PCM),
    ("Raspberry Pi Compute Module 3", PCM),
    ("Raspberry Pi Zero 2", PCM),
)
# GPIO number to pin on the 40-pin header, the same on every model.
HEADER = {2: 3, 3: 5, 4: 7, 14: 8, 15: 10, 17: 11, 18: 12, 27: 13, 22: 15, 23: 16, 24: 18, 10: 19, 9: 21, 25: 22,
          11: 23, 8: 24, 7: 26, 5: 29, 6: 31, 12: 32, 13: 33, 19: 35, 16: 36, 26: 37, 20: 38, 21: 40}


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


def pi_model(model_file: Path = MODEL_FILE) -> str:
    """As ``Raspberry Pi 4 Model B Rev 1.1``; "" if this is no Raspberry Pi."""
    try:
        return model_file.read_text(errors="replace").rstrip("\0\n")
    except OSError:
        return ""


def scope_method(model: str) -> str:
    """``pio`` (Pi 5), ``pcm`` (Pi 3, 4, Zero 2 W), or "" if this Pi cannot read the ACC scope."""
    return next((method for start, method in SCOPE_METHODS if model.startswith(start)), "")


def acc_method(setting: str = AUTO, model: str | None = None) -> str:
    """The ``scope.method`` to use: PIO on a Pi 5, PCM on a Pi 3, 4 or Zero 2 W.
    Elsewhere PIO, which then says what is missing."""
    if setting != AUTO:
        return setting
    return scope_method(pi_model() if model is None else model) or PIO


def scope_wiring(method: str, gpio: int = 23, pins: str = "pi5") -> list[list[str]]:
    """Rows of signal, radio's ACC pin and Pi pin, for the wiring table.
    ``pins = "pi3"``: a Pi 5 wired as a Pi 3 or 4, which its PIO can read too."""
    def pin(n: int) -> str:
        return f"pin {HEADER[n]} (GPIO {n})" if n in HEADER else f"GPIO {n}"

    if method == PCM or pins == "pi3":
        # The audio port's own pins: on a Pi 3 or 4 they cannot be chosen.
        return [["Clock", "pin 5", pin(18)], ["Data (DATA2)", "pin 4", pin(20)],
                ["CS", "pin 6", "not connected"], ["Ground, no resistor", "pin 2", "pin 14 (GND)"]]
    return [["Data (DATA2)", "pin 4", pin(gpio)], ["CS", "pin 6", pin(gpio + 1)],
            ["Clock", "pin 5", pin(gpio + 2)], ["Ground, no resistor", "pin 2", "pin 20 (GND)"]]


def scope_ready(method: str, cards_file: Path = ASOUND_CARDS) -> tuple[bool, str]:
    """Whether this Pi can read the scope now, and what to tell the user."""
    if method == PCM:
        try:
            ready = re.search(rf"^\s*\d+\s+\[{PCM_CARD}\s*\]", cards_file.read_text(errors="replace"), re.MULTILINE)
        except OSError:
            ready = None
        if ready:
            return True, "This Pi reads the scope through its audio port."
        return False, ("The audio port is not set up for the scope yet. Restart the Pi; if that does not help, "
                       "install PiSCU-LAN again and remove any audio HAT.")
    if method == PIO:
        if PIO_DEVICE.exists():
            return True, "This Pi can read the scope."
        return False, ("This Pi cannot read the scope yet: its software is too old. "
                       "On the Pi: sudo apt full-upgrade, then restart it.")
    return False, "This Pi cannot read the scope from the ACC socket: that needs a Raspberry Pi 3, 4, 5 or Zero 2 W."


def has_bluetooth(folder: Path = BLUETOOTH) -> bool:
    """Whether Linux sees a Bluetooth adapter. The Pi 3, 4, 5 and Zero 2 W have one on the board,
    unless it is switched off (dtoverlay=disable-bt) or it is a Compute Module without wireless."""
    try:
        return any(entry.name.startswith("hci") for entry in folder.iterdir())
    except OSError:
        return False


def report() -> str:
    """What ``auto`` would choose, for ``piscu-lan --detect``."""
    lines = []
    for name, find in (("CAT port", find_cat_port), ("audio", find_audio_device)):
        try:
            lines.append(f"{name + ':':<12}{find()}")
        except DetectError as exc:
            lines.append(f"{name + ':':<12}{exc}")
    lines.append(f"{'Bluetooth:':<12}{'yes' if has_bluetooth() else 'none found'}")
    model = pi_model()
    method = scope_method(model)
    lines.append(f"{'Pi:':<12}{model or 'not a Raspberry Pi'}")
    lines.append(f"{'scope:':<12}{(method or 'none').upper()}, {scope_ready(method)[1]}")
    if method:
        lines += [f"{'  wire:':<12}ACC {acc} {signal} -> Pi {pi}" for signal, acc, pi in scope_wiring(method)]
    return "\n".join(lines)
