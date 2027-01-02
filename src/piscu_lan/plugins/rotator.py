"""The plugin for a rotator: settings, the connection, and everything that can make it turn.

It is no antenna switch, so it does not use ``Plugins``: that one thinks in ports, bands and a radio to follow. A rotator only turns when
the operator says so.

What keeps it safe:
- a stop waits for nothing, and a command given before the stop but not sent yet is dropped (``_orders``);
- a key that turns has to be held: without word from the page for HOLD seconds it stops;
- it stops when it should turn but does not, when it gets to the sector to stay out of, and when the connection ends;
- no answer is not 0 degrees: the last position is shown as old, and nothing starts to turn.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sys
from collections import deque
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path

from ..web.logbook import LOCATOR
from ..web.qrz import write_private
from ..web.voacap import VoacapError, checked_antennas
from . import bcd, gs232, pathfinder
from .base import Log, PluginError
from .manager import HOST, PASSWORD

log = logging.getLogger(__name__)

RETRY, RETRY_MAX = 2.0, 30.0
#: How often to ask where it is, and the longest an answer may take (s).
POLL, ANSWER = 0.5, 1.0
#: PathFinder says so by itself, usually once a second: it gets this much longer (s).
PUSHED = 1.0
#: An Arduino starts again when its port opens (s).
START_WAIT = 6.0
#: So many questions without an answer end the connection.
MISSES = 4
#: A key that turns is let go when the page is silent this long (s).
HOLD = 1.0
#: It should turn, but the position stays the same this long (s). PathFinder can wait 5 s before it starts.
STALL = 12.0
#: It is there: this near (degrees), and still for this long (s).
NEAR, SETTLE = 3, 3.0
#: The interface itself may stop this far from the target (degrees).
TOLERANCE = 10
#: A key stops this long before the sector to stay out of (degrees): a rotator runs on for a moment.
MARGIN = 5


@dataclass(frozen=True, slots=True)
class Settings:
    on: bool = False
    autostart: bool = True
    kind: str = "serial"  # one of KINDS
    host: str = ""  # of PathFinder
    tcp: int = pathfinder.PORT
    password: str = field(default="", repr=False)
    port: str = ""  # as bcd.ports() names it
    baud: int = 9600
    elevation: bool = False
    range: int = 360  # 450: with overlap
    end: int = 0  # where the end stop of a rotator of 360 degrees is: north or south
    avoid: bool = False  # a sector to stay out of, clockwise
    avoid_from: int = 0
    avoid_to: int = 0
    quiet: bool = False  # does not start to turn while the radio transmits
    # Only for the page:
    locator: str = ""  # the middle of the map; without one that of the logbook
    beam: int = 60  # how wide the antenna radiates (degrees)
    presets: tuple[tuple[str, int], ...] = ()
    antennas: tuple[dict, ...] = ()  # as voacap.checked_antennas gives them


NAMES = [f.name for f in fields(Settings)]
SWITCHES = ("on", "autostart", "elevation", "avoid", "quiet")
#: With another one of these it stands still first, and connects again.
CONNECTION = ("on", "kind", "host", "tcp", "password", "port", "baud", "elevation", "range", "end", "avoid", "avoid_from", "avoid_to")
PRESETS_MAX = 12
#: A GS-232 interface on a USB port, PathFinder over the network, or only the map.
KINDS = ("serial", "pathfinder", "none")


def _whole(value: object, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def checked(form: dict) -> Settings:
    """Settings as they were typed, or read from the file."""
    if not all(isinstance(form[k], bool) for k in SWITCHES):
        raise PluginError("say on or off")
    if form["kind"] not in KINDS:
        raise PluginError("choose how the rotator is connected")
    if not isinstance(form["port"], str) or len(form["port"]) > 200 or (form["on"] and form["kind"] == "serial" and not form["port"]):
        raise PluginError("choose the serial port of the rotator")
    host, password = str(form["host"] or "").strip().lower(), form["password"]
    if (host or form["on"] and form["kind"] == "pathfinder") and not HOST.fullmatch(host):
        raise PluginError("fill in the address of PathFinder, such as 192.168.1.50")
    if not _whole(form["tcp"], 1, 65535):
        raise PluginError(f"fill in the TCP port of PathFinder, usually {pathfinder.PORT}")
    if not isinstance(password, str) or not PASSWORD.fullmatch(password):
        raise PluginError("the password can have 64 letters, digits and signs, and no spaces")
    if form["baud"] not in gs232.BAUDS or form["range"] not in (360, 450) or form["end"] not in (0, 180):
        raise PluginError("choose the speed, the range and the end stop from the lists")
    if not _whole(form["avoid_from"], 0, 359) or not _whole(form["avoid_to"], 0, 359):
        raise PluginError("give the sector in whole degrees, from 0 to 359")
    if form["avoid"] and form["avoid_from"] == form["avoid_to"]:
        raise PluginError("the sector to stay out of has no size")
    locator = str(form["locator"] or "").strip().upper()
    if locator and not LOCATOR.fullmatch(locator):
        raise PluginError(f"{locator[:20]} is not a locator")
    if not _whole(form["beam"], 1, 360):
        raise PluginError("give the beamwidth in whole degrees, from 1 to 360")
    presets = form["presets"]
    if not isinstance(presets, (list, tuple)) or len(presets) > PRESETS_MAX:
        raise PluginError(f"there can be {PRESETS_MAX} presets")
    for one in presets:
        if not isinstance(one, (list, tuple)) or len(one) != 2 or not isinstance(one[0], str) or not 0 < len(one[0].strip()) <= 20 or not _whole(one[1], 0, 359):
            raise PluginError("a preset has a name of at most 20 letters, and an azimuth from 0 to 359")
    try:
        antennas = checked_antennas(form["antennas"])
    except VoacapError as exc:
        raise PluginError(str(exc)) from None
    return Settings(**{k: form[k] for k in NAMES} | {"host": host, "antennas": antennas, "locator": locator, "presets": tuple((name.strip(), az) for name, az in presets)})


def avoided(s: Settings, az: float) -> bool:
    return s.avoid and (az - s.avoid_from) % 360 <= (s.avoid_to - s.avoid_from) % 360


def _travel(s: Settings, az: int) -> int:
    """How far it is from its end stop, where the cables are wound back. Interfaces count on to 450 in the overlap."""
    return az if s.range == 450 else (az - s.end) % 360


def _crosses(s: Settings, start: int, stop: int) -> bool:
    """Whether turning between these two (of ``_travel``) goes through the sector. Getting out of it is allowed."""
    base = 0 if s.range == 450 else s.end
    step = 1 if stop >= start else -1
    way = [avoided(s, base + t) for t in range(start, stop + step, step)]
    while len(way) > 1 and way[0]:
        del way[0]
    return any(way)


def heading(s: Settings, now: int, wanted: int) -> int:
    """What to tell the interface to get from ``now`` to a compass heading: in the overlap there are two ways."""
    wanted %= 360
    ways = [w for w in ((wanted, wanted + 360) if s.range == 450 else (wanted,)) if w <= max(359, s.range)]
    if avoided(s, wanted):
        raise PluginError(f"{wanted}° is in the sector to stay out of")
    start = _travel(s, now)
    free = [w for w in ways if not _crosses(s, start, _travel(s, w))]
    if not free:
        raise PluginError(f"the way to {wanted}° goes through the sector to stay out of")
    return min(free, key=lambda w: abs(_travel(s, w) - start))


class Rotator:
    key = "rotator"
    title = "Rotator"
    about = "A rotator with a Yaesu GS-232 interface on a USB port of the Pi, or PathFinder over the network. With a map of the propagation."

    def __init__(self, path: Path, on_air: Callable[[], Awaitable[str]], radio_port: Callable[[], str] = lambda: "",
                 home: Callable[[], str] = lambda: "", tuned: Callable[[], dict | None] = lambda: None) -> None:  # fmt: skip
        """``on_air`` gives "" when the radio does not transmit; ``radio_port`` is never used for the rotator; ``home`` gives the
        locator of the logbook in use; ``tuned`` the frequency and the mode of the radio."""
        self._path, self._on_air, self._radio_port, self._home, self._tuned = path, on_air, radio_port, home, tuned
        self.settings = self._load()
        self.log = Log()
        self.connected = False
        self.problem = ""
        self.note = ""  # why it stopped
        self.az: int | None = None
        self.el: int | None = None
        self.misses = 0
        self.doing = ""  # "to", "cw", "ccw", "up", "down", or "" when it was not told to turn
        self.target: tuple[int, int | None] | None = None
        self._moved = 0.0  # when it last turned, and where it was then: a potentiometer can jump a degree by itself
        self._mark = (0, 0)
        self._began_clear = True  # outside the sector
        self._press: object = None  # the key that is held, and when the page last said so
        self._held = 0.0
        self._ended: deque[object] = deque(maxlen=50)  # keys let go: their start can come later than their end
        self._orders = 0
        self._port: gs232.Port | pathfinder.Link | None = None
        self._up = False  # PathFinder says that it has elevation
        self._there = ""  # and what its locator is
        self._writer = ThreadPoolExecutor(1, "rotator")  # one: in the order in which they were given
        self._task: asyncio.Task | None = None
        self._changing = asyncio.Lock()

    def _load(self) -> Settings:
        try:
            return checked(asdict(Settings()) | json.loads(self._path.read_text("utf-8")))
        except (OSError, PluginError, TypeError, ValueError):
            return Settings()

    # ------------------------------------------------------------- lifecycle

    def start(self) -> None:
        if self.settings.on and self.settings.autostart:
            self._connect()

    @property
    def elevation(self) -> bool:
        return {"serial": self.settings.elevation, "pathfinder": self._up}.get(self.settings.kind, False)

    def _connect(self) -> None:
        if self._task is None and self.settings.kind != "none":
            self.problem = self.note = ""
            self._task = asyncio.create_task(self._keep(), name="rotator")

    async def _disconnect(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.log.add("info", "Disconnected")

    async def stop(self) -> None:
        await self._disconnect()

    async def change(self, form: dict) -> None:
        """Takes new settings; what is not in ``form`` stays. Without a password the one there was stays, but only for the same
        address: it must not go to another one."""
        async with self._changing:
            old = self.settings
            new = checked(asdict(old) | {k: form[k] for k in NAMES if k in form})
            if (new.host, new.tcp) == (old.host, old.tcp):
                new = replace(new, password=new.password or old.password)
            elif not form.get("password"):
                new = replace(new, password="")
            if new == old:
                return
            await asyncio.to_thread(write_private, self._path, asdict(new))
            if all(getattr(new, k) == getattr(old, k) for k in CONNECTION):
                self.settings = new
                return
            # The rest decides where it may turn: it stands still while that changes.
            going = self._task is not None
            await self._disconnect()
            self.settings = new
            self.az = self.el = None
            self._up, self._there = False, ""
            if new.on and (going or not old.on or any(getattr(new, k) != getattr(old, k) for k in CONNECTION[1:7])):
                self._connect()

    async def forget(self) -> None:
        async with self._changing:
            await self._disconnect()
            self.settings = Settings()
            await asyncio.to_thread(self._path.unlink, missing_ok=True)

    async def _keep(self) -> None:
        loop, wait = asyncio.get_running_loop(), RETRY
        while True:
            began = loop.time()
            try:
                await self._run()
            except (OSError, PluginError) as exc:
                self.problem = str(exc) or type(exc).__name__
            except Exception:  # noqa: BLE001  (the rest of the program goes on)
                log.exception("rotator")
                self.problem = "it failed"
            if loop.time() - began > RETRY_MAX:
                wait = RETRY
            log.warning("rotator: %s; again in %g s", self.problem, wait)
            self.log.add("error", f"{self.problem}; again in {wait:g} s")
            await asyncio.sleep(wait)
            wait = min(wait * 2, RETRY_MAX)

    def _open(self) -> gs232.Port | pathfinder.Link:
        if self.settings.kind == "pathfinder":
            s = self.settings
            return pathfinder.Link(s.host, s.tcp, s.password, lambda line: self.log.add("rx", line))
        found = next((p for p in bcd.ports(self._radio_port()) if p["id"] == self.settings.port), None)
        if found is None:
            raise PluginError("the rotator is not plugged in")
        try:
            return gs232.Port(found["device"], self.settings.baud, lambda line: self.log.add("error" if "ERROR" in line or line[0] == "?" else "rx", line))
        except (OSError, ValueError) as exc:  # SerialException is an OSError
            raise PluginError(f"the serial port of the rotator cannot be used: {exc}") from None

    async def _run(self) -> None:
        opening = asyncio.ensure_future(asyncio.to_thread(self._open))
        try:
            port = await asyncio.shield(opening)
        except asyncio.CancelledError:
            with contextlib.suppress(PluginError):
                await asyncio.to_thread((await opening).close)
            raise
        self._port, self.az, self.el, self.misses = port, None, None, 0
        remote = isinstance(port, pathfinder.Link)
        if remote:
            self._up, self._there = port.elevation, port.home if LOCATOR.fullmatch(port.home) else ""
        minding: asyncio.Task | None = None
        try:
            now = asyncio.get_running_loop().time
            until = now() + START_WAIT
            while not await self._ask(port):
                if now() > until:
                    raise PluginError("the rotator does not answer")
            self.connected, self.problem = True, ""
            self.log.add("info", f"Connected, at {self._where()}")
            if remote and not self.az:
                self.log.add("info", "PathFinder also says 0° when its rotator does not answer")
            log.info("rotator: connected, at %s", self._where())
            minding = asyncio.create_task(self._mind(), name="rotator-hold")
            while True:
                await asyncio.sleep(POLL)
                if await self._ask(port):
                    await self._judge()
                elif self.misses >= MISSES:
                    raise PluginError("the rotator does not answer any more")
        finally:
            self.connected = False
            if minding is not None:
                minding.cancel()
            try:
                if self.doing:
                    lost = remote and sys.exc_info()[0] is not asyncio.CancelledError
                    await self._halt_to_the_end()
                    if lost:
                        self.note = "The connection was lost while it turned, so the stop may not have arrived: look at PathFinder itself."
                        self.log.add("error", self.note)
            finally:
                self._port = None
                await asyncio.to_thread(port.close)

    async def _halt_to_the_end(self) -> None:
        """Stops it, also when this program ends meanwhile; that is only passed on afterwards, never forgotten."""
        halting = asyncio.ensure_future(self.halt(""))
        try:
            await asyncio.shield(halting)
        except PluginError:
            pass  # it is in the log
        except asyncio.CancelledError:
            with contextlib.suppress(PluginError):
                await halting
            raise

    async def _ask(self, port: gs232.Port) -> bool:
        try:
            at = await asyncio.to_thread(port.ask, gs232.query(self.elevation), ANSWER + PUSHED * isinstance(port, pathfinder.Link))
        except OSError:
            raise PluginError("the connection with PathFinder was lost" if isinstance(port, pathfinder.Link) else "the rotator was unplugged") from None
        if at is None:
            self.misses += 1
            return False
        self.misses = 0
        first, (self.az, self.el) = self.az is None, at
        if first or max(abs(self.az - self._mark[0]), abs((self.el or 0) - self._mark[1])) > 1:
            self._mark = self.az, self.el or 0
            self._moved = 0.0 if first else asyncio.get_running_loop().time()
        return True

    def _where(self) -> str:
        return "?" if self.az is None else f"{self.az}°" + (f", elevation {self.el}°" if self.elevation and self.el is not None else "")

    # -------------------------------------------------------------- watching

    async def _mind(self) -> None:
        """The key that turns it is let go when the page is gone."""
        now = asyncio.get_running_loop().time
        while True:
            await asyncio.sleep(HOLD / 10)
            if self._press is not None and now() - self._held > HOLD:
                with contextlib.suppress(PluginError):  # it is in the log
                    await self.halt("Stopped: the page with the key was not heard any more.")

    async def _judge(self) -> None:
        """After each position: is it there, is it stuck, or does it go where it should not?"""
        s, still = self.settings, asyncio.get_running_loop().time() - self._moved
        if not self.doing:
            return
        why = ""
        if self.doing == "to":
            az, el = self.target
            off = abs((self.az - az + 180) % 360 - 180)
            if el is not None and self.el is not None:
                off = max(off, abs(self.el - el))
            if self._began_clear and avoided(s, self.az):
                why = "Stopped: it came in the sector to stay out of."
            elif still >= SETTLE and off <= NEAR or still >= STALL and off <= TOLERANCE:
                self.doing = ""
                self.log.add("info", f"There, at {self._where()}")
                return
        elif self.doing in ("cw", "ccw"):
            ahead = self.az + (MARGIN if self.doing == "cw" else -MARGIN)
            if self._began_clear and (avoided(s, self.az) or avoided(s, ahead)):
                why = "Stopped at the sector to stay out of."
        if not why and still >= STALL:
            why = "Stopped: it does not turn. Is it at its end, or stuck?"
        if why:
            await self.halt(why)

    # ------------------------------------------------- what makes it turn

    async def halt(self, note: str = "") -> None:
        """Stops everything. Waits for nothing, and drops what was not sent yet."""
        self._orders += 1
        port, was = self._port, self.doing
        self.doing, self.target = "", None
        if self._press is not None:
            self._ended.append(self._press)
            self._press = None
        self.note = note
        if note:
            log.warning("rotator: %s", note)
            self.log.add("error", note)
        if port is None:
            raise PluginError("there is no connection with the rotator: stop it with its own control box")
        try:
            await asyncio.get_running_loop().run_in_executor(self._writer, port.write, gs232.STOP)
        except OSError as exc:
            self.note = "STOP could not be sent: stop it with its own control box."
            log.error("rotator: stop could not be sent: %s", exc)
            raise PluginError("stop could not be sent: stop it with its own control box") from None
        self.log.add("tx", gs232.STOP)
        if was:
            log.info("rotator: stop, at %s", self._where())

    def _ready(self) -> gs232.Port | pathfinder.Link:
        if self.settings.kind == "none":
            raise PluginError("there is no rotator: choose how it is connected, at its settings")
        if not self.connected or self._port is None:
            raise PluginError("there is no connection with the rotator")
        if self.misses or self.az is None:
            raise PluginError("the rotator does not say where it is")
        return self._port

    async def _give(self, command: str, orders: int, doing: str, target: tuple[int, int | None] | None = None) -> None:
        """Sends a command that turns, unless a stop came in between. What turns already is stopped first: PathFinder takes the other
        direction, or the same key again, for a stop."""
        if orders != self._orders:
            return
        port, now = self._ready(), asyncio.get_running_loop().time()
        turning = bool(self.doing) or now - self._moved < SETTLE
        # Before it is sent: whatever ends the connection from here on also stops it.
        self.doing, self.target, self.note, self._moved = doing, target, "", now
        self._began_clear = not avoided(self.settings, self.az)

        def write() -> bool:
            if orders != self._orders:
                return False
            if turning:
                port.write(gs232.STOP)
            port.write(command)
            return True

        try:
            sent = await asyncio.get_running_loop().run_in_executor(self._writer, write)
        except OSError as exc:
            raise PluginError(f"the rotator cannot be reached: {exc}") from None
        if sent:
            self.log.add("tx", f"{gs232.STOP}, {command}" if turning else command)
            log.info("rotator: %s, from %s", command, self._where())

    async def _may(self) -> None:
        if self.settings.quiet and (why := await self._on_air()):
            raise PluginError(why)
        self._ready()

    async def go(self, az: object, el: object = None) -> None:
        """Turns to a compass heading."""
        if not _whole(az, 0, 360):
            raise PluginError("give the azimuth in whole degrees, from 0 to 360")
        if el is not None and not (self.elevation and _whole(el, 0, 180)):
            raise PluginError("give the elevation in whole degrees, from 0 to 180")
        self._ready()
        self._orders += 1  # instead of what it was doing
        orders = self._orders
        await self._may()
        to = heading(self.settings, self.az, az)
        if el is not None and self.settings.kind == "pathfinder" and abs(to - self.az) > NEAR:
            # Its server gives the interface the old azimuth with a new elevation, so the one would undo the other.
            raise PluginError("PathFinder turns one at a time: first the azimuth, and the elevation when it is there")
        if orders != self._orders:
            return
        if self._press is not None:
            self._ended.append(self._press)
            self._press = None
        await self._give(gs232.go(to, el), orders, "to", (to, el))

    async def turn(self, way: object, press: object) -> None:
        """A key that turns as long as it is held. ``press``: a number of the page for this one press."""
        if way not in gs232.TURN or not isinstance(press, str) or not 0 < len(press) <= 64:
            raise PluginError("there is no such key")
        if way in ("up", "down") and not self.elevation:
            raise PluginError("this rotator has no elevation")
        if press in self._ended:
            return
        self._ready()
        now = asyncio.get_running_loop().time
        if way in ("cw", "ccw") and not avoided(self.settings, self.az) and avoided(self.settings, self.az + (MARGIN if way == "cw" else -MARGIN)):
            raise PluginError("that way is the sector to stay out of")
        if self._press is not None:
            self._ended.append(self._press)
        self._press, self._held = press, now()
        self._orders += 1
        orders = self._orders
        try:
            await self._may()
            await self._give(gs232.TURN[way], orders, way)  # not when it was let go meanwhile
        except PluginError:
            if self._press == press:
                self._press = None
            raise

    def hold(self, press: object) -> None:
        if press == self._press and press is not None:
            self._held = asyncio.get_running_loop().time()

    async def release(self, press: object) -> None:
        if not isinstance(press, str) or len(press) > 64:
            raise PluginError("there is no such key")
        if press == self._press:
            await self.halt()
        elif press not in self._ended:
            self._ended.append(press)

    # ---------------------------------------------------------- for the pages

    async def act(self, what: object, form: dict) -> None:
        """A key on the page."""
        if what == "stop":
            return await self.halt()
        if what == "hold":
            return self.hold(form.get("press"))
        if what == "release":
            return await self.release(form.get("press"))
        if not self.settings.on:
            raise PluginError("this plugin is off")
        if what == "turn":
            await self.turn(form.get("way"), form.get("press"))
        elif what == "go":
            await self.go(form.get("az"), form.get("el"))
        elif what in ("presets", "antennas"):
            await self.change({what: form.get("value")})
        elif what == "connect" and isinstance(form.get("value"), bool):
            async with self._changing:
                if form["value"] and self.settings.on:
                    self._connect()
                else:
                    await self._disconnect()
        else:
            raise PluginError("there is no such key")

    def _link(self) -> dict:
        if self.connected:
            text = "Connected" if not self.misses else "No answer"
            return {"connected": True, "trying": True, "text": text}
        if self._task is None:
            return {"connected": False, "trying": False, "text": "No rotator" if self.settings.kind == "none" else "Disconnected"}
        return {"connected": False, "trying": True, "text": f"No connection: {self.problem}." if self.problem else "Connecting…"}

    def panel(self, after: object = 0, radio: object = False) -> dict:
        """``radio``: with what the radio is tuned to."""
        s = self.settings
        return {"on": s.on, "kind": s.kind, "link": self._link(), "az": self.az, "el": self.el if self.elevation else None, "old": not self.connected or bool(self.misses),
                "doing": self.doing, "target": self.target[0] % 360 if self.target else None, "target_el": self.target[1] if self.target else None,
                "note": self.note, "elevation": self.elevation, "range": s.range, "avoid": [s.avoid_from, s.avoid_to] if s.avoid else None,
                "home": s.locator or self._home() or self._there, "beam": s.beam, "presets": s.presets, "antennas": s.antennas,
                "radio": self._tuned() if radio is True else None,
                "log": self.log.after(after if type(after) is int else 0)}  # fmt: skip

    def active(self) -> list[dict]:
        """For the menu."""
        return [{"key": self.key, "title": self.title}] if self.settings.on else []

    async def known(self) -> dict:
        """For the page Plugins."""
        link, status = self._link(), None
        if self.settings.on:
            text = self._where() + (f", turning to {self.target[0] % 360}°" if self.target and self.doing else "") + (f". {self.note}" if self.note else ".")
            status = {"ok": True, "text": "Only the map."} if self.settings.kind == "none" else {"ok": self.connected and not self.misses, "text": text if self.connected and not self.misses else link["text"]}
        return {"key": self.key, "title": self.title, "about": self.about, "status": status,
                **asdict(self.settings) | {"password": "", "has_password": bool(self.settings.password)},
                "ports": [{"id": p["id"], "name": p["name"]} for p in await asyncio.to_thread(bcd.ports, self._radio_port())], "bauds": gs232.BAUDS}  # fmt: skip
