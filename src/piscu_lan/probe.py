"""Asks the radio on the CAT port which model it is, trying each baud rate."""

from __future__ import annotations

import re
import time

from .detect import AUTO, DetectError, find_cat_port
from .settings import BAUDRATES

MODELS_BY_ID = {"0761": "FTDX10", "0681": "FTDX101D", "0682": "FTDX101MP", "0800": "FT-710"}


def probe_radio(port: str = AUTO, opener=None, wait: float = 1.0, settle: float = 0.15) -> dict:
    """``{"port", "baudrate", "model"}``; model is None for an unknown radio.

    Patient, because a freshly opened port may lose the first bytes: on a
    Raspberry Pi 3 the radio did not answer within 0.4 s, though CAT worked
    once the port stayed open. So: wait ``settle`` after opening, drop what
    came in meanwhile, ask, and ask again halfway through ``wait``.
    """
    if opener is None:
        import serial

        opener = serial.serial_for_url
    url = find_cat_port() if port == AUTO else port
    for baudrate in sorted(BAUDRATES, key=lambda b: b != 38400):  # the radios' default first
        with opener(url, baudrate=baudrate, timeout=0.05, write_timeout=1.0) as ser:
            time.sleep(settle)
            ser.reset_input_buffer()
            ser.write(b";ID;")  # the first ; ends whatever was half sent
            answer, start = b"", time.monotonic()
            again = True
            while (now := time.monotonic()) < start + wait:
                answer += ser.read(64)
                if found := re.search(rb"ID(\d{4});", answer):
                    radio_id = found[1].decode()
                    return {"port": url, "baudrate": baudrate, "id": radio_id, "model": MODELS_BY_ID.get(radio_id)}
                if again and now >= start + wait / 2:
                    ser.write(b";ID;")
                    again = False
    raise DetectError(f"the radio does not answer on {url}: is it switched on, and is its CAT RATE 4800 to 38400?")
