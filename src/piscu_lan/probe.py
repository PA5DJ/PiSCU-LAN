"""Asks the radio on the CAT port which model it is, trying each baud rate."""

from __future__ import annotations

import re
import time

from .detect import AUTO, DetectError, find_cat_port
from .settings import BAUDRATES

MODELS_BY_ID = {"0761": "FTDX10", "0681": "FTDX101D", "0682": "FTDX101MP", "0800": "FT-710"}


def probe_radio(
    port: str = AUTO, opener=None, wait: float = 1.0, first_wait: float = 3.0, ask_every: float = 0.5, settle: float = 0.15
) -> dict:
    """``{"port", "baudrate", "model"}``; model is None for an unknown radio.

    Patient, because on a Raspberry Pi 3 the radio did not answer the wizard,
    though CAT worked on the same port once PiSCU-LAN kept it open: it asked
    ";ID;", and the radio answered the lone ";" with "?;". So it asks "ID;"
    only. The port is opened as the CAT transport does, it waits ``settle``, drops what
    came in meanwhile, and asks every ``ask_every`` seconds: ``first_wait``
    long at 38400, the radios' default, ``wait`` at the other rates. If no
    answer comes, the error says what did come, to find out why.
    """
    if opener is None:
        import serial

        opener = serial.serial_for_url
    url = find_cat_port() if port == AUTO else port
    heard = []
    for baudrate in sorted(BAUDRATES, key=lambda b: b != 38400):  # the radios' default first
        with opener(url, baudrate=baudrate, timeout=0.05, write_timeout=1.0) as ser:
            ser.rts = True  # as the CAT transport, with which the radio answers
            time.sleep(settle)
            ser.reset_input_buffer()
            answer, start, first = b"", time.monotonic(), None
            asked = start - ask_every
            while (now := time.monotonic()) < start + (first_wait if baudrate == 38400 else wait):
                if now - asked >= ask_every:
                    # Only "ID;": an FTDX10 answers a lone ";" with "?;" and drops the rest of
                    # what came with it, so ";ID;" was never answered (seen on a Pi 3).
                    ser.write(b"ID;")
                    asked = now
                got = ser.read(64)
                if got and first is None:
                    first = now - start
                answer += got
                if found := re.search(rb"ID(\d{4});", answer):
                    radio_id = found[1].decode()
                    return {"port": url, "baudrate": baudrate, "id": radio_id, "model": MODELS_BY_ID.get(radio_id)}
        heard.append(f"{baudrate}: " + (f"{answer[:24]!r} after {first:.1f} s" if answer else "nothing"))
    raise DetectError(
        f"the radio does not answer on {url}: is it switched on, and is its CAT RATE 4800 to 38400? "
        f"Received at {'; '.join(heard)}"
    )
