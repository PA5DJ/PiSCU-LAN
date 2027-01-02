"""Runs the plugins that are switched on, lets the antenna follow the radio, and does what the operator asks on their pages.

Each has a task of its own, and one more for its BCD controller. When that ends or fails it starts again after a while; the rest of
the program goes on. Another task looks at the radio's frequency and asks each plugin what its switch should be told then.
Whatever makes a switch switch goes through ``_guarded``: the radio is asked first whether it transmits. Without an answer
nothing is switched.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import asdict, fields, replace
from pathlib import Path

from ..web.qrz import write_private
from ..within import within
from . import bcd
from .base import PORTS, Log, Plugin, PluginError, Settings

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
NAMES = [f.name for f in fields(Settings)]
SWITCHES = ("on", "autostart", "auto", "failsafe", "failsafe_oob", "bcd", "bcd_autostart", "bcd_zero")
#: What a page of a plugin can change; the rest is on the page Plugins.
OPTIONS = ("autostart", "failsafe", "failsafe_antenna", "failsafe_oob", "bcd", "bcd_port", "bcd_autostart", "bcd_zero", "bcd_map")
#: With another one of these a new connection is needed.
CONNECTION = ("on", "host", "tcp", "password")


class Plugins:
    def __init__(self, path: Path, kinds: dict[str, type[Plugin]], on_air: Callable[[], Awaitable[str]],
                 frequency: Callable[[], int | None], radio_port: Callable[[], str] = lambda: "") -> None:  # fmt: skip
        """``on_air`` gives "" when the radio does not transmit, else why nothing can be switched now; ``frequency`` gives
        the one the radio transmits on (Hz), None when that is not known; ``radio_port`` is never used for anything else."""
        self._path, self._kinds, self._on_air, self._frequency, self._radio_port = path, kinds, on_air, frequency, radio_port
        self._settings: dict[str, Settings] = self._load()
        #: Those that are on; connected or not.
        self.running: dict[str, Plugin] = {}
        self.bcds: dict[str, bcd.Bcd] = {}
        self._tasks: dict[Plugin | bcd.Bcd, asyncio.Task] = {}
        self._changing = asyncio.Lock()
        self._finding = asyncio.Lock()
        self._one: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._following: asyncio.Task | None = None
        self._hz: int | None = None
        self._wished: dict[object, object] = {}  # what it should have been told a moment ago
        self._later: dict[object, tuple[float, str]] = {}  # it could not be done: when to try again, and why
        #: These switch right now: the web does not key the radio meanwhile.
        self.switching: set[str] = set()

    def _load(self) -> dict[str, Settings]:
        try:
            data = json.loads(self._path.read_text("utf-8"))
            return {k: self._checked(asdict(Settings()) | v) for k, v in data.items() if k in self._kinds}
        except (AttributeError, OSError, PluginError, TypeError, ValueError):
            return {}  # none yet, or not readable: all off

    # ------------------------------------------------------------- lifecycle

    def start(self) -> None:
        for key in self._kinds:
            if (s := self._of(key)).on:
                self._start(key, s.autostart, s.bcd_autostart)

    def _start(self, key: str, connect: bool, connect_bcd: bool, log_: Log | None = None) -> None:
        plugin = self.running[key] = self._kinds[key](self._of(key))
        plugin.log = log_ or plugin.log
        log.info("plugin %s: on, port %s", plugin.title, PORTS[plugin.port])
        if connect:
            self._connect(plugin)
        self._start_bcd(key, connect_bcd)
        if self._following is None:
            self._following = asyncio.create_task(self._follow(), name="plugin-follow")

    def _start_bcd(self, key: str, connect: bool) -> None:
        plugin = self.running[key]
        if plugin.settings.bcd:
            self.bcds[key] = bcd.Bcd(plugin.settings.bcd_port, self._radio_port, plugin.log)
            if connect:
                self._connect(self.bcds[key])

    def _connect(self, thing: Plugin | bcd.Bcd) -> None:
        if thing not in self._tasks:
            thing.problem = ""
            self._tasks[thing] = asyncio.create_task(self._keep(thing), name=f"plugin-{thing.title}")

    async def _disconnect(self, thing: Plugin | bcd.Bcd | None) -> bool:
        """Whether it was connected, or tried to be."""
        task = self._tasks.pop(thing, None)
        if task is None:
            return False
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        thing.log.add("info", f"{thing.title}: disconnected")
        return True

    async def _stop(self, key: str) -> None:
        plugin = self.running.pop(key, None)
        if plugin is not None:
            await self._disconnect(self.bcds.pop(key, None))
            await self._disconnect(plugin)
            log.info("plugin %s: off", plugin.title)
        if not self.running and self._following is not None:
            following, self._following = self._following, None
            following.cancel()
            await asyncio.gather(following, return_exceptions=True)

    async def stop(self) -> None:
        for key in list(self.running):
            await self._stop(key)

    async def _keep(self, thing: Plugin | bcd.Bcd) -> None:
        loop, wait = asyncio.get_running_loop(), RETRY
        while True:
            began = loop.time()
            try:
                await thing.run()
                why = "the connection ended"
            except (OSError, PluginError) as exc:
                why = str(exc) or type(exc).__name__
            except Exception:  # noqa: BLE001  (a mistake in a plugin must not stop the rest)
                log.exception("plugin %s", thing.title)
                why = "it failed"
            finally:
                thing.connected = False
            thing.problem = why
            if loop.time() - began > RETRY_MAX:
                wait = RETRY  # it worked for a while
            log.warning("plugin %s: %s; again in %g s", thing.title, why, wait)
            thing.log.add("error", f"{thing.title}: {why}; again in {wait:g} s")
            await asyncio.sleep(wait)
            wait = min(wait * 2, RETRY_MAX)

    # -------------------------------------------------------------- settings

    def _of(self, key: str) -> Settings:
        return self._settings.get(key, Settings())

    @staticmethod
    def _checked(form: dict) -> Settings:
        """Settings as they were typed, or read from the file."""
        port = form.get("port")
        if not isinstance(form.get("on"), bool) or type(port) is not int or port not in PORTS:
            raise PluginError("say on or off, and port A or B")
        if not all(isinstance(form[k], bool) for k in SWITCHES):
            raise PluginError("say on or off")
        host, tcp, password = str(form["host"] or "").strip().lower(), form["tcp"], str(form["password"] or "")
        if type(tcp) is not int or not 0 < tcp < 65536:
            raise PluginError("fill in the TCP port of the switch, usually 9007")
        if (host or form["on"]) and not HOST.fullmatch(host):
            raise PluginError("fill in the address of the switch, or search for it")
        if not PASSWORD.fullmatch(password):
            raise PluginError("the password can have 64 letters, digits and signs, and no spaces")
        if type(form["failsafe_antenna"]) is not int or not 1 <= form["failsafe_antenna"] <= 16:
            raise PluginError("choose the antenna for the failsafe")
        numbers, bcd_port = form["bcd_map"], form["bcd_port"]
        if not isinstance(numbers, (list, tuple)) or len(numbers) != len(bcd.BANDS) or not all(type(n) is int and 0 <= n <= 15 for n in numbers):
            raise PluginError("give each band a BCD number from 0 to 15")
        if not isinstance(bcd_port, str) or len(bcd_port) > 200 or (form["bcd"] and not bcd_port):
            raise PluginError("choose the serial port of the BCD controller")
        return Settings(**{k: form[k] for k in NAMES} | {"host": host, "password": password, "bcd_map": tuple(numbers)})

    def active(self) -> list[dict]:
        """For the menu."""
        return [{"key": key, "title": kind.title} for key, kind in self._kinds.items() if self._of(key).on]

    def known(self) -> list[dict]:
        """For the page Plugins. Without the passwords."""
        out = []
        for key, kind in self._kinds.items():
            s = self._of(key)
            out.append({"key": key, "title": kind.title, "about": kind.about, "on": s.on, "port": s.port, "host": s.host, "tcp": s.tcp,
                        "autostart": s.autostart, "has_password": bool(s.password), "status": self._says(key)})  # fmt: skip
        return out

    def _says(self, key: str) -> dict | None:
        """How a plugin that is on is doing."""
        p = self.running.get(key)
        if p is None:
            return None
        if not p.connected:
            return {"ok": False, "text": self._link(p)["text"]}
        now = p.selected.get(p.port, 0)
        text = f"Port {PORTS[p.port]}: {p.antennas.get(now, f'antenna {now}') if now else 'no antenna'}. {p.status}"
        return {"ok": True, "text": " ".join(x for x in (text.strip(), p.note) if x)}

    def _link(self, thing: Plugin | bcd.Bcd) -> dict:
        if thing.connected:
            return {"connected": True, "trying": True, "text": "Connected"}
        if thing not in self._tasks:
            return {"connected": False, "trying": False, "text": "Disconnected"}
        return {"connected": False, "trying": True, "text": f"No connection: {thing.problem}." if thing.problem else "Connecting…"}

    def _kind(self, key: object) -> type[Plugin]:
        if not isinstance(key, str) or key not in self._kinds:
            raise PluginError("there is no such plugin")
        return self._kinds[key]

    async def find(self, key: object) -> list[dict]:
        kind = self._kind(key)
        async with self._finding:
            return await kind.find()

    async def change(self, key: object, form: dict) -> None:
        """Takes new settings; what is not in ``form`` stays. Without a password the one there was stays, but only for the
        same address: it must not go to another one, which is taken without a password then. "auth": False drops it."""
        self._kind(key)
        async with self._changing:
            old = self._of(key)
            new = self._checked(asdict(old) | {"password": ""} | {k: form[k] for k in NAMES if k in form})
            if form.get("auth") is False:
                new = replace(new, password="")
            same = (old.host, old.tcp) == (new.host, new.tcp)
            if form.get("auth") is not False and not new.password and same:
                new = replace(new, password=old.password)
            if form.get("auth") is True and not new.password and same:
                raise PluginError("type the password of the switch, or clear 'It asks for a password'")
            await self._take(key, old, new)

    async def _take(self, key: str, old: Settings, new: Settings) -> None:
        if new == old:
            return
        settings = self._settings | {key: new}
        await asyncio.to_thread(write_private, self._path, {k: asdict(v) for k, v in settings.items()})
        self._settings = settings

        def other(*names: str) -> bool:
            return any(getattr(old, k) != getattr(new, k) for k in names)

        plugin = self.running.get(key)
        if other(*CONNECTION):
            had_bcd = self.bcds.get(key) in self._tasks
            kept = plugin.log if plugin else None
            await self._stop(key)
            if new.on:
                self._start(key, True, had_bcd or new.bcd_autostart, kept)
        elif plugin is not None:
            plugin.take(new)
            if other("bcd", "bcd_port"):
                await self._disconnect(self.bcds.pop(key, None))
                self._start_bcd(key, True)

    async def forget(self) -> None:
        """All off, as in a new PiSCU-LAN."""
        async with self._changing:
            await self.stop()
            self._settings = {}
            await asyncio.to_thread(self._path.unlink, missing_ok=True)

    # ------------------------------------------------------------- following

    async def _follow(self) -> None:
        while True:
            await asyncio.sleep(FOLLOW)
            try:
                hz = self._hz = self._frequency()
                things = {*self.running.values(), *self.bcds.values()}
                for memory in (self._wished, self._later):
                    for gone in [t for t in memory if t not in things or not t.connected]:
                        del memory[gone]  # one that comes back is looked at again
                # Together: one that does not answer must not hold up the other.
                looked = await asyncio.gather(*(self._look(*one, hz) for one in list(self.running.items())), return_exceptions=True)
                for failed in filter(None, looked):
                    raise failed
            except Exception:  # noqa: BLE001  (must go on)
                log.exception("following the radio")
                await asyncio.sleep(FOLLOW_AGAIN)

    async def _look(self, key: str, plugin: Plugin, hz: int | None) -> None:
        async def do(wish: object) -> None:
            if plugin.look(self._hz) == wish:  # the operator can have chosen MANUAL meanwhile
                await plugin.do(wish)

        if plugin.connected:
            why = await self._due(key, plugin, plugin.look(hz), do)
            if plugin.connected:
                if not why:
                    plugin.look(hz)
                plugin.status = plugin.says + why
        box = self.bcds.get(key)
        if box is not None and box.connected:
            s = plugin.settings
            value = bcd.wish(hz, s.bcd_map, s.bcd_zero)
            await self._due(key, box, None if value == box.value else value, box.set)

    async def _due(self, key: str, thing: Plugin | bcd.Bcd, wish: object | None, do: Callable[[object], Awaitable[None]]) -> str:
        """Does what it should, when that was so the time before too: turning the dial over a few bands switches nothing.
        Gives why it could not be done."""
        now = asyncio.get_running_loop().time
        if wish is None:
            self._wished.pop(thing, None)
            self._later.pop(thing, None)
            return ""
        steady = thing in self._wished and self._wished[thing] == wish
        self._wished[thing] = wish
        if thing in self._later and now() < self._later[thing][0]:
            return self._later[thing][1]
        if not steady:
            return ""
        try:
            await self._guarded(key, thing, lambda: do(wish))
        except PluginError as exc:
            self._later[thing] = (now() + FOLLOW_AGAIN, f" Not switched: {exc}.")
            log.debug("plugin %s: %s", thing.title, exc)
            return self._later[thing][1]
        self._later.pop(thing, None)
        if isinstance(thing, Plugin):
            log.info("plugin %s: port %s on %s", thing.title, PORTS[thing.port], thing.antennas.get(thing.selected.get(thing.port), "no antenna"))
        return ""

    async def _guarded(self, key: str, thing: Plugin | bcd.Bcd, do: Callable[[], Awaitable[None]]) -> None:
        """The only way to a command that can switch something."""
        async with self._one[key]:
            if why := await self._on_air():
                raise PluginError(why)
            if not thing.connected:  # asking the radio took a moment
                raise PluginError("there is no connection with it")
            self.switching.add(key)  # no wait between the radio's answer and this
            try:
                await within(do(), SELECT_TIMEOUT)
            except TimeoutError:
                raise PluginError("it does not answer") from None
            except OSError as exc:
                raise PluginError(f"it cannot be reached: {exc}") from None
            finally:
                self.switching.discard(key)

    # ------------------------------------------------- the page of a plugin

    def _running(self, key: object) -> Plugin:
        self._kind(key)
        if key not in self.running:
            raise PluginError("this plugin is off")
        return self.running[key]

    def panel(self, key: object, after: object = 0) -> dict:
        """What the page shows, and the lines of the log after number ``after``."""
        p, box = self._running(key), self.bcds.get(key)
        s = p.settings
        if p.connected:
            p.look(self._hz)  # as it is now
        ports = {n: {"antenna": p.selected.get(n, 0)} for n in PORTS} if p.connected else {}
        return {"key": key, "title": p.title, "link": self._link(p), "autostart": s.autostart, "host": s.host, "info": p.info, "hz": self._hz,
                "status": p.status if p.connected else "", "note": p.note if p.connected else "", "state": p.state if p.connected else "",
                "failsafe": p.failsafe, "auto": p.auto, "can_swap": p.can_swap, "port": p.port, "ports": ports,
                "antennas": list(p.antennas.items()) if p.connected else [],
                "bcd": {"link": self._link(box), "autostart": s.bcd_autostart, "value": box.value} if box else None,
                "log": p.log.after(after if type(after) is int else 0)}  # fmt: skip

    async def act(self, key: object, what: object, value: object = None) -> None:
        """A key on the page."""
        p = self._running(key)
        box = self.bcds.get(key)
        if what in ("connect", "bcd_connect"):
            thing = p if what == "connect" else box
            if thing is None or not isinstance(value, bool):
                raise PluginError("the BCD controller is off")
            async with self._changing:
                if p is not self.running.get(key) or thing is not p and thing is not self.bcds.get(key):
                    raise PluginError("the settings were just changed")
                if value:
                    self._connect(thing)
                else:
                    await self._disconnect(thing)
            return
        if what == "port":
            await self.change(key, {"port": value})
            p.log.add("info", f"This radio is on port {PORTS[value]}")
            return
        if not p.connected:
            raise PluginError("there is no connection with the switch")
        p.look(self._hz)  # as it is now
        if what == "auto" and isinstance(value, bool):
            if p.keeps_auto:
                await self._guarded(key, p, lambda: p.automatic(value))
            else:
                if value and (why := await self._on_air()):
                    raise PluginError(why)
                await self.change(key, {"auto": value})
            p.log.add("info", "AUTOMATIC" if value else "MANUAL")
        elif what == "antenna" and type(value) is int:
            if p.auto:
                raise PluginError("choose MANUAL first")
            await self._guarded(key, p, lambda: p.select(value))
            log.info("plugin %s: port %s on %s", p.title, PORTS[p.port], p.antennas.get(value, "no antenna"))
        elif what == "swap" and p.can_swap:
            await self._guarded(key, p, p.swap)
            log.info("plugin %s: the antennas of the ports changed over", p.title)
        else:
            raise PluginError("there is no such key")
        if p.connected:
            p.look(self._hz)
            p.status = p.says

    async def config(self, key: object) -> dict:
        """The settings for the page: those in the switch, and ours."""
        p = self._running(key)
        switch, problem = None, "There is no connection with the switch."
        if p.connected:
            try:
                switch, problem = await within(p.config(), 4 * SELECT_TIMEOUT), ""
            except TimeoutError:
                problem = "The switch does not answer."
            except (OSError, PluginError) as exc:
                problem = f"The settings in the switch cannot be read: {exc}."
        return {"switch": switch, "problem": problem, "parts": p.parts, "options": {k: getattr(p.settings, k) for k in OPTIONS},
                "own_failsafe": "failsafe" not in p.parts, "used": [[n, b.name] for n, b in p.bands.items()],
                "bcd_bands": [name for name, _, _ in bcd.BANDS],
                "serial_ports": await asyncio.to_thread(bcd.ports, self._radio_port())}  # fmt: skip

    async def options(self, key: object, form: dict) -> None:
        self._running(key)
        await self.change(key, {k: v for k, v in form.items() if k in OPTIONS})

    async def write(self, key: object, part: object, values: object, confirmed: object) -> dict:
        """Puts settings in the switch. Only when ``confirmed`` is just what would be changed now: else nothing is done, and the
        answer says what that is, for the operator to agree with."""
        p = self._running(key)
        if not p.connected:
            raise PluginError("there is no connection with the switch")
        if not isinstance(part, str) or part not in p.parts:
            raise PluginError("there is no such setting")
        changes = p.changes(part, await p.config(), values)
        texts = [c.text for c in changes]
        if not changes or confirmed != texts:
            return {"changes": texts, "done": False}
        done = 0
        try:
            for change in changes:
                await self._guarded(key, p, lambda change=change: p.send(change))
                done += 1
                log.info("plugin %s: changed in the switch: %s", p.title, change.text)
        except PluginError as exc:
            raise PluginError(f"{exc}; {done} of {len(changes)} changes are in the switch") from None
        finally:
            if done:
                p.written(part)
        return {"changes": texts, "done": True}
