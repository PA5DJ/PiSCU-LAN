"""Keeps a radio that is switched off from filling the log."""

from __future__ import annotations

import logging


class NoRepeats(logging.Filter):
    """Passes a warning once per ``interval`` seconds as long as its text stays the same."""

    def __init__(self, interval: float = 600.0) -> None:
        super().__init__()
        self.interval = interval
        self._last: dict[object, tuple[str, float]] = {}

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno != logging.WARNING:
            return True
        text = record.getMessage()
        last_text, last_time = self._last.get(record.msg, ("", 0.0))
        if text == last_text and record.created - last_time < self.interval:
            return False
        self._last[record.msg] = (text, record.created)
        return True
