"""Shutting the Pi down or restarting it from the web interface.

A Pi whose power goes while it writes to the SD card can end up not starting any more. This needs root, so PiSCU-LAN
only writes a request; systemd (piscu-lan-power.path) does it.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

REQUEST = Path("/run/piscu-lan/power")
WAYS = ("off", "restart")


class PowerError(Exception):
    pass


def _updating() -> bool:
    try:
        answer = subprocess.run(["systemctl", "is-active", "piscu-lan-update.service"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return answer.stdout.strip() == "activating"  # a "oneshot" is that while it runs


def request(way: object, updating: Callable[[], bool] = _updating) -> None:
    if way not in WAYS:
        raise PowerError("say off or restart")
    if updating():
        raise PowerError("an update is running: wait until it is finished")
    try:
        REQUEST.write_text(f"{way}\n", "ascii")
    except OSError as exc:
        raise PowerError(f"cannot do that: {exc.strerror}") from None
