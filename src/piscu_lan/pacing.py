"""Deadline-based pacing for sources without their own clock."""

from __future__ import annotations

import asyncio
from collections.abc import Callable


async def run_paced(interval: float, tick: Callable[[], None], max_catch_up: int = 10) -> None:
    """Call ``tick`` every ``interval`` seconds, on average.

    Uses absolute deadlines, so the rate stays right even when the event
    loop's timer is coarse (about 15 ms on Windows). If the loop falls far
    behind, at most ``max_catch_up`` ticks are replayed and the rest skipped.
    """
    loop = asyncio.get_running_loop()
    next_t = loop.time()
    while True:
        now = loop.time()
        due = 0
        while next_t <= now and due < max_catch_up:
            tick()
            next_t += interval
            due += 1
        if next_t <= now:  # too far behind: resynchronise
            next_t = now + interval
        await asyncio.sleep(max(0.0, next_t - loop.time()))
