"""Rig control, FT8 / FT4 and the logbook: parts of PiSCU-LAN that are switched on and off as the plugins are.

They are no ``Plugin``: each has pages of its own and is used by other parts. What they kept stays when they are off.
Without any of them PiSCU-LAN is only what an SCU-LAN10 is: the radio for the remote software.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..plugins import PluginError
from .qrz import write_private

RADIO, LOGBOOK, DIGI = "radio", "logbook", "digi"
KINDS = {
    RADIO: ("Rig control", "The radio in the browser, with scope and sound."),
    LOGBOOK: ("Logbook", "Your QSOs on the Pi or on a MySQL server, with ADIF and uploads."),
    DIGI: ("FT8 / FT4", "Decodes and makes QSOs in FT8 and FT4. It needs Rig control and the logbook, which are switched on with it."),
}
#: These go on with it, and cannot go off before it.
NEEDS = {DIGI: (RADIO, LOGBOOK)}


class Features:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._on = dict.fromkeys(KINDS, False)

    def load(self, usual: bool) -> None:
        """``usual``: for a Pi without the file. One that was in use before these could be switched has them all."""
        try:
            data = json.loads(self._path.read_text("utf-8"))
            self._on = self._whole({key: data.get(key, usual) is True for key in KINDS})
        except (AttributeError, OSError, ValueError):
            self._on = dict.fromkeys(KINDS, usual)
            self._write(self._on)

    @staticmethod
    def _whole(on: dict[str, bool]) -> dict[str, bool]:
        return on | {needed: True for key, needs in NEEDS.items() if on[key] for needed in needs}

    def _write(self, on: dict[str, bool]) -> None:
        write_private(self._path, on)

    def __getitem__(self, key: str) -> bool:
        return self._on[key]

    def change(self, key: str, on: object) -> None:
        if not isinstance(on, bool):
            raise PluginError("say on or off")
        if not on and (users := self._users(key)):
            raise PluginError(f"{users} needs it: switch {users} off first")
        new = self._whole(self._on | {key: on})
        self._write(new)
        self._on = new

    def _users(self, key: str) -> str:
        """What is on and needs this one."""
        return " and ".join(KINDS[user][0] for user, needs in NEEDS.items() if self._on[user] and key in needs)

    def forget(self) -> None:
        """All off, as in a new PiSCU-LAN."""
        self._on = dict.fromkeys(KINDS, False)
        self._write(self._on)

    def known(self, problems: dict[str, str]) -> list[dict]:
        """For the page Plugins. ``problems``: why one cannot work on this Pi."""
        return [{"key": key, "title": title, "about": about, "on": self._on[key], "builtin": True, "problem": problems.get(key, ""),
                 "status": {"ok": True, "text": f"On, also for {users}." if (users := self._users(key)) else "On."} if self._on[key] else None}
                for key, (title, about) in KINDS.items()]  # fmt: skip
