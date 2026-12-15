"""Asks the radio on the CAT port which model it is, trying each baud rate."""

from __future__ import annotations

import re
import time

from .detect import AUTO, DetectError, find_cat_port
from .settings import BAUDRATES

MODELS_BY_ID = {"0761": "FTDX10", "0681": "FTDX101D", "0682": "FTDX101MP", "0800": "FT-710"}


def probe_radio(port: str = AUTO, opener=None, wait: float = 0.4) -> dict:
    """``{"port", "baudrate", "model"}``; model is None for an unknown radio."""
    if opener is None:
        import serial

        opener = serial.serial_for_url
    url = find_cat_port() if port == AUTO else port
    for baudrate in sorted(BAUDRATES, key=lambda b: b != 38400):  # the radios' default first
        with opener(url, baudrate=baudrate, timeout=0.05, write_timeout=1.0) as ser:
            ser.write(b";ID;")  # the first ; ends whatever was half sent
            answer, end = b"", time.monotonic() + wait
            while time.monotonic() < end:
                answer += ser.read(64)
                if found := re.search(rb"ID(\d{4});", answer):
                    radio_id = found[1].decode()
                    return {"port": url, "baudrate": baudrate, "id": radio_id, "model": MODELS_BY_ID.get(radio_id)}
    raise DetectError(f"the radio does not answer on {url}: is it switched on?")
