"""Runs the plugins that are switched on, and is the only way to them.

Each has a task of its own. When that ends or fails it starts again after a while; the rest of the program
goes on. Before a switch gets a command, the radio is asked whether it transmits. Without an answer nothing is
switched.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import asdict, replace
from pathlib import Path

from ..web.qrz import write_private
from .base import PORTS, Plugin, PluginError, Settings

log = logging.getLogger(__name__)

#: Seconds before a plugin that stopped starts again: twice as long each time, up to the last one.
RETRY, RETRY_MAX = 2.0, 30.0
#: The longest a switch may take (s).
SELECT_TIMEOUT = 5.0
HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9._-]{0,252})")
#: The protocol of the switches has no way to send a space.
PASSWORD = re.compile(r"[!-~]{0,64}")


class Plugins:
    def __init__(self, path: Path, kinds: dict[str, type[Plugin]], on_air: Callable[[], Awaitable[str]]) -> None:
        """``on_air`` gives "" when the radio does not transmit, else why an antenna cannot be switched now."""
        self._path, self._kinds, self._on_air = path, kinds, on_air
        self._settings: dict[str, Settings] = self._load()
        self._tasks: dict[str, asyncio.Task] = {}
        self.running: dict[str, Plugin] = {}
        self._changing = asyncio.Lock()
        self._finding = asyncio.Lock()
        self._asked: set[str] = set()  # a choice is being handled
        #: These switch right now: the web does not key the radio meanwhile.
        self.switching: set[str] = set()

    def _load(self) -> dict[str, Settings]:
        try:
            data = json.loads(self._path.read_text("utf-8"))
            return {k: self._checked(k, v) for k, v in data.items() if k in self._kinds}
        except (AttributeError, OSError, PluginError, TypeError, ValueError):
            return {}  # none yet, or not readable: all off

    # ------------------------------------------------------------- lifecycle

    def start(self) -> None:
        for key in self._kinds:
            if self._of(key).on:
                self._start(key)

    def _start(self, key: str) -> None:
        plugin = self.running[key] = self._kinds[key](self._of(key))
        self._tasks[key] = asyncio.create_task(self._keep(plugin), name=f"plugin-{key}")
        log.info("plugin %s: on, port %s", plugin.title, PORTS[plugin.port])

    async def _stop(self, key: str) -> None:
        plugin, task = self.running.pop(key, None), self._tasks.pop(key, None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            log.info("plugin %s: off", plugin.title)

    async def stop(self) -> None:
        for key in list(self._tasks):
            await self._stop(key)

    async def _keep(self, plugin: Plugin) -> None:
        loop, wait = asyncio.get_running_loop(), RETRY
        while True:
            began = loop.time()
            try:
                await plugin.run()
                why = "the connection ended"
            except (OSError, PluginError) as exc:
                why = str(exc) or type(exc).__name__
            except Exception:  # noqa: BLE001  (a mistake in a plugin must not stop the rest)
                log.exception("plugin %s", plugin.title)
                why = "it failed"
            finally:
                plugin.connected = False
            plugin.problem = why
            if loop.time() - began > RETRY_MAX:
                wait = RETRY  # it worked for a while
            log.warning("plugin %s: %s; again in %g s", plugin.title, why, wait)
            await asyncio.sleep(wait)
            wait = min(wait * 2, RETRY_MAX)

    # -------------------------------------------------------------- settings

    def _of(self, key: str) -> Settings:
        return self._settings.get(key, Settings())

    def _checked(self, key: str, form: dict) -> Settings:
        """Settings as they were typed, or read from the file."""
        on, port = form.get("on"), form.get("port")
        if not isinstance(on, bool) or type(port) is not int or port not in PORTS:
            raise PluginError("say on or off, and port A or B")
        if not self._kinds[key].network:
            return Settings(on, port)
        host, tcp, password = str(form.get("host") or "").strip().lower(), form.get("tcp"), str(form.get("password") or "")
        if type(tcp) is not int or not 0 < tcp < 65536:
            raise PluginError("fill in the TCP port of the switch, usually 9007")
        if (host or on) and not HOST.fullmatch(host):
            raise PluginError("fill in the address of the switch, or search for it")
        if not PASSWORD.fullmatch(password):
            raise PluginError("the password can have 64 letters, digits and signs, and no spaces")
        return Settings(on, port, host, tcp, password)

    def known(self) -> list[dict]:
        """For the page Plugins. Without the passwords."""
        out = []
        for key, kind in self._kinds.items():
            s = asdict(self._of(key))
            out.append({"key": key, "title": kind.title, "about": kind.about, "network": kind.network,
                        "has_password": bool(s.pop("password"))} | s)  # fmt: skip
        return out

    def _kind(self, key: object) -> type[Plugin]:
        if not isinstance(key, str) or key not in self._kinds:
            raise PluginError("there is no such plugin")
        return self._kinds[key]

    async def find(self, key: object) -> list[dict]:
        kind = self._kind(key)
        async with self._finding:
            return await kind.find()

    async def change(self, key: object, form: dict) -> None:
        """Takes new settings. Without a password the one there was stays, but only for the same address: it must not
        go to another one."""
        self._kind(key)
        new = self._checked(key, form)
        async with self._changing:
            old = self._of(key)
            if not new.password and (old.host, old.tcp) == (new.host, new.tcp):
                new = replace(new, password=old.password)
            if new == old:
                return
            if key in self._asked:
                raise PluginError("the antenna is being switched: try again")
            settings = self._settings | {key: new}
            await asyncio.to_thread(write_private, self._path, {k: asdict(v) for k, v in settings.items()})
            self._settings = settings
            await self._stop(key)
            if new.on:
                self._start(key)

    async def forget(self) -> None:
        """All off, as in a new PiSCU-LAN."""
        async with self._changing:
            await self.stop()
            self._settings = {}
            await asyncio.to_thread(self._path.unlink, missing_ok=True)

    # ------------------------------------------------------------- the panel

    def state(self) -> list[dict]:
        """For the Antenna panels: of each plugin that is on."""
        return [
            {"key": k, "title": p.title, "port": p.port, "connected": p.connected, "switching": k in self.switching,
             "problem": p.problem, "note": p.note,
             "antennas": [{"id": a, "name": name} for a, name in p.antennas.items()],
             "selected": p.selected.get(p.port, 0), "other": p.selected.get(3 - p.port, 0)}
            for k, p in self.running.items()
        ]  # fmt: skip

    def _ready(self, key: str, antenna: int) -> Plugin:
        plugin = self.running.get(key)
        if plugin is None or not plugin.connected:
            raise PluginError("there is no connection with the antenna switch")
        if antenna not in plugin.antennas:
            raise PluginError("there is no such antenna")
        if plugin.selected.get(3 - plugin.port, 0) == antenna:
            raise PluginError(f"{plugin.antennas[antenna]} is in use on port {PORTS[3 - plugin.port]}")
        return plugin

    async def select(self, key: object, antenna: object) -> None:
        """The operator chose an antenna."""
        if not isinstance(key, str) or not isinstance(antenna, int) or isinstance(antenna, bool):
            raise PluginError("choose an antenna")
        self._ready(key, antenna)
        if key in self._asked:
            raise PluginError("the antenna is being switched: try again")
        self._asked.add(key)
        try:
            if why := await self._on_air():
                raise PluginError(why)
            plugin = self._ready(key, antenna)  # again: asking the radio took a moment
            if plugin.selected.get(plugin.port) == antenna:
                return
            self.switching.add(key)  # no wait between the radio's answer and this
            try:
                await asyncio.wait_for(plugin.select(antenna), SELECT_TIMEOUT)
            except TimeoutError:
                raise PluginError("the antenna switch does not answer") from None
            except OSError as exc:
                raise PluginError(f"the antenna switch cannot be reached: {exc}") from None
            log.info("plugin %s: port %s on %s", plugin.title, PORTS[plugin.port], plugin.antennas.get(antenna, antenna))
        finally:
            self.switching.discard(key)
            self._asked.discard(key)
