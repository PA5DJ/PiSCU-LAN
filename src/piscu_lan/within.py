"""``asyncio.wait_for`` as Python 3.12 has it, also for the 3.11 of Raspberry Pi OS 12.

That of 3.11 forgets that its task was cancelled when the answer comes at the same moment: the task goes on, and who waits for its end
waits forever. So nothing here uses ``asyncio.wait_for``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import TypeVar

T = TypeVar("T")


async def within(what: Awaitable[T], seconds: float) -> T:
    """What ``what`` gives, or TimeoutError."""
    async with asyncio.timeout(seconds):
        return await what
