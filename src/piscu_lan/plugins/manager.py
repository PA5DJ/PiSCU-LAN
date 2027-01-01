"""Runs the plugins that are switched on, and lets the antenna follow the radio.

Each has a task of its own. When that ends or fails it starts again after a while; the rest of the program goes on.
One more task looks at the radio's frequency and puts each switch on the antenna for it, as Station Manager does: the
first antenna that is ticked for the band. Without a band or an antenna for it, the switch stays as it is.
Before a switch gets a command, the radio is asked whether it transmits. Without an answer nothing is switched.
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
#: How often to look at the frequency, and how long to wait after a switch could not be done (s).
FOLLOW = 0.5
FOLLOW_AGAIN = 1.0
HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9._-]{0,252})")
#: The protocol of the switches has no way to send a space.
PASSWORD = re.compile(r"[!-~]{0,64}")


class Plugins:
    def __init__(self, path: Path, kinds: dict[str, type[Plugin]], on_air: Callable[[], Awaitable[str]],
                 frequency: Callable[[], int | None]) -> None:  # fmt: skip
        """``on_air`` gives "" when the radio does not transmit, else why an antenna cannot be switched now;
        ``frequency`` gives the one the radio transmits on (Hz), None when that is not known."""
        self._path, self._kinds, self._on_air, self._frequency = path, kinds, on_air, frequency
        self._settings: dict[str, Settings] = self._load()
        self._tasks: dict[str, asyncio.Task] = {}
        self.running: dict[str, Plugin] = {}
        self._changing = asyncio.Lock()
        self._finding = asyncio.Lock()
        self._following: asyncio.Task | None = None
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
        if self._following is None:
            self._following = asyncio.create_task(self._follow(), name="plugin-follow")
        log.info("plugin %s: on, port %s", plugin.title, PORTS[plugin.port])

    async def _stop(self, key: str) -> None:
        plugin, task = self.running.pop(key, None), self._tasks.pop(key, None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            log.info("plugin %s: off", plugin.title)
        if not self.running and self._following is not None:
            following, self._following = self._following, None
            following.cancel()
            await asyncio.gather(following, return_exceptions=True)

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
            out.append({"key": key, "title": kind.title, "about": kind.about,
                        "has_password": bool(s.pop("password")), "status": self._says(key)} | s)  # fmt: skip
        return out

    def _says(self, key: str) -> dict | None:
        """How a plugin that is on is doing."""
        p = self.running.get(key)
        if p is None:
            return None
        if not p.connected:
            return {"ok": False, "text": f"No connection: {p.problem}." if p.problem else "Connecting…"}
        now = p.selected.get(p.port, 0)
        text = f"Port {PORTS[p.port]}: {p.antennas.get(now, f'antenna {now}') if now else 'no antenna'}. {p.status}"
        return {"ok": True, "text": " ".join(x for x in (text.strip(), p.note) if x)}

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

    # ------------------------------------------------------------- following

    async def _follow(self) -> None:
        loop = asyncio.get_running_loop()
        wished: dict[Plugin, int] = {}  # the antenna it should have had a moment ago
        settled: dict[Plugin, tuple[int, int]] = {}  # the frequency and antenna that were last right
        later: dict[Plugin, tuple[float, str]] = {}  # it could not be done: when to try again, and why
        while True:
            await asyncio.sleep(FOLLOW)
            try:
                hz = self._frequency()
                plugins = list(self.running.values())
                for memory in (wished, settled, later):
                    for gone in [p for p in memory if p not in plugins or not p.connected]:
                        del memory[gone]  # a switch that comes back is looked at again
                for plugin in plugins:
                    if not plugin.connected:
                        continue
                    wish, plugin.status = self._wish(plugin, hz)
                    steady, wished[plugin] = wished.get(plugin) == wish, wish
                    if not wish:
                        continue
                    if plugin.selected.get(plugin.port) == wish:
                        settled[plugin] = (hz, wish)
                    elif settled.get(plugin) == (hz, wish):
                        plugin.status += " Another program chose this antenna; the next change of frequency puts it right."
                    elif plugin.selected.get(3 - plugin.port) == wish:
                        # Not asked for: the Meister would block PTT.
                        plugin.status += f" {plugin.antennas[wish]} is in use on port {PORTS[3 - plugin.port]}: waiting until it is free."
                    elif plugin in later and loop.time() < later[plugin][0]:
                        plugin.status += later[plugin][1]
                    elif steady:
                        try:
                            await self._select(plugin, wish)
                            plugin.status = self._wish(plugin, hz)[1]
                        except PluginError as exc:
                            later[plugin] = (loop.time() + FOLLOW_AGAIN, f" Not switched: {exc}.")
                            plugin.status += later[plugin][1]
                            log.debug("plugin %s: %s", plugin.title, exc)
            except Exception:  # noqa: BLE001  (must go on)
                log.exception("following the radio")
                await asyncio.sleep(FOLLOW_AGAIN)

    @staticmethod
    def _wish(plugin: Plugin, hz: int | None) -> tuple[int, str]:
        """The antenna for a frequency, 0 to leave it as it is; and what to say about it."""
        if not hz:
            return 0, "Waiting for the frequency of the radio."
        mhz, band = f"{hz / 1e6:.3f} MHz", plugin.band(hz)
        if band is None:
            return 0, f"{mhz} is in no band of the switch: the antenna stays as it is."
        name, antenna = plugin.bands[band].name, plugin.antenna(band)
        if not antenna:
            return 0, f"{mhz}: the switch has no antenna for {name}, so it stays as it is."
        return antenna, f"The radio is on {mhz} ({name})."

    async def _select(self, plugin: Plugin, antenna: int) -> None:
        if why := await self._on_air():
            raise PluginError(why)
        # Asking the radio took a moment.
        if not plugin.connected or plugin.selected.get(3 - plugin.port) == antenna:
            raise PluginError("the switch changed meanwhile")
        self.switching.add(plugin.key)  # no wait between the radio's answer and this
        try:
            await asyncio.wait_for(plugin.select(antenna), SELECT_TIMEOUT)
        except TimeoutError:
            raise PluginError("the antenna switch does not answer") from None
        except OSError as exc:
            raise PluginError(f"the antenna switch cannot be reached: {exc}") from None
        finally:
            self.switching.discard(plugin.key)
        log.info("plugin %s: port %s on %s", plugin.title, PORTS[plugin.port], plugin.antennas.get(antenna, antenna))
