"""The web interface: runs the SCU-LAN10 server and lets a browser set it up.

Until there is a login, PiSCU-LAN is "new": the network server does not run
and the browser shows the installation wizard. That asks for the setup code
printed by the installer, so nobody else on the network can claim the Pi.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
import urllib.request
from collections import deque
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path

from .. import __version__, detect, settings
from ..config import Config, ConfigError, parse
from ..protocol.messages import scope_main_row
from ..probe import probe_radio
from ..quietlog import NoRepeats
from ..server.udp import ScuLanServer
from .http import HttpError, Request, Response, serve

log = logging.getLogger(__name__)

COOKIE = "piscu"
LOGIN_HOURS = 12
REPO = "PA5DJ/PiSCU-LAN"
#: The installer writes the commit it installed here.
COMMIT_FILE = Path("/opt/piscu-lan/COMMIT")
#: systemd (piscu-lan-update.path) starts the installer when this file appears.
UPDATE_REQUEST = Path("/run/piscu-lan/update")
#: Where a scope frame holds the VFO frequency, in Hz.
VFO_OFFSETS = {"FTDX10": 3038, "FTDX101D": 3068, "FTDX101MP": 3068}
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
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


def newest_commit() -> str:
    request = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/commits/main",
        headers={"Accept": "application/vnd.github.sha", "User-Agent": "PiSCU-LAN"},
    )
    with urllib.request.urlopen(request, timeout=10) as r:
        return r.read(100).decode("ascii").strip()


class WebApp:
    def __init__(self, path: Path, build: Callable[[Config], ScuLanServer], probe=probe_radio) -> None:
        self.path = path
        self.build = build
        self.probe = probe
        self.data = settings.load_raw(path)
        self.config = parse(self.data)
        self.server: ScuLanServer | None = None
        self.problem = ""
        self.log = RecentLog()
        self.logins: dict[str, float] = {}
        self.code = self.config.web.setup_code or f"{secrets.randbelow(10**6):06d}"
        self._changing = asyncio.Lock()
        self._checking = asyncio.Lock()
        self._http: asyncio.Server | None = None

    @property
    def new(self) -> bool:
        return not self.data.get("account")

    @property
    def port(self) -> int:
        return self._http.sockets[0].getsockname()[1]

    # ------------------------------------------------------------- lifecycle

    async def start(self) -> None:
        logging.getLogger().addHandler(self.log)
        web = self.config.web
        self._http = await serve(self.handle, web.bind, web.port)
        log.info("web interface on port %d", self.port)
        if self.new:
            log.info("not set up yet: open the web interface, setup code %s", self.code)
        else:
            await self._start_server()

    async def stop(self) -> None:
        if self._http is not None:
            self._http.close()
        await self._stop_server()
        logging.getLogger().removeHandler(self.log)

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
            data.get("web", {}).pop("setup_code", None)
            await asyncio.to_thread(settings.save, self.path, data)
            self.data, self.config = data, parse(data)
            await self._stop_server()
            await self._start_server()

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
        return self.logins.get(request.cookie(COOKIE), 0.0) > time.monotonic()

    def _log_in(self) -> Response:
        now = time.monotonic()
        self.logins = {k: t for k, t in self.logins.items() if t > now}
        token = secrets.token_urlsafe(32)
        self.logins[token] = now + LOGIN_HOURS * 3600
        cookie = f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={LOGIN_HOURS * 3600}"
        return Response.json({}, **{"Set-Cookie": cookie})

    async def state(self, request: Request) -> Response:
        return Response.json({"new": self.new, "login": self._logged_in(request), "version": __version__})

    async def login(self, request: Request) -> Response:
        form = request.json()
        async with self._checking:  # one at a time, so guessing stays slow
            if self.new:
                ok = secrets.compare_digest(str(form.get("code", "")).strip().encode(), self.code.encode())
            else:
                name, password = str(form.get("username", "")), str(form.get("password", ""))
                ok = any(a.check(name, password) for a in self.config.server.session.accounts)
            if not ok:
                await asyncio.sleep(1.0)
                raise HttpError(403, "wrong setup code" if self.new else "wrong username or password")
        return self._log_in()

    async def logout(self, request: Request) -> Response:
        request.json()
        self.logins.pop(request.cookie(COOKIE), None)
        return Response.json({})

    async def status(self, request: Request) -> Response:
        server = self.server
        session = server.sessions.session if server else None
        cfg = self.config
        return Response.json(
            {
                "running": server is not None,
                "problem": self.problem,
                "model": cfg.radio.model,
                "base_port": cfg.server.base_port,
                "radio": bool(server and getattr(server.radio, "connected", True)),
                "client": {"ip": session.client_ip, "user": session.username} if session else None,
                "transmitting": bool(server and server.sessions.ptt.keyed),
                "audio_packets": server.audio_chunks if server else 0,
                "scope_on": cfg.scope.source != "off",
                "scope_frames": server.scope_frames if server else 0,
                "transmit_on": cfg.audio.tx != "off",
                "time": time.monotonic(),
                "log": list(self.log.lines),
            }
        )

    async def scope(self, request: Request) -> Response:
        """The main receiver's row: 850 levels, 0 = strongest. Empty without a scope."""
        server = self.server
        frame = server.last_scope if server else b""
        if not frame:
            return Response(b"", type="application/octet-stream")
        at = VFO_OFFSETS.get(self.config.radio.model)
        vfo = int.from_bytes(frame[at : at + 4], "big") if at else 0
        if not 30_000 <= vfo <= 75_000_000:  # the radios' tuning range
            vfo = 0
        headers = {"X-Frame": str(server.scope_frames), "X-VFO": str(vfo)}
        return Response(bytes(scope_main_row(frame)), type="application/octet-stream", headers=headers)

    async def devices(self, request: Request) -> Response:
        def look(find) -> dict:
            try:
                return {"ok": True, "text": find()}
            except detect.DetectError as exc:
                return {"ok": False, "text": str(exc)}

        def find() -> dict:
            return {
                "cat": look(detect.find_cat_port),
                "audio": look(detect.find_audio_device),
                "pio": detect.PIO_DEVICE.exists(),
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
        return Response.json(settings.current(self.data))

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
            return self._log_in()
        return Response.json({})

    async def check_update(self, request: Request) -> Response:
        try:
            installed = COMMIT_FILE.read_text().strip()
        except OSError:
            installed = ""
        try:
            newest = await asyncio.to_thread(newest_commit)
        except (OSError, ValueError) as exc:
            raise HttpError(502, f"GitHub cannot be reached: {exc}") from None
        return Response.json(
            {"installed": installed, "newest": newest, "possible": UPDATE_REQUEST.parent.is_dir()}
        )

    async def start_update(self, request: Request) -> Response:
        request.json()
        if self.server and self.server.sessions.ptt.keyed:
            raise HttpError(409, "the radio is transmitting")
        try:
            UPDATE_REQUEST.touch()
        except OSError as exc:
            raise HttpError(500, f"cannot start the update: {exc}") from None
        log.info("update requested from the web interface")
        return Response.json({})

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
        ("GET", "/api/devices"): ("devices", False),
        ("POST", "/api/find-radio"): ("find_radio", False),
        ("GET", "/api/settings"): ("get_settings", False),
        ("POST", "/api/settings"): ("put_settings", False),
        ("GET", "/api/update"): ("check_update", False),
        ("POST", "/api/update"): ("start_update", False),
        ("POST", "/api/restart"): ("restart", False),
    }
