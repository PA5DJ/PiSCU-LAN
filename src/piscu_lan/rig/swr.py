"""Watches the SWR while the radio transmits: when is it too high, and when is it good again?

Pure logic: it is told each new SWR reading and what the radio does. The panel's link (web/rig.py)
shows the warning, runs the countdown and stops the transmission.

In SSB the meters fall back between words, and an SWR read without power says nothing. So a low
reading counts only with power, and the warning stays through a pause while the key is held.
"""

from __future__ import annotations

from .models import SWR_LIMIT

#: Seconds of high SWR, with PTT held, before the transmission is stopped.
STOP_AFTER = 10
#: Readings in a row (four a second) that raise the warning, and that end it. One alone may be a
#: transient, or the start of a tune.
RAISE = 2
CLEAR = 4
#: The least power (RM5, 0-255) at which a low SWR counts.
MIN_POWER = 10


class SwrWatch:
    def __init__(self) -> None:
        self.high = False
        #: The last reading that was too high (RM6, 0-255).
        self.worst = 0
        self._bad = self._good = 0

    def reset(self) -> None:
        """Receiving, or tuning."""
        self.high = False
        self._bad = self._good = 0

    def reading(self, swr: int, power: int) -> bool:
        """One reading while transmitting. Returns whether the SWR is too high."""
        if swr >= SWR_LIMIT:
            self.worst = swr
            self._bad += 1
            self._good = 0
            if self._bad >= RAISE:
                self.high = True
        elif power >= MIN_POWER:
            self._good += 1
            self._bad = 0
            if self._good >= CLEAR:
                self.high = False
        return self.high
