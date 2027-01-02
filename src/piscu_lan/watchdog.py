"""Tells systemd that the program started and that it still runs.

When the signs of life stop, systemd kills and restarts the program, and at
startup it unkeys the radio. Without systemd this does nothing.
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket

from .within import within

log = logging.getLogger(__name__)


def notify(message: str) -> None:
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return
    if address[0] == "@":  # abstract socket
        address = "\0" + address[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(address)
            s.send(message.encode())
    except OSError as exc:
        log.warning("cannot reach systemd: %s", exc)


async def run_until(stop: asyncio.Event) -> None:
    """Reports the start, then a sign of life from the event loop until ``stop`` is set."""
    notify("READY=1")
    microseconds = int(os.environ.get("WATCHDOG_USEC", "0"))
    interval = microseconds / 1e6 / 4 if microseconds else None
    while True:
        try:
            await within(stop.wait(), interval)
            break
        except TimeoutError:
            notify("WATCHDOG=1")
    notify("STOPPING=1")
