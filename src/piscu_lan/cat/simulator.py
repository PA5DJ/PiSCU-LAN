"""A small simulated Yaesu radio, for testing without hardware.

Answers the common CAT commands (FA, FB, MD0, ID, PS, TX, MX, SM0, RM, AI, IF)
in the Yaesu format. It is not a full radio model: unknown commands get
``?;`` like a real radio.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re

from .transport import DataCallback

log = logging.getLogger(__name__)

RADIO_IDS = {"FTDX10": "0761", "FTDX101D": "0681", "FTDX101MP": "0682", "FT-710": "0800"}


class SimulatedRadio:
    """Implements :class:`~piscu_lan.cat.transport.CatTransport`."""

    def __init__(self, model: str = "FTDX10", latency: float = 0.005, seed: int | None = None) -> None:
        self.radio_id = RADIO_IDS.get(model.upper(), "0761")
        self.latency = latency
        self.freq_a = 14_074_000
        self.freq_b = 7_074_000
        self.mode = "2"  # USB
        self.power = True
        self.tx = False
        self.mox = False
        self.auto_info = False
        self.received: list[str] = []
        self._rng = random.Random(seed)
        self._on_data: DataCallback | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    async def open(self, on_data: DataCallback) -> None:
        self._on_data = on_data
        self._loop = asyncio.get_running_loop()

    async def close(self) -> None:
        self._on_data = None

    async def write(self, data: bytes) -> None:
        for cmd in re.findall(r"[^;]*;", data.decode("ascii", errors="replace")):
            cmd = cmd.strip()
            if not cmd or cmd == ";":
                continue
            self.received.append(cmd)
            reply = self.execute(cmd)
            if reply:
                self._emit(reply)

    def _emit(self, text: str) -> None:
        if self._on_data is None or self._loop is None:
            return
        payload = text.encode("ascii")
        if self.latency > 0:
            self._loop.call_later(self.latency, self._on_data, payload)
        else:
            self._loop.call_soon(self._on_data, payload)

    def _changed(self, text: str) -> None:
        if self.auto_info:
            self._emit(text)

    def execute(self, cmd: str) -> str | None:
        """Run one command (with ``;``). Returns the reply or None."""
        body = cmd[:-1]
        name, arg = body[:2].upper(), body[2:]
        if not self.power and name != "PS":
            return None  # a radio that is off does not answer

        if name in ("FA", "FB"):
            attr = "freq_a" if name == "FA" else "freq_b"
            if arg == "":
                return f"{name}{getattr(self, attr):09d};"
            if arg.isdigit() and len(arg) == 9:
                setattr(self, attr, int(arg))
                self._changed(f"{name}{arg};")
                return None
        elif name == "MD" and arg[:1] == "0":
            if len(arg) == 1:
                return f"MD0{self.mode};"
            if len(arg) == 2:
                self.mode = arg[1].upper()
                self._changed(f"MD0{self.mode};")
                return None
        elif name == "ID" and arg == "":
            return f"ID{self.radio_id};"
        elif name == "PS":
            if arg == "":
                return f"PS{int(self.power)};"
            if arg in ("0", "1"):
                self.power = arg == "1"
                return None
        elif name == "TX":
            if arg == "":
                return f"TX{int(self.tx)};"
            if arg in ("0", "1", "2"):
                self.tx = arg != "0"
                return None
        elif name == "MX":
            if arg == "":
                return f"MX{int(self.mox)};"
            if arg in ("0", "1"):
                self.mox = arg == "1"
                return None
        elif name == "AI":
            if arg == "":
                return f"AI{int(self.auto_info)};"
            if arg in ("0", "1"):
                self.auto_info = arg == "1"
                return None
        elif name == "SM" and arg == "0":
            return f"SM0{self._rng.randint(20, 120):03d};"
        elif name == "RM" and len(arg) == 1 and arg.isdigit():
            return f"RM{arg}{self._rng.randint(0, 255):03d}000;"
        elif name == "IF" and arg == "":
            # Approximate FTDX10 layout: memory ch, VFO-A, clarifier, mode, ...
            return f"IF001{self.freq_a:09d}+000000{self.mode}000000;"
        return "?;"
