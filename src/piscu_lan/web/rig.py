"""The radio panel's link to the radio: its state, its polling, and its requests.

The state is fed by every CAT answer from the radio, also the answers to the Yaesu software's own
questions, so an open panel shows what another client does. It changes nothing until someone
chooses "Start control": that ends the network session (the Yaesu software) or Bluetooth link that
has the radio, and refuses new ones until "Stop control" or until the last panel closes. In control
the panel reads everything now and then and the meters several times a second.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from ..rig import control
from ..rig.models import Model, model
from ..rig.state import RigState
from ..server.udp import ScuLanServer

log = logging.getLogger(__name__)

#: Meters this often (s); COMP, current, voltage and the VFOs every SLOW_EVERY rounds.
METER_INTERVAL = 0.25
SLOW_EVERY = 4
#: Everything again this often (s), in groups with a pause, so the radio's buffer is not flooded.
READ_ALL_INTERVAL = 10.0
GROUP = 12
GROUP_PAUSE = 0.15
#: A set is answered with nothing: read what the radio took this much later (s).
READ_BACK = 0.25
#: A client turned away is shown on the panel this long (s).
REFUSED_SHOWN = 300.0
#: Switching on: PS1 wakes the radio's CAT, the second PS1 switches it on (CAT manuals: within 1-2 s).
WAKE_PAUSE = 1.0


class RigLink:
    def __init__(self, server: Callable[[], ScuLanServer | None], model_name: Callable[[], str]) -> None:
        self._server = server
        self._model_name = model_name
        self.state = RigState()
        self._shown = ""  # the model the state is of
        self.panels = 0  # open panels
        self._names: list[str] = []  # the web users of the open panels
        self._polling: asyncio.Task | None = None
        self._attached: ScuLanServer | None = None
        self._claimed: ScuLanServer | None = None  # the server whose radio the panel has
        self.controller = ""  # the web user who started control; "" = the panel only shows

    @property
    def model(self) -> Model:
        return model(self._model_name())

    @property
    def user(self) -> str:
        """Who else has the radio ("" = the web may use it), or "off" without a server."""
        server = self._server()
        return "off" if server is None else server.user

    @property
    def refused(self) -> str:
        """The client last turned away because the panel had the radio, for a few minutes."""
        server = self._server()
        got = server.sessions.refused if server is not None else None
        if got is None or server.clock() - got[1] > REFUSED_SHOWN:
            return ""
        return got[0]

    def start(self, name: str) -> None:
        """Start control: take the radio, also from a client that has it now."""
        if self._server() is None:
            raise RuntimeError("PiSCU-LAN is not running: finish the settings first")
        self.controller = name or "web"
        self._claimed = None
        self.claim()

    def stop(self) -> None:
        """Stop control: the radio is free for other clients again."""
        self.controller = ""
        if self._claimed is not None:
            self._claimed.web_release()
            self._claimed = None

    def claim(self) -> None:
        """In control: have the radio of the server running now (a new one after a settings change)."""
        server = self._server()
        if self.controller and server is not None and server is not self._claimed:
            server.web_take(self.controller)
            self._claimed = server

    @property
    def in_control(self) -> bool:
        server = self._server()
        return bool(self.controller) and server is not None and server is self._claimed

    def attach(self) -> None:
        """Listen to the radio of the server running now (a new one after each settings change)."""
        if self.model.name != self._shown:  # chosen in the settings
            self._shown = self.model.name
            self.state.clear()
            self.state.use(self.model.tx_menus)
        server = self._server()
        if server is self._attached:
            return
        if self._attached is not None and self.state.feed in self._attached.cat_listeners:
            self._attached.cat_listeners.remove(self.state.feed)
        self._attached = server
        if server is not None:
            server.cat_listeners.append(self.state.feed)

    def open(self, name: str = "") -> None:
        self.panels += 1
        self._names.append(name)
        self.attach()
        if self._polling is None or self._polling.done():
            self._polling = asyncio.create_task(self._poll(), name="rig-poll")

    async def close(self, name: str = "") -> None:
        self.panels -= 1
        if name in self._names:
            self._names.remove(name)
        if self.panels > 0:
            return
        self.stop()
        if self._polling is not None:
            self._polling.cancel()
            await asyncio.gather(self._polling, return_exceptions=True)
            self._polling = None

    def _send(self, commands: list[str]) -> bool:
        server = self._server()
        return bool(commands) and server is not None and server.cat_from_web("".join(commands))

    async def _poll(self) -> None:
        loop = asyncio.get_running_loop()
        next_all, rounds, was_free = 0.0, 0, False
        while True:
            self.attach()
            self.claim()
            free = self.in_control and self.user == ""
            if free and (not was_free or loop.time() >= next_all):
                next_all = loop.time() + READ_ALL_INTERVAL
                questions = control.reads(self.model)
                for i in range(0, len(questions), GROUP):
                    if not self.in_control:
                        break
                    self._send(questions[i : i + GROUP])
                    await asyncio.sleep(GROUP_PAUSE)
            elif free:
                rounds += 1
                self._send(control.meters(self.model, rounds % SLOW_EVERY == 0))
            was_free = free
            await asyncio.sleep(METER_INTERVAL)

    async def apply(self, request: dict, name: str = "") -> None:
        """One request from the panel. Raises control.Refused, or RuntimeError when it cannot be done now."""
        if request.get("set") == "control":
            self.start(name) if request.get("value") else self.stop()
            return
        if self.user == "off":
            raise RuntimeError("PiSCU-LAN is not running: finish the settings first")
        if not self.in_control:
            raise RuntimeError("press Start control first")
        commands, again = control.command(self.model, self.state.values, request)
        if request.get("set") == "radio_power" and commands == ["PS1;"]:
            self._send(commands)  # wakes the radio's CAT; the next one switches it on
            await asyncio.sleep(WAKE_PAUSE)
        if not self._send(commands):
            raise RuntimeError("the radio was taken just now")
        log.log(logging.INFO if request.get("set") == "radio_power" else logging.DEBUG, "panel: %s", "".join(commands))
        if again:
            await asyncio.sleep(READ_BACK)
            if not self.user:
                self._send(again)
