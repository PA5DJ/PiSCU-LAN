"""The web interface: runs the SCU-LAN10 server and lets a browser set it up.

Until there is a login, PiSCU-LAN is "new": the network server does not run
and the browser shows the installation wizard. That asks for the setup code
printed by the installer, so nobody else on the network can claim the Pi.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
from urllib.parse import urlsplit
import logging
import re
import secrets
import socket
import sqlite3
import struct
import time
import tomllib
import urllib.request
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import replace
from importlib.resources import files
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import __version__, clock, detect, power, settings, ssh
from ..bluetooth import BluetoothError
from ..config import Config, ConfigError, parse
from ..hotspot import ADDRESS, INTERVAL, Hotspot
from ..network import Network, NetworkError, addresses
from ..protocol.messages import SCOPE_HIDDEN, SCOPE_LAYOUTS, SCOPE_ROW_LEN, ScopeRange, scope_af, scope_range, scope_vfo
from ..plugins import KINDS as PLUGINS
from ..panel import temperatures
from ..plugins import Amplifier, Dashboard, PluginError, Plugins, Rotator
from ..probe import probe_radio
from ..quietlog import NoRepeats
from ..server.udp import ScuLanServer
from ..rig.control import Refused
from ..within import within
from ..plugins.dashboard import mode_name
from . import digi, dxcc, tls
from .http import HttpError, Request, Response, Upgrade, WebSocket, serve
from .audio import AudioHub
from .audio import Refused as PttRefused
from .digi import Digi
from .features import KINDS as FEATURES
from .features import DIGI, LOGBOOK, RADIO, Features
from .logbook import FORMATS, TIME, Logbook, LogError, band_of
from .logs import LogFiles
from .qrz import NotThere, Qrz, QrzError
from .servers import KINDS, Servers
from .shackassistant import SECRETS
from .upload import SECRETS as UPLOAD_SECRETS
from .upload import Uploads
from .voacap import Voacap, VoacapError
from .rig import RigLink

log = logging.getLogger(__name__)

COOKIE = "piscu"
#: A login lasts this long, also over restarts and updates.
LOGIN_DAYS = 30
#: Where the logins are kept, next to the settings: a hash of each cookie, until when, and who.
LOGINS_FILE = "logins.json"
REPO = "PA5DJ/PiSCU-LAN"
#: The installer writes the commit it installed here.
COMMIT_FILE = Path("/opt/piscu-lan/COMMIT")
#: The branch on GitHub this Pi follows, written by the installer; main when it is missing.
BRANCH_FILE = Path("/opt/piscu-lan/BRANCH")
#: systemd (piscu-lan-update.path) starts the installer when this file appears.
UPDATE_REQUEST = Path("/run/piscu-lan/update")
#: The installer's progress: "<percent> <step>", or "failed". Gone after a restart of the Pi.
UPDATE_PROGRESS = Path("/run/piscu-lan-progress")
#: An update that did not start this many seconds after the request, will not.
UPDATE_START_TIME = 30
#: How often an installed Pi asks GitHub for a newer version, in seconds; sooner again after a failure.
UPDATE_CHECK_EVERY = 6 * 3600
UPDATE_CHECK_RETRY = 1800
#: Before each scope row on the web socket: frame number, VFO, low and high (Hz), mode.
SCOPE_HEAD = struct.Struct(">IIIIBBBxI")
SCOPE_MODE_CODES = {"CENTER": 1, "CURSOR": 2, "FIX": 3}
#: How often the socket looks for a new scope frame (s).
SCOPE_PUSH_WAIT = 0.02
#: Web sockets open at once, from all browsers together (the radio page opens four: scope, panel, sound, FT8).
MAX_SOCKETS = 12
#: The radio panel is told what changed this often (s).
RIG_PUSH = 0.1
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/digi.js": ("digi.js", "text/javascript; charset=utf-8"),
    "/digi.css": ("digi.css", "text/css; charset=utf-8"),
    "/logbook.css": ("logbook.css", "text/css; charset=utf-8"),
    "/servers.js": ("servers.js", "text/javascript; charset=utf-8"),
    "/logs.js": ("logs.js", "text/javascript; charset=utf-8"),
    "/logbook.js": ("logbook.js", "text/javascript; charset=utf-8"),
    "/plugins.js": ("plugins.js", "text/javascript; charset=utf-8"),
    "/rotormap.js": ("rotormap.js", "text/javascript; charset=utf-8"),
    "/worldmap.bin": ("worldmap.bin", "application/octet-stream"),
    "/amplifier.js": ("amplifier.js", "text/javascript; charset=utf-8"),
    "/rotator.js": ("rotator.js", "text/javascript; charset=utf-8"),
    "/propagation.js": ("propagation.js", "text/javascript; charset=utf-8"),
    "/plugins.css": ("plugins.css", "text/css; charset=utf-8"),
    "/microphone.js": ("microphone.js", "text/javascript; charset=utf-8"),
    "/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
    "/app.webmanifest": ("app.webmanifest", "application/manifest+json"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
    "/icons/icon-192.png": ("icons/icon-192.png", "image/png"),
    "/icons/icon-512.png": ("icons/icon-512.png", "image/png"),
    "/icons/icon-full.png": ("icons/icon-full.png", "image/png"),
}


class RecentLog(logging.Handler):
    """Keeps the last lines for the browser."""

    def __init__(self, size: int = 300) -> None:
        super().__init__(logging.INFO)
        self.lines: deque[str] = deque(maxlen=size)
        self.addFilter(NoRepeats())
        self.setFormatter(logging.Formatter("%(asctime)s  %(levelname)s  %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


def followed_branch() -> str:
    """The branch this Pi follows (install.sh writes it): main unless it was installed from another."""
    try:
        branch = BRANCH_FILE.read_text().strip()
    except OSError:
        return "main"
    return branch if re.fullmatch(r"[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*", branch) else "main"


def newest_commit() -> str:
    """The newest commit of the followed branch, or of main once that branch is gone (as install.sh does).
    Asks as git does: GitHub's API only answers 60 times an hour for a whole home network."""
    request = urllib.request.Request(
        f"https://github.com/{REPO}/info/refs?service=git-upload-pack", headers={"User-Agent": "PiSCU-LAN"}
    )
    with urllib.request.urlopen(request, timeout=10) as r:
        refs = r.read(1_000_000)
    try:
        return commit_of(refs, followed_branch())
    except ValueError:
        return commit_of(refs, "main")


def login_key(token: str) -> str:
    """What the logins file keeps of a cookie: its hash, so the file alone logs nobody in."""
    return hashlib.sha256(token.encode()).hexdigest()


def _fetch(url: str, limit: int = 2_000_000) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "PiSCU-LAN"})
    with urllib.request.urlopen(request, timeout=10) as r:
        return r.read(limit)


def version_at(commit: str) -> str:
    """The version number in pyproject.toml at ``commit``. Not GitHub's API, so not counted."""
    data = tomllib.loads(_fetch(f"https://raw.githubusercontent.com/{REPO}/{commit}/pyproject.toml").decode())
    return str(data["project"]["version"])


def changes_between(installed: str, newest: str) -> dict:
    """What the newest version adds: the first line of each commit, newest first.
    GitHub's API answers 60 times an hour per home network, so ask only for the update page."""
    data = json.loads(_fetch(f"https://api.github.com/repos/{REPO}/compare/{installed}...{newest}"))
    commits = [
        {"title": c["commit"]["message"].splitlines()[0], "date": c["commit"]["author"]["date"][:10]}
        for c in data["commits"]
        if c["commit"]["message"].strip()
    ]
    commits.reverse()
    return {"commits": commits, "more": max(0, int(data["total_commits"]) - len(data["commits"]))}


def commit_of(refs: bytes, branch: str = "main") -> str:
    found = re.search(rb"([0-9a-f]{40}) refs/heads/" + re.escape(branch.encode()) + rb"\n", refs)
    if not found:
        raise ValueError("it gave no version")
    return found[1].decode()


class WebApp:
    def __init__(self, path: Path, build: Callable[[Config], ScuLanServer], probe=probe_radio, network=None) -> None:
        self.path = path
        self.build = build
        self.probe = probe
        self.network = network or Network()
        self.hotspot = Hotspot(self.network)
        self.data = settings.load_raw(path)
        self.config = parse(self.data)
        self.server: ScuLanServer | None = None
        self.panel = None  # the HAT's LEDs and fan, set by the daemon
        self.problem = ""
        self.log = RecentLog()
        self.logins: dict[str, tuple[float, str]] = self._load_logins()  # cookie hash: until when (time.time), who
        self.code = self.config.web.setup_code or f"{secrets.randbelow(10**6):06d}"
        self._update_asked = 0.0  # time.time(); 0 = not since this program started
        self.newest = ""  # the newest commit on GitHub, as last seen
        self._watching: asyncio.Task | None = None
        self._hotspotting: asyncio.Task | None = None
        self._joining: asyncio.Task | None = None
        self._changing = asyncio.Lock()
        self._checking = asyncio.Lock()
        self._networking = asyncio.Lock()
        self._applying: asyncio.Task | None = None
        self._undoing: asyncio.Task | None = None
        self._http: asyncio.Server | None = None
        self.https: asyncio.Server | None = None
        self.fingerprint = ""  # SHA-256 of the HTTPS certificate, shown on the status page
        self._tls: ssl.SSLContext | None = None  # of the HTTPS server; another certificate goes into it
        self.sockets: set[WebSocket] = set()
        self.rig = RigLink(lambda: self.server, lambda: self.config.radio.model)
        self.audio = AudioHub(lambda: self.server, self._may_transmit)
        # systemd makes a folder for what must outlive an update (StateDirectory); elsewhere: next to the settings.
        folder = Path(os.environ.get("STATE_DIRECTORY") or path.parent)
        self.logs = LogFiles(folder / "logs")
        self.logbook = Logbook(folder / "logbook.db")
        self.qrz = Qrz(folder / "qrz.json")
        self.servers = Servers(folder / "sql.json")
        self.logbook.remote, self.logbook.make = self.servers.open, self.servers.make
        self.uploads = Uploads(folder / "uploads.json", self.logbook)
        self._uploading: asyncio.Task | None = None
        self.logbook.about = self._about
        self._countries: dxcc.Countries | None = None  # read at the first QSO for a logbook on a server
        self._log_news = asyncio.Event()  # something for the logbook's server
        self._syncing: asyncio.Task | None = None
        self.digi = Digi(lambda: self.server, hub=self.audio, rig=self._dial, log_=self.logbook, kept=folder / "digi.json", look_up=self.qrz.look_up)
        self.rig.on_yield = self.digi.give_way
        self.features = Features(folder / "features.json")
        self.plugins = Plugins(folder / "plugins.json", PLUGINS, self.rig.on_air, self.rig.frequency, lambda: self.config.radio.port)
        self.voacap = Voacap()
        self.rotator = Rotator(folder / "rotator.json", self.rig.on_air, lambda: self.config.radio.port, lambda: (self.logbook.current or {}).get("locator") or "",
                               self.rig.tuned)  # fmt: skip
        self.dashboard = Dashboard(folder / "dashboard.json", self._on_dashboard)
        self.amplifier = Amplifier(folder / "amplifier.json", self.rig.on_air, lambda: self.config.radio.port)

    @property
    def new(self) -> bool:
        return not self.data.get("account")

    @property
    def setup(self) -> str:
        """How the wizard opens: with a "code", "open" without one, or "closed" until a restart."""
        minutes = self.config.web.setup_minutes
        if not minutes:
            return "code"
        # On Linux this clock starts with the Pi, so restarting this program does not help.
        return "open" if time.monotonic() < minutes * 60 else "closed"

    @property
    def port(self) -> int:
        return self._http.sockets[0].getsockname()[1]

    # ------------------------------------------------------------- lifecycle

    async def start(self) -> None:
        logging.getLogger().addHandler(self.log)
        logging.getLogger().addHandler(self.logs)
        try:
            await asyncio.to_thread(self.logbook.open)
        except (LogError, OSError, sqlite3.Error) as exc:
            log.error("the logbook cannot be opened: %s", exc)
        loop = asyncio.get_running_loop()

        def changed(what: str, uid: str) -> None:
            loop.call_soon_threadsafe(self._log_news.set)
            self.uploads.wake()

        self.logbook.changed = changed
        try:
            await asyncio.to_thread(self.features.load, not self.new)
        except OSError as exc:
            log.error("cannot save which plugins are on: %s", exc)
        await self._take_features()
        web = self.config.web
        self.https = await self._start_https(web)
        self._http = await serve(self.handle if self.https is None else self._to_https, web.bind, web.port)
        log.info("web interface on port %d", self.port)
        if self.new:
            if self.setup == "code":
                log.info("not set up yet: open the web interface, setup code %s", self.code)
            else:
                log.info("not set up yet: open the web interface within %d minutes after the start", web.setup_minutes)
        else:
            await self._start_server()
        self.plugins.start()
        self.rotator.start()
        self.amplifier.start()
        self.dashboard.start()
        self._watching = asyncio.create_task(self._watch_updates(), name="update-check")
        self._hotspotting = asyncio.create_task(self._watch_network(), name="hotspot")

    async def _start_https(self, web) -> asyncio.Server | None:
        """HTTPS on web.https_port with this Pi's certificate, made now if missing. None: HTTP only."""
        self.fingerprint, self._tls = "", None
        if not web.https_port:
            return None
        paths = await asyncio.to_thread(tls.choose, self.path.parent)
        if paths is None:
            return None
        try:
            ctx = tls.context(*paths)
            server = await serve(self.handle, web.bind, web.https_port, ctx)
        except (OSError, ValueError) as exc:
            log.warning("no HTTPS on port %d: %s", web.https_port, exc)
            return None
        self.fingerprint, self._tls = tls.fingerprint(paths[0]), ctx
        log.info("HTTPS on port %d, certificate SHA-256 %s", web.https_port, self.fingerprint)
        return server

    async def _to_https(self, request: Request) -> Response | Upgrade:
        """Plain HTTP while HTTPS runs: browsers go to HTTPS, except on the Pi itself (an SSH tunnel to
        localhost, which the browser already trusts)."""
        if request.client in ("127.0.0.1", "::1") or request.client.startswith("::ffff:127."):
            return await self.handle(request)
        host = urlsplit("//" + request.headers.get("host", "")).hostname or "piscu-lan.local"
        host = f"[{host}]" if ":" in host else host
        port = self.config.web.https_port
        target = f"https://{host}{'' if port == 443 else f':{port}'}{request.path}"
        return Response(b"", 307, "text/plain", {"Location": target})

    async def stop(self) -> None:
        await self._end(self._watching, self._hotspotting, self._syncing, self._uploading)
        if self.https is not None:
            self.https.close()
        if self._http is not None:
            self._http.close()
        for ws in list(self.sockets):
            await ws.close(1001)
        await self.digi.close()
        await self.rotator.stop()
        await self.amplifier.stop()
        await self.dashboard.stop()
        await self.voacap.stop()
        await self.plugins.stop()
        await asyncio.to_thread(self.logbook.close)
        await self._stop_server()
        logging.getLogger().removeHandler(self.log)
        logging.getLogger().removeHandler(self.logs)
        await asyncio.to_thread(self.logs.write)

    @staticmethod
    async def _end(*tasks: asyncio.Task | None) -> None:
        for task in tasks:
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    def _must_be_on(self, key: str) -> None:
        if not self.features[key]:
            raise HttpError(409, f"{FEATURES[key][0]} is switched off under Configuration, Plugins")

    async def _take_features(self) -> None:
        """Starts and stops what belongs to rig control, FT8 / FT4 and the logbook. The logbook stays open: the rotator reads the own locator from it."""
        if not self.features[RADIO]:
            self.rig.stop()
            for ws in list(self.sockets):
                await ws.close(1001)
        self.digi.on = self.features[DIGI]
        if not self.digi.on:
            await self.digi.stop()
        if self.features[LOGBOOK] and self._syncing is None:
            self._syncing = asyncio.create_task(self._sync_logbook(), name="logbook-server")
            self._uploading = asyncio.create_task(self.uploads.run(), name="uploads")
        elif not self.features[LOGBOOK]:
            tasks, self._syncing, self._uploading = (self._syncing, self._uploading), None, None
            await self._end(*tasks)

    async def _start_server(self) -> None:
        self.problem = ""
        server = self.build(self.config)
        try:
            await server.start()
        except OSError as exc:
            self.problem = f"cannot start: {exc}"
            log.error("%s", self.problem)
            await server.stop()
            return
        self.server = server

    async def _stop_server(self) -> None:
        server, self.server = self.server, None
        if server is not None:
            await server.stop()

    async def _apply(self, form: dict) -> None:
        async with self._changing:
            data = settings.update(self.data, form)
            if not data.get("account"):
                raise ConfigError("choose a username and password")
            for key in ("setup_code", "setup_minutes"):
                data.get("web", {}).pop(key, None)
            await self._save(data)
            await self._stop_server()
            await self._start_server()

    async def _save(self, data: dict) -> None:
        await asyncio.to_thread(settings.save, self.path, data)
        self.data, self.config = data, parse(data)

    # -------------------------------------------------------------- requests

    async def handle(self, request: Request) -> Response:
        if request.method == "GET" and request.path in STATIC:
            name, kind = STATIC[request.path]
            return Response((files(__package__) / "static" / name).read_bytes(), type=kind)
        route = self.ROUTES.get((request.method, request.path))
        if route is None:
            raise HttpError(404, "not found")
        name, public = route
        if not public and not self._logged_in(request):
            raise HttpError(401, "log in first")
        return await getattr(self, name)(request)

    def _logged_in(self, request: Request) -> bool:
        return self.logins.get(login_key(request.cookie(COOKIE)), (0.0, ""))[0] > time.time()

    def _user(self, request: Request) -> str:
        return self.logins.get(login_key(request.cookie(COOKIE)), (0.0, ""))[1]

    def _load_logins(self) -> dict[str, tuple[float, str]]:
        try:
            data = json.loads((self.path.parent / LOGINS_FILE).read_text())
            now = time.time()
            return {str(k): (float(v[0]), str(v[1])) for k, v in data.items() if float(v[0]) > now}
        except (OSError, ValueError, TypeError, AttributeError, IndexError, KeyError):
            return {}  # none yet, or not readable: everybody logs in again

    def _save_logins(self) -> None:
        """Writes the logins that have not ended; only this program may read the file."""
        now = time.time()
        self.logins = {k: v for k, v in self.logins.items() if v[0] > now}
        path = self.path.parent / LOGINS_FILE
        temporary = path.with_name(path.name + ".tmp")
        try:
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump({k: list(v) for k, v in self.logins.items()}, f)
            os.replace(temporary, path)
        except OSError as exc:
            log.warning("cannot keep the logins over a restart: %s", exc)

    def _log_in(self, user: str = "", secure: bool = False) -> Response:
        token = secrets.token_urlsafe(32)
        self.logins[login_key(token)] = (time.time() + LOGIN_DAYS * 86400, user)
        self._save_logins()
        cookie = f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={LOGIN_DAYS * 86400}"
        if secure:
            cookie += "; Secure"  # over HTTPS: never sent over plain HTTP
        return Response.json({}, **{"Set-Cookie": cookie})

    async def state(self, request: Request) -> Response:
        login = self._logged_in(request)
        state = {"new": self.new, "login": login, "version": __version__, "update": login and self.update_waits()}
        state["hotspot"] = self.hotspot.active
        if login:
            state |= {"radio": self.features[RADIO], "digi": self.digi.offered, "logbook": self.features[LOGBOOK]}
            state["plugins"] = self.plugins.active() + self.rotator.active() + self.amplifier.active()
        return Response.json(state | ({"setup": self.setup} if self.new else {}))

    def update_waits(self) -> bool:
        """GitHub has a commit this Pi has not installed. Only for a copy put there by the installer."""
        try:
            installed = COMMIT_FILE.read_text().strip()
        except OSError:
            return False
        return bool(self.newest) and self.newest != installed

    async def _watch_updates(self) -> None:
        """Asks GitHub now and then, so the menu can say an update is waiting."""
        while True:
            wait = UPDATE_CHECK_EVERY
            if COMMIT_FILE.is_file():
                try:
                    self.newest = await asyncio.to_thread(newest_commit)
                except (OSError, ValueError) as exc:
                    log.debug("update check: %s", exc)
                    wait = UPDATE_CHECK_RETRY
            await asyncio.sleep(wait)

    async def login(self, request: Request) -> Response:
        form = request.json()
        name = ""
        async with self._checking:  # one at a time, so guessing stays slow
            if self.new and self.setup != "code":
                if self.setup == "closed":
                    raise HttpError(403, "the time for the setup is over: restart the Pi")
                ok = True
            elif self.new:
                ok = secrets.compare_digest(str(form.get("code", "")).strip().encode(), self.code.encode())
            else:
                name, password = str(form.get("username", "")), str(form.get("password", ""))
                ok = any(a.check(name, password) for a in self.config.server.session.accounts)
            if not ok:
                await asyncio.sleep(1.0)
                raise HttpError(403, "wrong setup code" if self.new else "wrong username or password")
        return self._log_in(name, request.secure)

    async def logout(self, request: Request) -> Response:
        request.json()
        self.logins.pop(login_key(request.cookie(COOKIE)), None)
        self._save_logins()
        return Response.json({})

    async def status(self, request: Request) -> Response:
        server = self.server
        cfg = self.config
        return Response.json(
            {
                "running": server is not None,
                "problem": self.problem,
                "model": cfg.radio.model,
                "base_port": cfg.server.base_port,
                "radio": bool(server and getattr(server.radio, "connected", True)),
                "client": self._client(server.sessions) if server else None,
                "transmitting": bool(server and server.sessions.ptt.keyed),
                "audio_packets": server.audio_chunks if server else 0,
                "scope_on": cfg.scope.source != "off",
                "scope_frames": server.scope_frames if server else 0,
                "transmit_on": cfg.audio.tx != "off",
                "addresses": addresses(),
                "https": self.fingerprint,
                "hat": self.panel.status() if self.panel is not None else None,
                "pi": await asyncio.to_thread(temperatures),
                "time": time.monotonic(),
                "log": list(self.log.lines),
            }
        )

    @staticmethod
    def _client(sessions) -> dict | None:
        if sessions.serial:
            return {"ip": "Bluetooth", "user": sessions.serial}
        if sessions.web:
            return {"ip": "Radio panel in the web interface", "user": sessions.web}
        s = sessions.session
        return {"ip": s.client_ip, "user": s.username} if s else None

    @property
    def _scope_rx(self) -> int:
        """The receiver the panel works on: 1 for SUB of an FTDX101, else 0."""
        return int(self.rig.model.two_rx and self.rig.state.values.get("vfo") == 1)

    def _scope_view(self, sub: int) -> tuple[int, bytes, int, ScopeRange | None, bytes]:
        """Frame number, the row of a receiver (850 levels, 792 with a known range; 0 =
        strongest), its VFO (0 = not known), the range, and its audio spectrum (empty without a range).
        An empty row without a scope."""
        server = self.server
        frame = server.last_scope if server and not server.user else b""  # another client has the radio: only for that one
        if not frame:
            return 0, b"", 0, None, b""
        layouts, values = SCOPE_LAYOUTS[self.rig.model.name], self.rig.state.values
        layout = layouts[sub]
        # Only the FTDX10's span and mode in the frame were measured. On the others the radio's own answers
        # to SS05 and SS06 win, which are there while the panel is in control.
        mode, span = "", None
        if self.rig.model.name != "FTDX10" and self.rig.in_control:
            suffix = "1" if sub else ""
            mode = {0: "CENTER", 1: "CURSOR", 2: "FIX"}.get(values.get("scope_mode" + suffix), "")
            span = values.get("span" + suffix)
        shown = scope_range(frame, layout, mode, span)
        row = bytes(frame[layout.row : layout.row + SCOPE_ROW_LEN])
        if shown:  # only the points on the span
            row = row[SCOPE_HIDDEN:-SCOPE_HIDDEN]
        return server.scope_frames, row, scope_vfo(frame, layout), shown, scope_af(frame, layout) if shown else b""

    async def scope(self, request: Request) -> Response:
        """The scope row, the rest in X- headers. Polled by older pages; the page uses scope_socket."""
        rx = self._scope_rx
        number, row, vfo, shown, _af = self._scope_view(rx)
        if not row:
            return Response(b"", type="application/octet-stream")
        headers = {"X-Frame": str(number), "X-VFO": str(vfo), "X-RX": str(rx)}
        if shown:
            headers |= {"X-Low": str(shown.low), "X-High": str(shown.high), "X-Mode": shown.mode, "X-Filter": str(shown.filter)}
        return Response(row, type="application/octet-stream", headers=headers)

    async def scope_socket(self, request: Request) -> Upgrade:
        """Each new scope frame as one binary message: SCOPE_HEAD (frame, VFO, low, high in Hz,
        mode: 0 none, 1 CENTER, 2 CURSOR, 3 FIX, the number of audio spectrum points, the
        receiver: 0 MAIN, 1 SUB, a spare byte, filter centre in Hz), then the row, then the audio spectrum. A header without a row: no scope.
        An FTDX101 gives two messages a frame, one for each receiver."""
        if not request.same_origin():
            raise HttpError(403, "another site")
        self._must_be_on(RADIO)
        if len(self.sockets) >= MAX_SOCKETS:
            raise HttpError(503, "too many open pages")

        async def run(ws: WebSocket) -> None:
            self.sockets.add(ws)
            try:
                sent = None
                while self._logged_in(request):
                    number = self.server.scope_frames if self.server and self.server.last_scope and not self.server.user else 0
                    for rx in range(1 + self.rig.model.two_rx) if number != sent else ():
                        number, row, vfo, shown, af = self._scope_view(rx)
                        mode = SCOPE_MODE_CODES.get(shown.mode, 0) if shown else 0
                        low, high, middle = (shown.low, shown.high, shown.filter) if shown else (0, 0, 0)
                        await ws.send(SCOPE_HEAD.pack(number, vfo, low, high, mode, len(af), rx, middle) + row + af)
                    sent = number
                    try:  # the radio sends about 25 frames a second
                        await within(ws.closed.wait(), SCOPE_PUSH_WAIT)
                        return
                    except TimeoutError:
                        pass
                await ws.close(4001, "log in first")
            finally:
                self.sockets.discard(ws)

        return Upgrade(run)

    def _may_transmit(self) -> str:
        """"" when the web panel may key the radio now, else why not."""
        if not self.rig.in_control:
            return "press Start control first"
        if self.config.audio.tx == "off":
            return "transmit audio is off: switch it on under Configuration, Radio and ports"
        if self.plugins.switching:
            return "the antenna is being switched"
        return ""

    def _dial(self) -> dict:
        """For FT8: the frequency and mode of the main receiver, and why the web may not key it now."""
        v = self.rig.state.values
        on_b = not self.rig.model.two_rx and v.get("vfo") == 1
        return {"hz": int(v.get("freq_b" if on_b else "freq_a", 0)), "mode": str(v.get("mode0", "")), "why": self._may_transmit()}

    async def audio_socket(self, request: Request) -> Upgrade:
        """Sound: sends the radio's RX audio (20 ms of 16 kHz S16LE mono per binary message) and
        {"type": "ptt", "on": ...} when this page's transmission starts or stops. Takes {"ptt": 1/0}
        (repeat 1 every 250 ms while the key is held) and, while keyed, microphone audio as binary
        messages of 16 kHz S16LE mono. Refusals come back as {"type": "error", "text": ...}."""
        if not request.same_origin():
            raise HttpError(403, "another site")
        self._must_be_on(RADIO)
        if len(self.sockets) >= MAX_SOCKETS:
            raise HttpError(503, "too many open pages")

        async def run(ws: WebSocket) -> None:
            self.sockets.add(ws)
            listener = self.audio.join()

            async def listen() -> None:
                while True:
                    message = await ws.receive()
                    if not self._logged_in(request):
                        return
                    if isinstance(message, bytes):
                        self.audio.microphone(listener, message)
                        continue
                    try:
                        data = json.loads(message)
                        self.audio.ptt(listener, bool(isinstance(data, dict) and data.get("ptt")))
                    except (PttRefused, ValueError) as exc:
                        await ws.send(json.dumps({"type": "error", "text": str(exc)}))

            listening = asyncio.create_task(listen(), name="audio-listen")
            keyed = False
            try:
                while self._logged_in(request) and not listening.done():
                    try:
                        await ws.send(await within(listener.queue.get(), 0.5))
                    except TimeoutError:
                        if ws.closed.is_set():
                            return
                    now = self.audio.keyer is listener and self.audio.keyed
                    if now != keyed:
                        keyed = now
                        await ws.send(json.dumps({"type": "ptt", "on": keyed}))
                if not ws.closed.is_set():
                    await ws.close(4001, "log in first")
            finally:
                listening.cancel()
                await asyncio.gather(listening, return_exceptions=True)
                self.audio.leave(listener)
                self.sockets.discard(ws)

        return Upgrade(run)

    async def rig_socket(self, request: Request) -> Upgrade:
        """The radio panel. Sends {"type": "hello", "model": ..., "values": ..., "user": ...,
        "control": ..., "swr": ..., "digi": whether this Pi can do FT8 and FT4} once, then {"type": "state", "values": what changed, "user": who else has the radio,
        "control": the web user who
        started control, "" when the panel only shows, "swr": the SWR warning (RigLink.swr) or null} when something changed.
        "asking": who wants to connect while the panel has the radio (RigLink.asking) or null, answered with
        {"set": "connection", "who": ..., "value": 1/0}.
        Takes {"set": "control", "value": 1/0} to start and stop control.
        Takes {"set": name, "value": v, "rx": 0/1}; a refused one is answered {"type": "error", "text": ...}."""
        if not request.same_origin():
            raise HttpError(403, "another site")
        self._must_be_on(RADIO)
        if len(self.sockets) >= MAX_SOCKETS:
            raise HttpError(503, "too many open pages")

        async def listen(ws: WebSocket) -> None:
            while True:
                message = await ws.receive()
                if not self._logged_in(request):
                    return
                try:
                    data = json.loads(message) if isinstance(message, str) else None
                    if not isinstance(data, dict):
                        raise Refused("a JSON object expected")
                    await self.rig.apply(data, self._user(request))
                except (Refused, RuntimeError, ValueError) as exc:
                    await ws.send(json.dumps({"type": "error", "text": str(exc)}))

        async def run(ws: WebSocket) -> None:
            self.sockets.add(ws)
            name = self._user(request)
            self.rig.open(name)
            listening = asyncio.create_task(listen(ws), name="rig-listen")
            try:
                sent = dict(self.rig.state.values)
                user, control, swr, asking = self.rig.user, self.rig.controller, self.rig.swr, self.rig.asking
                await ws.send(json.dumps({"type": "hello", "model": self.rig.model.info(), "values": sent,
                                          "user": user, "control": control, "swr": swr, "asking": asking,
                                          "digi": self.digi.offered}))
                while self._logged_in(request) and not listening.done():
                    try:
                        await within(ws.closed.wait(), RIG_PUSH)
                        return
                    except TimeoutError:
                        pass
                    now = self.rig.state.values
                    changed = {k: v for k, v in now.items() if sent.get(k) != v}
                    who = (self.rig.user, self.rig.controller, self.rig.swr, self.rig.asking)
                    if changed or who != (user, control, swr, asking):
                        sent |= changed
                        user, control, swr, asking = who
                        await ws.send(json.dumps({"type": "state", "values": changed, "user": user,
                                                  "control": control, "swr": swr, "asking": asking}))
                if not ws.closed.is_set():
                    await ws.close(4001, "log in first")
            finally:
                listening.cancel()
                await asyncio.gather(listening, return_exceptions=True)
                self.sockets.discard(ws)
                await self.rig.close(name)

        return Upgrade(run)

    async def digi_socket(self, request: Request) -> Upgrade:
        """FT8 and FT4 (web/digi.py). Sends {"type": "state", ... (Digi.state), "now": the Pi's time} at the
        start and when it changes, {"type": "messages", ...} with those decoded earlier, then each
        {"type": "message", ...} and {"type": "slot", ...} as they come, {"type": "logged", "callsign": ...},
        and the waterfall as binary messages: a byte that is 1 while sending, then a row (web/waterfall.py).
        Every second while transmitting is enabled {"type": "beat", "left": seconds until the runaway
        timeout, or null}, which the page answers with {"alive": 1}.
        Takes {"mode": "FT8", "FT4" or ""}, {"waterfall": 1/0}, {"set": {...}}, {"call": a decoded message},
        {"message": {"step": 1-6, "text": the operator's own or "", "take": 1/0}},
        {"tx": 1/0}, {"awake": 1} (starts the runaway timeout again), {"tune": 1/0}, {"halt": 1} and {"log": the QSO, or null not to log it}. It keeps decoding
        when the page closes, but does not keep transmitting."""
        if not request.same_origin():
            raise HttpError(403, "another site")
        self._must_be_on(DIGI)
        if len(self.sockets) >= MAX_SOCKETS:
            raise HttpError(503, "too many open pages")

        async def listen(ws: WebSocket, page) -> None:
            while True:
                message = await ws.receive()
                if not self._logged_in(request):
                    return
                try:
                    data = json.loads(message)
                    if not isinstance(data, dict):
                        raise ValueError("a JSON object expected")
                    await self.digi.command(page, data)
                except (TypeError, ValueError, PttRefused) as exc:
                    await ws.send(json.dumps({"type": "error", "text": str(exc)}))

        async def run(ws: WebSocket) -> None:
            self.sockets.add(ws)
            page = self.digi.join()
            listening = asyncio.create_task(listen(ws, page), name="digi-listen")
            sent, beat = None, 0.0
            try:
                await ws.send(json.dumps({"type": "messages", "messages": list(self.digi.messages)}))
                while self._logged_in(request) and not listening.done():
                    if (state := self.digi.state()) != sent:
                        sent = state
                        await ws.send(json.dumps(state | {"now": time.time()}))
                    if page is self.digi.driver and time.monotonic() - beat > 1:
                        beat = time.monotonic()
                        await ws.send(json.dumps({"type": "beat", "left": self.digi.left if self.digi.enabled else None}))
                    try:
                        item = await within(page.queue.get(), 0.2)
                        await ws.send(item if isinstance(item, bytes) else json.dumps(item))
                    except TimeoutError:
                        if ws.closed.is_set():
                            return
                if not ws.closed.is_set():
                    await ws.close(4001, "log in first")
            finally:
                listening.cancel()
                await asyncio.gather(listening, return_exceptions=True)
                self.digi.leave(page)
                self.sockets.discard(ws)

        return Upgrade(run)

    def _fill(self, uids: object, what: object) -> int:
        """Updates QSOs of the logbook from their callsign: "dxcc", or from QRZ the "name" or the "station"."""
        if what == "dxcc":
            return self.logbook.fill(uids, self._about)
        wanted = {"name": ("name",), "station": ("name", "qth", "country", "locator", "dxcc")}.get(str(what))
        if wanted is None:
            raise LogError("unknown request")
        found = {}
        for call in self.logbook.calls(uids):  # before the logbook is held: this waits for the internet
            with contextlib.suppress(NotThere):
                found[call] = {k: v for k, v in self.qrz.look_up(call).items() if k in wanted}
        return self.logbook.fill(uids, lambda call: found.get(call, {}))

    def _about(self, call: str) -> dict[str, str]:
        if self._countries is None:
            self._countries = dxcc.load(digi.FOLDER / "cty.dat") or dxcc.Countries("")
        return self._countries.about(call)

    async def _sync_logbook(self) -> None:
        """Keeps a logbook on a server up to date: at once when something was logged, and every few seconds."""
        while True:
            self._log_news.clear()
            again = await asyncio.to_thread(self.logbook.sync)
            with contextlib.suppress(TimeoutError):
                await within(self._log_news.wait(), again)

    def _save_server(self, data: dict) -> None:
        key = self.servers.save(*(data.get(k) for k in ("server", "name", "host", "port", "user", "password", "kind")))
        self.logbook.server_changed(key, next(s["name"] for s in self.servers.known() if s["server"] == key))

    def _forget_server(self, server: str) -> None:
        self.logbook.server_gone(server)
        self.servers.forget(server)
        self.uploads.tidy()

    def _remove_book(self, book: object, name: object) -> None:
        self.logbook.remove_book(book, name)
        self.uploads.tidy()

    def _logbook_state(self) -> dict:
        """What most requests of the logbook page are answered with."""
        book = self.logbook
        return book.books() | {"qrz": self.qrz.username, "servers": self.servers.known(), "kinds": {k: v.title for k, v in KINDS.items()}, "formats": [{"format": k, "title": f.title, "about": f.about} for k, f in FORMATS.items()],
                               "link": book.link, "news": book.news,
                               "uploads": self.uploads.state()}  # fmt: skip

    async def log_request(self, request: Request) -> Response:
        """The logbooks (web/logbook.py): {"do": ...} with what it needs; most answer with the new state."""
        data, book = request.json(), self.logbook
        if data.get("do") != "qrz":  # that one is for the rotator too
            self._must_be_on(LOGBOOK)
        fields = data.get("fields") if isinstance(data.get("fields"), dict) else {}
        jobs = {
            "books": lambda: None,
            "create": lambda: book.create(fields, str(data.get("server") or ""), data.get("take") is True),
            "change": lambda: book.change(data.get("book"), fields),
            "choose": lambda: book.choose(data.get("book")),
            "remove-book": lambda: self._remove_book(data.get("book"), data.get("name")),
            "add": lambda: book.add(fields),
            "edit": lambda: book.edit(data.get("uids"), fields),
            "remove": lambda: book.remove(data.get("uids")),
            "sql-save": lambda: self._save_server(data),
            "sql-open": lambda: book.connect(str(data.get("server")), str(data.get("database"))),
            "sql-forget": lambda: self._forget_server(str(data.get("server"))),
            "setup": lambda: self.uploads.save(data.get("book"), fields),
            "upload-again": lambda: self.uploads.again(data.get("service")),
            "upload": lambda: self.uploads.send(data.get("service"), data.get("uids")),
            "upload-skip": lambda: self.uploads.skip(data.get("service")),
            "qrz-login": lambda: self.qrz.set_login(data.get("username"), data.get("password")),
        }
        try:
            if data.get("do") == "find":
                return Response.json(await asyncio.to_thread(
                    book.find, data.get("text"), data.get("offset"), data.get("sort"), data.get("down", True)))  # fmt: skip
            if data.get("do") == "uids":
                return Response.json({"uids": await asyncio.to_thread(book.uids, data.get("text"))})
            if data.get("do") == "before":
                return Response.json({"qsos": await asyncio.to_thread(book.before, data.get("callsign"))})
            if data.get("do") == "qrz":
                return Response.json(await asyncio.to_thread(self.qrz.look_up, str(data.get("callsign", ""))))
            if data.get("do") == "sql-find":
                return Response.json({"books": await asyncio.to_thread(self.servers.find, data.get("server"))})
            if data.get("do") == "station-setup":
                return Response.json(await asyncio.to_thread(self.uploads.setup, data.get("book")))
            if data.get("do") == "export":
                file, text = await asyncio.to_thread(book.export, data.get("format"), data.get("uids"))
                return Response.json({"file": file, "text": text})
            if data.get("do") == "fill":
                return Response.json({"filled": await asyncio.to_thread(self._fill, data.get("uids"), data.get("what"))})
            if data.get("do") == "import":
                return Response.json(await asyncio.to_thread(book.load, str(data.get("text", ""))))
            if data.get("do") not in jobs and data.get("do") != "sql-test":
                raise LogError("unknown request")
            more = fields.get("more") if isinstance(fields.get("more"), dict) else {}
            if (data["do"] in ("qrz-login", "sql-save", "sql-test") or any(more.get(key) for key in (*SECRETS, *UPLOAD_SECRETS))) and self.https is not None and not request.secure:
                raise HttpError(403, "over HTTPS only")
            if data["do"] == "sql-test":
                return Response.json({"books": await asyncio.to_thread(
                    self.servers.test, *(data.get(k) for k in ("server", "host", "port", "user", "password", "kind")))})  # fmt: skip
            await asyncio.to_thread(jobs[data["do"]])
            if data["do"] in ("change", "setup", "choose", "remove-book", "sql-save", "sql-forget"):
                self._log_news.set()
            return Response.json(await asyncio.to_thread(self._logbook_state))
        except (LogError, QrzError) as exc:
            raise HttpError(400, str(exc)) from None

    async def read_logs(self, request: Request) -> Response:
        """The log files (web/logs.py): {"log", "text", "problems", "all"}."""
        data = request.json()
        return Response.json(await asyncio.to_thread(
            self.logs.read, data.get("log"), data.get("text"), data.get("problems"), data.get("all")))  # fmt: skip

    async def devices(self, request: Request) -> Response:
        def look(find) -> dict:
            try:
                return {"ok": True, "text": find()}
            except detect.DetectError as exc:
                return {"ok": False, "text": str(exc)}

        def find() -> dict:
            model = detect.pi_model()
            method = detect.acc_method(self.config.scope.method, model)
            # Not a Pi that can read it: say so, whatever the setting.
            ready, text = detect.scope_ready(method if detect.scope_method(model) else "")
            return {
                "cat": look(detect.find_cat_port),
                "audio": look(detect.find_audio_device),
                "board": model,
                "board_method": detect.scope_method(model),  # "" if it cannot read the ACC scope
                "scope": {"ok": ready, "text": text, "method": method},
                "wiring": detect.scope_wiring(),
            }

        return Response.json(await asyncio.to_thread(find))

    async def find_radio(self, request: Request) -> Response:
        request.json()
        async with self._changing:
            if self.server is not None:
                raise HttpError(409, "the radio is in use")
            try:
                return Response.json(await asyncio.to_thread(self.probe))
            except (OSError, ValueError) as exc:
                raise HttpError(404, str(exc)) from None

    async def get_settings(self, request: Request) -> Response:
        # The Bluetooth page is only offered when the Pi has Bluetooth.
        return Response.json(settings.current(self.data) | {"has_bluetooth": detect.has_bluetooth()})

    async def put_settings(self, request: Request) -> Response:
        form = request.json()
        relogin = "username" in form or form.get("password")
        try:
            await self._apply(form)
        except ConfigError as exc:
            raise HttpError(400, str(exc)) from None
        except OSError as exc:
            raise HttpError(500, f"cannot save: {exc}") from None
        if relogin:
            self.logins.clear()
            return self._log_in(settings.usernames(self.data)[0], request.secure)
        return Response.json({})

    # ----------------------------------------------------------------- users

    async def users(self, request: Request) -> Response:
        return Response.json({"users": settings.usernames(self.data), "you": self._user(request)})

    async def add_user(self, request: Request) -> Response:
        form = request.json()
        return await self._change_users(request, settings.add_user, form.get("username"), form.get("password"))

    async def change_password(self, request: Request) -> Response:
        form = request.json()
        return await self._change_users(request, settings.change_password, form.get("username"), form.get("password"))

    async def remove_user(self, request: Request) -> Response:
        return await self._change_users(request, settings.remove_user, request.json().get("username"))

    async def _change_users(self, request: Request, change: Callable[..., dict], name: object, *args: object) -> Response:
        if self.new:
            raise HttpError(409, "first finish the wizard")
        async with self._changing:
            try:
                await self._save(change(self.data, name, *args))
            except ConfigError as exc:
                raise HttpError(400, str(exc)) from None
            except OSError as exc:
                raise HttpError(500, f"cannot save: {exc}") from None
            if self.server is not None:
                sessions = self.server.sessions
                sessions.config = replace(sessions.config, accounts=self.config.server.session.accounts)
                if change is not settings.add_user and sessions.session and sessions.session.username == name:
                    log.info("login of %s changed: ending the connection", name)
                    await self._stop_server()
                    await self._start_server()
        if change is settings.add_user:
            return Response.json({})
        # Logins with the old password end; who made the change stays logged in.
        you = self._user(request)
        self.logins = {k: v for k, v in self.logins.items() if v[1] != name}
        self._save_logins()
        return self._log_in(you, request.secure) if you == name and change is settings.change_password else Response.json({})

    # --------------------------------------------------------------- plugins

    async def _on_dashboard(self) -> dict | None:
        """What the plugin HAM4LIFE Dashboard shows of the station."""
        tuned = self.rig.tuned()
        if tuned is None:
            return None
        book, mode = self.logbook.current or {}, mode_name(tuned["mode"])
        if self.digi.mode and mode.startswith("DATA"):
            mode = self.digi.mode
        day = (datetime.now(timezone.utc) - timedelta(days=1)).strftime(TIME)
        return {"hz": tuned["hz"], "band": band_of(tuned["hz"]), "mode": mode, "radio": self.rig.model.name, "heard": self.rig.silent,
                **{k: book.get(k) or "" for k in ("station", "operator", "locator", "location")}, "last": await asyncio.to_thread(self.logbook.last, day)}  # fmt: skip

    async def get_plugins(self, request: Request) -> Response:
        return Response.json({"plugins": [*self.features.known({DIGI: "" if self.digi.supported else self.digi.problem()}), *self.plugins.known(), await self.rotator.known(), await self.amplifier.known(), await self.dashboard.known()]})

    async def set_plugin(self, request: Request) -> Response:
        form = request.json()
        if (form.get("password") or form.get("api_key")) and self.https is not None and not request.secure:
            raise HttpError(403, "over HTTPS only")
        try:
            if (key := form.get("plugin")) in FEATURES:
                if key == DIGI and form.get("on") is True and not self.digi.supported:
                    raise PluginError("FT8 and FT4 need a Raspberry Pi 4 or later")
                async with self._changing:
                    await asyncio.to_thread(self.features.change, key, form.get("on"))
                    await self._take_features()
            else:
                own = {one.key: one for one in (self.rotator, self.amplifier, self.dashboard)}.get(key)
                await (own.change(form) if own else self.plugins.change(key, form))
        except PluginError as exc:
            raise HttpError(400, str(exc)) from None
        except OSError as exc:
            raise HttpError(500, f"cannot save: {exc}") from None
        return await self.get_plugins(request)

    async def find_plugin(self, request: Request) -> Response:
        """The switches of a plugin's kind that are on the network."""
        return Response.json({"found": await self._plugin(self.plugins.find(request.json().get("plugin")))})

    async def _plugin(self, doing: Awaitable) -> object:
        try:
            return await doing
        except PluginError as exc:
            raise HttpError(409, str(exc)) from None
        except OSError as exc:
            raise HttpError(500, f"cannot save: {exc}") from None

    async def plugin_panel(self, request: Request) -> Response:
        form = request.json()
        try:
            return Response.json(self.plugins.panel(form.get("plugin"), form.get("after")))
        except PluginError as exc:
            raise HttpError(409, str(exc)) from None

    async def plugin_act(self, request: Request) -> Response:
        form = request.json()
        await self._plugin(self.plugins.act(form.get("plugin"), form.get("do"), form.get("value")))
        return await self.plugin_panel(request)

    async def plugin_config(self, request: Request) -> Response:
        return Response.json(await self._plugin(self.plugins.config(request.json().get("plugin"))))

    async def plugin_options(self, request: Request) -> Response:
        form = request.json()
        await self._plugin(self.plugins.options(form.get("plugin"), form))
        return await self.plugin_config(request)

    async def plugin_write(self, request: Request) -> Response:
        """Settings in the switch itself: first asked without "confirm", and then again with what the answer said."""
        form = request.json()
        return Response.json(await self._plugin(self.plugins.write(form.get("plugin"), form.get("part"), form.get("values"), form.get("confirm"))))

    async def voacap_map(self, request: Request) -> Response:
        """A map of the chances, or what there is of it: see web/voacap.py."""
        form = request.json()
        question = form.get("question")
        if not isinstance(question, dict) or not isinstance(form.get("page"), str) or not 0 < len(form["page"]) <= 40:
            raise HttpError(400, "bad request")
        try:
            return Response.json(self.voacap.ask(form["page"], question, form.get("have")))
        except VoacapError as exc:
            raise HttpError(400, str(exc)) from None

    async def rotator_panel(self, request: Request) -> Response:
        form = request.json()
        return Response.json(self.rotator.panel(form.get("after"), form.get("radio")))

    async def rotator_act(self, request: Request) -> Response:
        form = request.json()
        await self._plugin(self.rotator.act(form.get("do"), form))
        return Response.json(self.rotator.panel(form.get("after"), form.get("radio")))

    async def amplifier_panel(self, request: Request) -> Response:
        return Response.json(self.amplifier.panel(request.json().get("after")))

    async def amplifier_act(self, request: Request) -> Response:
        form = request.json()
        await self._plugin(self.amplifier.act(form.get("do"), form))
        return await self.amplifier_panel(request)

    # --------------------------------------------------------------- network

    async def _net(self, do: Callable, *args: object) -> object:
        try:
            return await asyncio.to_thread(do, *args)
        except NetworkError as exc:
            raise HttpError(400, str(exc)) from None

    async def get_network(self, request: Request) -> Response:
        def look() -> dict:
            hotspot = {"on": self.config.hotspot.enabled, "active": self.hotspot.active, "ssid": self.hotspot.ssid,
                       "address": ADDRESS, "error": self.hotspot.error}
            return self.network.overview() | {
                "countries": self.network.countries(), "hostname": socket.gethostname(), "hotspot": hotspot,
            }

        return Response.json(await self._net(look))

    async def network_confirm(self, request: Request) -> Response:
        return Response.json({"confirm": self.network.confirm_seconds()})

    async def network_keep(self, request: Request) -> Response:
        request.json()
        await self._net(self.network.keep)
        log.info("network change confirmed")
        return Response.json({})

    async def network_ip(self, request: Request) -> Response:
        form = request.json()
        if self.server and self.server.sessions.ptt.keyed:
            raise HttpError(409, "the radio is transmitting")
        async with self._networking:
            apply = await self._net(self.network.set_ip, str(form.get("uuid", "")), form)
            seconds = self.network.confirm_seconds()
            if not seconds:
                await self._net(apply)
        if seconds:
            log.info("network change: undone unless confirmed within %d s", seconds)

            async def later() -> None:
                await asyncio.sleep(1.0)  # first let the answer reach the browser
                async with self._networking:
                    await asyncio.to_thread(apply)

            async def tell_if_undone() -> None:
                await asyncio.sleep(seconds + 1.0)
                if self.network.undone():
                    log.warning("network change not confirmed: the old settings are back, which ends connections")

            self._applying = asyncio.create_task(later())
            self._undoing = asyncio.create_task(tell_if_undone())
        return Response.json({"confirm": seconds})

    async def wifi_scan(self, request: Request) -> Response:
        if self.hotspot.active:  # the radio cannot search meanwhile
            return Response.json({"networks": self.hotspot.seen})
        return Response.json({"networks": await self._net(self.network.scan)})

    async def _wifi(self, do: Callable, *args: object) -> Response:
        async with self._networking:
            await self._net(do, *args)
        return Response.json({})

    async def wifi_add(self, request: Request) -> Response:
        form = request.json()
        if self.hotspot.active and form.get("connect") is True:
            # This browser is on the hotspot, which has to go first: answer now, the result comes later.
            await self._net(self.hotspot.check, form)
            if self._joining is not None and not self._joining.done():
                raise HttpError(409, "already joining a network")

            async def later() -> None:
                await asyncio.sleep(1.0)  # first let the answer reach the browser
                async with self._networking:
                    try:
                        await asyncio.to_thread(self.hotspot.join, form)
                    except NetworkError as exc:
                        log.warning("Wi-Fi hotspot: %s", exc)

            self._joining = asyncio.create_task(later(), name="wifi-join")
            return Response.json({"joining": True})
        return await self._wifi(self.network.add_wifi, form)

    async def wifi_order(self, request: Request) -> Response:
        return await self._wifi(self.network.order_wifi, request.json().get("uuids"))

    async def wifi_forget(self, request: Request) -> Response:
        return await self._wifi(self.network.forget_wifi, request.json().get("uuid"))

    async def wifi_country(self, request: Request) -> Response:
        return await self._wifi(self.network.set_country, request.json().get("country"))

    async def set_hotspot(self, request: Request) -> Response:
        on = request.json().get("on")
        if not isinstance(on, bool):
            raise HttpError(400, "say on or off")
        async with self._changing:
            try:
                await self._save(self.data | {"hotspot": {"enabled": on}})
            except OSError as exc:
                raise HttpError(500, f"cannot save: {exc}") from None
        return Response.json({})

    def _hotspot_allowed(self) -> bool:
        if not self.config.hotspot.enabled:
            return False
        if not self.new or self.setup != "closed":
            return True
        now = time.time()  # the time for the setup is over, but somebody is still busy with it
        return any(until > now for until, _ in self.logins.values())

    async def _watch_network(self) -> None:
        """Makes the hotspot when the Pi has no network, and removes it when it has."""
        while True:
            try:
                async with self._networking:
                    await asyncio.to_thread(self.hotspot.tick, self._hotspot_allowed())
            except NetworkError as exc:
                log.warning("Wi-Fi hotspot: %s", exc)
            except Exception:  # noqa: BLE001  (it must keep watching)
                log.exception("Wi-Fi hotspot")
            await asyncio.sleep(INTERVAL)

    # ----------------------------------------------------------------- clock

    async def get_time(self, request: Request) -> Response:
        return Response.json(await asyncio.to_thread(clock.state))

    async def set_time(self, request: Request) -> Response:
        data = request.json()
        try:
            if "server" in data:
                clock.use_server(data["server"])
                log.info("time server: %s", data["server"] or "the standard ones")
            else:
                clock.shift(data.get("shift"))
                log.info("clock set from the web interface: %+.3f s", data["shift"])
        except clock.ClockError as exc:
            raise HttpError(400, str(exc)) from None
        return Response.json({"ok": True})

    # ------------------------------------------------------------------- SSH

    # ----------------------------------------------- the certificate to trust

    def _certificate(self) -> dict:
        now, new = (tls.read_trusted(self.path.parent / name) for name in (tls.TRUSTED, tls.TRUSTED_NEW))
        return {"possible": self._tls is not None, "used": now and now.about(), "new": new and new.about()}

    async def get_certificate(self, request: Request) -> Response:
        return Response.json(self._certificate())

    async def set_certificate(self, request: Request) -> Response:
        """ "make": a new one, to install first. "use": from now on HTTPS uses it."""
        do, folder = request.json().get("do"), self.path.parent
        if self._tls is None:
            raise HttpError(409, "HTTPS is off")
        try:
            if do == "make":
                if not clock.is_set():
                    raise HttpError(409, "the clock of the Pi is not set yet, see Configuration, Time (NTP)")
                await asyncio.to_thread(tls.make_trusted, folder)
            elif do == "use":
                self._tls.load_cert_chain(folder / tls.TRUSTED_NEW)  # for the next connections
                os.replace(folder / tls.TRUSTED_NEW, folder / tls.TRUSTED)
                self.fingerprint = tls.fingerprint(folder / tls.TRUSTED)
                log.warning("HTTPS uses another certificate now, SHA-256 %s", self.fingerprint)
            else:
                raise HttpError(400, "say what to do")
        except FileNotFoundError:
            raise HttpError(409, "make the certificate first") from None
        except OSError as exc:
            raise HttpError(500, f"this did not work: {exc}") from None
        return Response.json(self._certificate())

    async def certificate_file(self, request: Request) -> Response:
        folder = self.path.parent
        found = tls.read_trusted(folder / tls.TRUSTED_NEW) or tls.read_trusted(folder / tls.TRUSTED)
        if found is None:
            raise HttpError(404, "make the certificate first")
        return Response(found.authority, type="application/x-x509-ca-cert", headers={"Content-Disposition": 'attachment; filename="piscu-lan.crt"'})

    async def get_ssh(self, request: Request) -> Response:
        return Response.json(ssh.state())

    async def set_ssh(self, request: Request) -> Response:
        on = request.json().get("on")
        try:
            ssh.request(on)
        except ssh.SshError as exc:
            raise HttpError(400, str(exc)) from None
        log.warning("SSH switched %s from the web interface", "on" if on else "off")
        return Response.json({"ok": True})

    async def set_power(self, request: Request) -> Response:
        way = request.json().get("do")
        if self.server and self.server.sessions.ptt.keyed:
            raise HttpError(409, "the radio is transmitting")
        try:
            await asyncio.to_thread(power.request, way)
        except power.PowerError as exc:
            raise HttpError(409, str(exc)) from None
        log.warning("the Pi %s, asked by %s", "shuts down" if way == "off" else "restarts", self._user(request) or "the wizard")
        return Response.json({})

    # ------------------------------------------------------------- Bluetooth

    async def get_bluetooth(self, request: Request) -> Response:
        link = self.server.bluetooth if self.server else None
        return Response.json({"enabled": self.config.bluetooth.enabled} | (await link.status() if link else {}))

    async def _bluetooth(self, request: Request, do: str, key: str) -> Response:
        value = request.json().get(key)
        link = self.server.bluetooth if self.server else None
        if link is None:
            raise HttpError(409, "Bluetooth is off")
        try:
            await getattr(link, do)(value)
        except BluetoothError as exc:
            raise HttpError(409, str(exc)) from None
        return Response.json({})

    async def bluetooth_pair(self, request: Request) -> Response:
        return await self._bluetooth(request, "pair", "on")

    async def bluetooth_answer(self, request: Request) -> Response:
        return await self._bluetooth(request, "answer", "yes")

    async def bluetooth_forget(self, request: Request) -> Response:
        return await self._bluetooth(request, "forget", "address")

    async def check_update(self, request: Request) -> Response:
        try:
            installed = COMMIT_FILE.read_text().strip()
        except OSError:
            installed = ""
        try:
            newest = await asyncio.to_thread(newest_commit)
        except (OSError, ValueError) as exc:
            raise HttpError(502, f"GitHub cannot be reached: {exc}") from None
        self.newest = newest
        answer = {"installed": installed, "newest": newest, "possible": UPDATE_REQUEST.parent.is_dir(),
                  "branch": followed_branch(),
                  "version": __version__, "newest_version": "", "changes": None, "changes_url": ""}
        if newest != installed:
            # Extras: without them the update still works.
            try:
                answer["newest_version"] = await asyncio.to_thread(version_at, newest)
            except (OSError, ValueError, KeyError) as exc:
                log.info("version of the newest commit unknown: %s", exc)
            if re.fullmatch(r"[0-9a-f]{40}", installed):
                answer["changes_url"] = f"https://github.com/{REPO}/compare/{installed[:12]}...{newest[:12]}"
                try:
                    answer["changes"] = await asyncio.to_thread(changes_between, installed, newest)
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    log.info("list of changes unknown: %s", exc)
        return Response.json(answer)

    async def start_update(self, request: Request) -> Response:
        request.json()
        if self.server and self.server.sessions.ptt.keyed:
            raise HttpError(409, "the radio is transmitting")
        asked = time.time()
        try:
            UPDATE_REQUEST.touch()
        except OSError as exc:
            raise HttpError(500, f"cannot start the update: {exc}") from None
        self._update_asked = asked
        log.info("update requested from the web interface")
        return Response.json({})

    async def update_progress(self, request: Request) -> Response:
        """Also without login: the page asks while this program restarts."""
        percent, step = 100, ""
        try:
            # Right after the request the file can still be about an earlier update.
            if UPDATE_PROGRESS.stat().st_mtime >= self._update_asked - 1:
                number, _, step = UPDATE_PROGRESS.read_text().strip().partition(" ")
                if number == "failed":
                    return Response.json({"percent": 0, "step": "", "failed": True})
                percent = min(100, int(number))
            elif self._update_asked:
                percent = 0
        except OSError:
            percent = 0 if self._update_asked else 100
        except ValueError:
            percent = 1  # read while the installer was writing
        late = not percent and time.time() - self._update_asked > UPDATE_START_TIME
        return Response.json({"percent": percent, "step": step, "failed": late})

    async def reset(self, request: Request) -> Response:
        """Back to the defaults, and through the wizard again. Only this browser stays logged in."""
        if request.json().get("confirm") is not True:
            raise HttpError(400, "confirm the reset")
        key, user = login_key(request.cookie(COOKIE)), self._user(request)
        async with self._changing:
            code = f"{secrets.randbelow(10**6):06d}"
            await self._save(settings.reset(self.data, code))
            self.code = code
            await self._stop_server()
            self.logins = {key: (self.logins[key][0], "")}
            self._save_logins()
            await asyncio.to_thread(self.qrz.set_login, "", "")
            await asyncio.to_thread(self.servers.forget)
            await asyncio.to_thread(self.uploads.forget)
            await asyncio.to_thread(self.features.forget)
            await self._take_features()
            await self.plugins.forget()
            await self.rotator.forget()
            await self.amplifier.forget()
            await self.dashboard.forget()
            await asyncio.to_thread(self.logs.clear)
        log.warning("settings reset to the defaults by %s: the wizard is open, setup code %s", user or "the wizard", code)
        return Response.json({"code": code})

    async def restart(self, request: Request) -> Response:
        request.json()
        async with self._changing:
            await self._stop_server()
            await self._start_server()
        return Response.json({})

    #: (method, path): (name, also without login)
    ROUTES = {
        ("GET", "/api/state"): ("state", True),
        ("POST", "/api/login"): ("login", True),
        ("POST", "/api/logout"): ("logout", False),
        ("GET", "/api/status"): ("status", False),
        ("GET", "/api/scope"): ("scope", False),
        ("GET", "/api/ws/scope"): ("scope_socket", False),
        ("GET", "/api/ws/rig"): ("rig_socket", False),
        ("GET", "/api/ws/audio"): ("audio_socket", False),
        ("GET", "/api/ws/digi"): ("digi_socket", False),
        ("POST", "/api/logbook"): ("log_request", False),
        ("POST", "/api/logs"): ("read_logs", False),
        ("GET", "/api/devices"): ("devices", False),
        ("POST", "/api/find-radio"): ("find_radio", False),
        ("GET", "/api/certificate"): ("get_certificate", False),
        ("POST", "/api/certificate"): ("set_certificate", False),
        ("GET", "/piscu-lan.crt"): ("certificate_file", False),
        ("GET", "/api/settings"): ("get_settings", False),
        ("POST", "/api/settings"): ("put_settings", False),
        ("GET", "/api/users"): ("users", False),
        ("POST", "/api/users/add"): ("add_user", False),
        ("POST", "/api/users/password"): ("change_password", False),
        ("POST", "/api/users/remove"): ("remove_user", False),
        ("GET", "/api/plugins"): ("get_plugins", False),
        ("POST", "/api/plugins"): ("set_plugin", False),
        ("POST", "/api/plugins/find"): ("find_plugin", False),
        ("POST", "/api/plugins/panel"): ("plugin_panel", False),
        ("POST", "/api/plugins/do"): ("plugin_act", False),
        ("POST", "/api/plugins/config"): ("plugin_config", False),
        ("POST", "/api/plugins/options"): ("plugin_options", False),
        ("POST", "/api/plugins/write"): ("plugin_write", False),
        ("POST", "/api/voacap"): ("voacap_map", False),
        ("POST", "/api/rotator"): ("rotator_panel", False),
        ("POST", "/api/rotator/do"): ("rotator_act", False),
        ("POST", "/api/amplifier"): ("amplifier_panel", False),
        ("POST", "/api/amplifier/do"): ("amplifier_act", False),
        ("GET", "/api/network"): ("get_network", False),
        ("GET", "/api/network/confirm"): ("network_confirm", False),
        ("POST", "/api/network/keep"): ("network_keep", False),
        ("POST", "/api/network/ip"): ("network_ip", False),
        ("GET", "/api/wifi/scan"): ("wifi_scan", False),
        ("POST", "/api/wifi/add"): ("wifi_add", False),
        ("POST", "/api/wifi/order"): ("wifi_order", False),
        ("POST", "/api/wifi/forget"): ("wifi_forget", False),
        ("POST", "/api/wifi/country"): ("wifi_country", False),
        ("POST", "/api/hotspot"): ("set_hotspot", False),
        ("GET", "/api/time"): ("get_time", False),
        ("POST", "/api/time"): ("set_time", False),
        ("GET", "/api/ssh"): ("get_ssh", False),
        ("POST", "/api/ssh"): ("set_ssh", False),
        ("POST", "/api/power"): ("set_power", False),
        ("GET", "/api/bluetooth"): ("get_bluetooth", False),
        ("POST", "/api/bluetooth/pair"): ("bluetooth_pair", False),
        ("POST", "/api/bluetooth/answer"): ("bluetooth_answer", False),
        ("POST", "/api/bluetooth/forget"): ("bluetooth_forget", False),
        ("GET", "/api/update"): ("check_update", False),
        ("GET", "/api/update/progress"): ("update_progress", True),
        ("POST", "/api/update"): ("start_update", False),
        ("POST", "/api/restart"): ("restart", False),
        ("POST", "/api/reset"): ("reset", False),
    }
