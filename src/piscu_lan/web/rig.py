"""The radio panel's link to the radio: its state, its polling, and its requests.

The state is fed by every CAT answer from the radio, also the answers to the Yaesu software's own
questions, so an open panel shows what another client does. It changes nothing until someone
chooses "Start control": that ends the network session (the Yaesu software) or Bluetooth link that
has the radio. It lasts until "Stop control", until the last panel closes, or until the panel accepts
another client that wants to connect: from then on PiSCU-LAN is only an SCU-LAN10. In control
the panel reads everything now and then and the meters several times a second.

In control it also guards the SWR (rig/swr.py): too high while transmitting gives a warning on the
panel, and a transmission the panel keyed is stopped after a countdown. A tune is left alone. What is
keyed at the radio itself (its microphone, VOX, a key) CAT cannot stop: that gets the warning only.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Callable

from ..rig import control
from ..rig.models import Model, model
from ..rig.state import RigState
from ..rig.swr import STOP_AFTER, SwrWatch
from ..server.session import ASK_TIME
from ..server.udp import ScuLanServer
from ..within import within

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
#: Switching on: PS1 wakes the radio's CAT, the second PS1 switches it on (CAT manuals: within 1-2 s).
WAKE_PAUSE = 1.0
#: Wait this long for the radio to say whether it transmits (s).
ON_AIR_WAIT = 1.0
#: The radio is asked no more often what it is tuned to, for the map of the propagation (s).
TUNED_EVERY = 2.0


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
        self.on_yield: Callable[[], None] = lambda: None  # another client was let in
        self.controller = ""  # the web user who started control; "" = the panel only shows
        self._swr = SwrWatch()
        self._swr_stop: asyncio.TimerHandle | None = None  # the countdown
        self._swr_stopped = False  # the last transmission was stopped for its SWR
        self._tuned: dict[str, None] = {}  # the VFOs tuned since they were last read back
        self._tuned_at = 0.0
        self._told = -TUNED_EVERY  # when tuned() last asked
        self.heard = float("-inf")  # when the radio last said a frequency
        self._tuned_read: asyncio.TimerHandle | None = None

    @property
    def model(self) -> Model:
        return model(self._model_name())

    @property
    def user(self) -> str:
        """Who else has the radio ("" = the web may use it), or "off" without a server."""
        server = self._server()
        return "off" if server is None else server.user

    def start(self, name: str) -> None:
        """Start control: take the radio, also from a client that has it now."""
        if self._server() is None:
            raise RuntimeError("PiSCU-LAN is not running: finish the settings first")
        self.controller = name or "web"
        self._take()

    def stop(self) -> None:
        """Stop control: the radio is free for other clients again."""
        self._swr_clear()
        self._swr_stopped = False
        self.controller = ""
        if self._claimed is not None:
            self._claimed.web_release()
            self._claimed = None

    def claim(self) -> None:
        """In control: have the radio of the server running now (a new one after a settings change).
        Control ends once another client was let in, by the panel or because nobody answered."""
        server = self._server()
        if not self.controller or server is None:
            return
        if server.user or (server is self._claimed and not server.sessions.web):
            self._yield()
        elif server is not self._claimed:
            self._take()

    def _yield(self) -> None:
        self.stop()
        self.on_yield()

    @property
    def asking(self) -> dict | None:
        """Who wants to connect, for the panel to accept or decline, and the seconds left for that."""
        server = self._server()
        request = server.sessions.request if server is not None else None
        if request is None or not self.in_control:
            return None
        return {"who": request.who, "left": max(0, math.ceil(ASK_TIME - (server.clock() - request.since)))}

    def _take(self) -> None:
        server = self._server()
        server.web_take(self.controller)
        self._claimed = server

    @property
    def in_control(self) -> bool:
        server = self._server()
        return bool(self.controller) and server is not None and server is self._claimed and bool(server.sessions.web)

    # ------------------------------------------------------------------- SWR

    @property
    def swr(self) -> dict | None:
        """The SWR warning for the page, None without one. ``left``: seconds until the Pi stops the
        transmission, None when it cannot; ``stopped``: it did, and nothing was transmitted since."""
        if not self._swr.high and not self._swr_stopped:
            return None
        timer, left = self._swr_stop, None
        if timer is not None:
            left = max(0, math.ceil(timer.when() - asyncio.get_running_loop().time()))
        return {"value": self._swr.worst, "left": left, "of": STOP_AFTER, "stopped": not self._swr.high}

    def _swr_feed(self, frame: str) -> None:
        """Judge each SWR reading, after ``state`` took it in."""
        if frame[:3] != "RM6":
            return
        v, server = self.state.values, self._server()
        keyed = server is not None and server.sessions.ptt.keyed
        # TX1 without our PTT is one that was just stopped; TX2 is keyed at the radio itself.
        on_air = self.in_control and (v.get("tx") == 2 or v.get("tx") == 1 and keyed)
        if not on_air or v.get("tuner") == 2:
            self._swr_clear()
            return
        self._swr_stopped = False
        if not self._swr.reading(v.get("swr", 0), v.get("po", 0)) or not keyed:
            self._swr_halt()
        elif self._swr_stop is None:
            log.warning("high SWR: the transmission stops in %d s", STOP_AFTER)
            self._swr_stop = asyncio.get_running_loop().call_later(STOP_AFTER, self._swr_trip)

    def _swr_halt(self) -> None:
        if self._swr_stop is not None:
            self._swr_stop.cancel()
            self._swr_stop = None

    def _swr_clear(self) -> None:
        self._swr_halt()
        self._swr.reset()

    def _swr_trip(self) -> None:
        self._swr_clear()
        server = self._server()
        if self.in_control and server is not None and server.sessions.ptt.keyed:
            self._swr_stopped = True
            server.web_stop(f"high SWR for {STOP_AFTER} s")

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
            self._attached.cat_listeners.remove(self._swr_feed)
            self._attached.cat_listeners.remove(self._hear)
        self._swr_clear()
        self._attached, self.heard = server, float("-inf")
        if server is not None:
            server.cat_listeners += [self.state.feed, self._swr_feed, self._hear]  # in this order

    def _hear(self, frame: str) -> None:
        if frame[:2] in ("FA", "FB", "IF"):
            self.heard = time.monotonic()

    @property
    def silent(self) -> float:
        """How long ago the radio said what it is tuned to (s)."""
        return time.monotonic() - self.heard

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

    def frequency(self) -> int | None:
        """What the radio transmits on (Hz), None when it did not say yet, and asks it again for the next time.
        While another client has the radio this hears the answers to its questions. Needs no open panel."""
        self.attach()
        if self._attached is None:
            return None
        self._send(["FA;", "FB;", "VS;", "ST;"])
        v = self.state.values
        if "vfo" not in v:
            return None
        return v.get("freq_b" if (v["vfo"] == 1) != bool(v.get("split")) else "freq_a")

    def tuned(self) -> dict | None:
        """The same with the mode (its MD code), for the map of the propagation."""
        now = time.monotonic()
        if now - self._told >= TUNED_EVERY:
            self._told = now
            self.frequency()
            self._send(["MD0;"])
        v = self.state.values
        if "vfo" not in v or self._attached is None:
            return None
        other = (v["vfo"] == 1) != bool(v.get("split"))
        hz = v.get("freq_b" if other else "freq_a")
        return None if hz is None else {"hz": hz, "mode": str(v.get("mode0", ""))}

    async def on_air(self) -> str:
        """"" when the radio says now that it does not transmit, also not keyed at the radio itself; else why an
        antenna cannot be switched. While another client has the radio this can only listen to the answers to its
        questions; without one it is not known, and that is not good enough."""
        server = self._server()
        if server is None:
            return "PiSCU-LAN is not running: finish the settings first"
        if server.sessions.ptt.keyed:
            return "the radio is transmitting"
        heard, known = RigState(), asyncio.Event()

        def listen(frame: str) -> None:
            heard.feed(frame)
            if "tx" in heard.values and (not asked or "tuner" in heard.values):
                known.set()

        asked = server.cat_from_web("AC;TX;")
        server.cat_listeners.append(listen)
        try:
            await within(known.wait(), ON_AIR_WAIT)
        except TimeoutError:
            return "the radio does not say whether it transmits, so the antenna stays as it is"
        finally:
            server.cat_listeners.remove(listen)
        if heard.values["tx"] or server.sessions.ptt.keyed:
            return "the radio is transmitting"
        return "the radio is tuning" if heard.values.get("tuner") == 2 else ""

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

    def _read_tuned(self) -> None:
        """Read the tuned VFOs back: every READ_BACK during the tuning, and READ_BACK after the last time."""
        self._tuned_read = None
        if not self.user and self.in_control:
            self._send(list(self._tuned))
            loop = asyncio.get_running_loop()
            if loop.time() < self._tuned_at + READ_BACK - 0.01:
                self._tuned_read = loop.call_at(self._tuned_at + READ_BACK, self._read_tuned)
                return
        self._tuned.clear()

    async def apply(self, request: dict, name: str = "") -> None:
        """One request from the panel. Raises control.Refused, or RuntimeError when it cannot be done now."""
        if request.get("set") == "control":
            self.start(name) if request.get("value") else self.stop()
            return
        if request.get("set") == "connection":  # who wants to connect: accept or decline
            if self.asking and request.get("who") == self.asking["who"]:
                self._server().web_answer(request.get("value") == 1)
                if request.get("value") == 1:
                    self._yield()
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
        if again and request.get("set") == "freq":  # comes many times a second while tuning: the next must not wait
            loop = asyncio.get_running_loop()
            self._tuned |= dict.fromkeys(again)
            self._tuned_at = loop.time()
            if self._tuned_read is None:
                self._tuned_read = loop.call_later(READ_BACK, self._read_tuned)
        elif again:
            await asyncio.sleep(READ_BACK)
            if not self.user:
                self._send(again)
