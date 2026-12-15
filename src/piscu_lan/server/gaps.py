"""Notices pauses in a stream, to tell where the sound stutters: at the radio or on the network."""

from __future__ import annotations


class GapMeter:
    def __init__(self, limit: float) -> None:
        self.limit = limit
        self.stop()

    def stop(self) -> None:
        """The stream ends: the next packet is the first one again."""
        self._last = self._last_streaming = float("-inf")
        self._count, self._longest = 0, 0.0

    def packet(self, now: float, streaming: bool = True) -> None:
        """``streaming``: part of the steady stream, not something that comes now and then."""
        gap = now - self._last
        if gap > self.limit and self._last - self._last_streaming <= self.limit:
            self._count += 1
            self._longest = max(self._longest, gap)
        self._last = now
        if streaming:
            self._last_streaming = now

    def report(self) -> str:
        """The pauses since the previous report; empty if there were none."""
        if not self._count:
            return ""
        text = f"{self._count} pause{'s' if self._count > 1 else ''}, the longest {self._longest * 1000:.0f} ms"
        self._count, self._longest = 0, 0.0
        return text
