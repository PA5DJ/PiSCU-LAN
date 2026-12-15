"""PTT safety: makes sure a remote client cannot leave the radio transmitting.

Pure logic, like the session manager: it sees the CAT text going both ways
and the time, and returns CAT text to send. The rules:

* A transmission ends after ``max_tx`` seconds.
* A transmission ends when the client is silent for ``link_timeout`` seconds,
  which is shorter than the normal session timeout.
* After such a forced stop the client must first unkey before it can key
  again, so a client that keeps repeating ``TX1;`` stays off the air.
* Every stop is repeated until the radio answers a ``TX;`` query with "not
  keyed by CAT". A ``TX0;`` written while the USB cable is out is lost; this
  catches it when the port comes back.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)

#: CAT commands that key the radio with argument 1: TX set and MOX.
KEYING_COMMANDS = ("TX", "MX")
#: Answers to ``TX;`` that mean CAT is not keying: receiving, or keyed at the radio itself.
NOT_KEYED_ANSWERS = ("TX0;", "TX2;")
MAX_PARTIAL_LEN = 1024


@dataclass(frozen=True, slots=True)
class PttConfig:
    #: Longest transmission in seconds; 0 = no limit.
    max_tx: float = 180.0
    #: Stop transmitting after this many seconds without packets from the
    #: client (which sends keepalives every second); 0 = only the session timeout.
    link_timeout: float = 2.5
    #: Seconds between repeats of the stop command until the radio confirms.
    confirm_interval: float = 1.0


class PttGuard:
    def __init__(self, config: PttConfig) -> None:
        self.config = config
        self._keyed_by: set[str] = set()
        self._keyed_since = 0.0
        self._blocked = False
        self._partial = ""
        self._confirm_at: float | None = None  # next repeat; None = confirmed
        self._asked = False
        self._answer_due = False  # the radio still has to answer our own "TX;"
        self._stop_text = ""

    @property
    def keyed(self) -> bool:
        """True while the client has the radio keyed."""
        return bool(self._keyed_by)

    def new_session(self) -> None:
        self._blocked = False
        self._partial = ""

    def arm_confirm(self, now: float, stop_text: str = "TX0;MX0;") -> None:
        """From ``now`` on, repeat ``stop_text`` until the radio confirms."""
        self._stop_text = stop_text
        self._confirm_at = now
        self._asked = False

    def from_client(self, text: str, now: float) -> str:
        """Filter CAT text from the client. Returns what may go to the radio.

        Only whole commands pass. An unfinished one is held until its ``;``
        arrives: it could hide a ``TX1;``, or corrupt a safety ``TX0;``.
        """
        *commands, self._partial = (self._partial + text).split(";")
        if len(self._partial) > MAX_PARTIAL_LEN:
            log.warning("discarding unterminated CAT text from the client")
            self._partial = ""
        return "".join(c + ";" for c in commands if self._allow(c, now))

    def _allow(self, command: str, now: float) -> bool:
        command = command.strip("\r\n\x00 ").upper()
        name, arg = command[:2], command[2:]
        if name not in KEYING_COMMANDS or arg == "":
            return True
        if arg.strip("0") == "":  # unkey
            self._blocked = False
            if name in self._keyed_by:
                self._keyed_by.discard(name)
                if not self._keyed_by:
                    self.arm_confirm(now + self.config.confirm_interval, f"{name}0;")
            return True
        if self._blocked:
            log.debug("%s; refused: transmission was stopped, client has not unkeyed yet", command)
            return False
        if not self._keyed_by:
            self._keyed_since = now
        self._keyed_by.add(name)
        self._confirm_at = None
        self._answer_due = False
        return True

    def from_radio(self, frame: str) -> bool:
        """Returns True if this answers the guard's own question, not one of the client."""
        if self._asked and frame.upper() in NOT_KEYED_ANSWERS:
            self._confirm_at = None
            self._asked = False
        if self._answer_due and frame[:2].upper() == "TX":
            self._answer_due = False
            return True
        return False

    def release(self, reason: str, now: float) -> str:
        """Stop a transmission. Returns the CAT text, empty if not keyed."""
        if not self._keyed_by:
            return ""
        log.warning("transmission stopped: %s", reason)
        text = "TX0;MX0;" if "MX" in self._keyed_by else "TX0;"
        self._keyed_by.clear()
        self._blocked = True
        self.arm_confirm(now + self.config.confirm_interval, text)
        return text

    def tick(self, now: float, last_seen: float | None) -> str:
        """Call regularly. ``last_seen``: time of the client's last packet."""
        cfg = self.config
        if self._keyed_by:
            if cfg.max_tx and now - self._keyed_since >= cfg.max_tx:
                return self.release(f"longer than {cfg.max_tx:g} s", now)
            if cfg.link_timeout and last_seen is not None and now - last_seen > cfg.link_timeout:
                return self.release(f"nothing from the client for {cfg.link_timeout:g} s", now)
            return ""
        if self._confirm_at is not None and now >= self._confirm_at:
            self._confirm_at = now + cfg.confirm_interval
            self._asked = self._answer_due = True
            return self._stop_text + "TX;"
        return ""
