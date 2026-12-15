"""The web interface: wizard, login, settings file."""

import asyncio
import json
import logging
import socket
import tomllib
from pathlib import Path

import pytest

from piscu_lan import __version__, settings
from piscu_lan.cat import SimulatedRadio
from piscu_lan.client import ScuLanClient
from piscu_lan.config import ConfigError, parse
from piscu_lan.probe import probe_radio
from piscu_lan.server.udp import ScuLanServer
from piscu_lan.web.app import RecentLog, WebApp

ROOT = Path(__file__).parents[1]
WIZARD = {
    "model": "FTDX101D",
    "baudrate": 38400,
    "transmit": True,
    "scope": True,
    "username": "op",
    "password": "long enough",
}
ACCOUNT = {"account": [{"username": "op", "password": "x"}]}


def build(cfg):
    return ScuLanServer(cfg.server, SimulatedRadio(cfg.radio.model))


def free_udp_base():
    """Four free UDP ports in a row."""
    while True:
        socks = [socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(4)]
        try:
            socks[0].bind(("0.0.0.0", 0))
            base = socks[0].getsockname()[1]
            for i, s in enumerate(socks[1:], 1):
                s.bind(("0.0.0.0", base + i))
            return base
        except (OSError, OverflowError):
            continue
        finally:
            for s in socks:
                s.close()


class Browser:
    def __init__(self, port):
        self.port, self.cookie = port, ""

    async def raw(self, data):
        r, w = await asyncio.open_connection("127.0.0.1", self.port)
        w.write(data)
        answer = await r.read()
        w.close()
        head, _, body = answer.partition(b"\r\n\r\n")
        return int(head.split()[1]), head.decode(), body

    async def __call__(self, path, body=None, kind="application/json"):
        data = b"" if body is None else json.dumps(body).encode()
        method = "GET" if body is None else "POST"
        status, head, answer = await self.raw(
            f"{method} {path} HTTP/1.1\r\nHost: pi\r\nCookie: {self.cookie}\r\n"
            f"Content-Type: {kind}\r\nContent-Length: {len(data)}\r\n\r\n".encode() + data
        )
        for line in head.split("\r\n"):
            if line.startswith("Set-Cookie: "):
                assert "HttpOnly; SameSite=Strict" in line
                self.cookie = line[12:].split(";")[0]
        return status, json.loads(answer) if "application/json" in head else answer


def with_app(tmp_path, test, config):
    path = tmp_path / "piscu-lan.toml"
    path.write_text(config)

    async def main():
        found = {"port": "x", "baudrate": 38400, "id": "0761", "model": "FTDX10"}
        app = WebApp(path, build, probe=lambda: found)
        app.config = parse({"web": {"bind": "127.0.0.1"}})  # port 0: any free one
        await app.start()
        try:
            await test(app, Browser(app.port), path)
        finally:
            await app.stop()

    asyncio.run(main())


def test_wizard_from_new_to_a_working_login(tmp_path):
    base = free_udp_base()

    async def test(app, browser, path):
        assert await browser("/api/state") == (200, {"new": True, "login": False, "version": __version__})
        assert app.server is None  # no server with a factory login meanwhile
        assert (await browser("/api/settings", WIZARD))[0] == 401
        assert (await browser("/api/login", {"code": "000000"}))[0] == 403
        assert (await browser("/api/login", {"code": "123456"}))[0] == 200
        assert (await browser("/api/find-radio", {}))[1]["model"] == "FTDX10"
        # Without a login the server must not start.
        assert (await browser("/api/settings", {"model": "FTDX10"}))[0] == 400 and app.server is None
        assert await browser("/api/settings", WIZARD | {"base_port": base}) == (200, {})

        saved = tomllib.loads(path.read_text())
        assert saved["cat"] == {"poll_interval": 0.5}  # unknown to the web interface, kept
        assert "setup_code" not in saved["web"]
        assert "long enough" not in path.read_text()
        assert saved["scope"]["source"] == "acc"

        status = (await browser("/api/status"))[1]
        assert status["running"] and status["model"] == "FTDX101D" and status["client"] is None
        async with ScuLanClient("127.0.0.1", base, "op", "long enough") as c:
            assert await c.query("ID;") == "ID0681;"
            assert (await browser("/api/status"))[1]["client"]["user"] == "op"
        assert (await browser("/api/find-radio", {}))[0] == 409  # in use

        # Saving restarts the server on the same ports, also with a client connected.
        async with ScuLanClient("127.0.0.1", base, "op", "long enough") as c:
            await c.query("ID;")
            for seconds in (100, 120):
                assert (await browser("/api/settings", {"max_tx_seconds": seconds}))[0] == 200
                assert (await browser("/api/status"))[1]["problem"] == ""
        assert (await browser("/api/restart", {}))[0] == 200 and app.server is not None

        # The setup code no longer opens anything.
        other = Browser(browser.port)
        assert (await other("/api/login", {"code": "123456"}))[0] == 403
        assert (await other("/api/login", {"username": "op", "password": "long enough"}))[0] == 200
        assert (await other("/api/status"))[0] == 200
        # A new password ends other logins, not this one.
        assert (await browser("/api/settings", {"password": "another one"}))[0] == 200
        assert (await other("/api/status"))[0] == 401
        assert (await browser("/api/status"))[0] == 200
        await browser("/api/logout", {})
        assert (await browser("/api/status"))[0] == 401

    with_app(tmp_path, test, '[web]\nsetup_code = "123456"\n[cat]\npoll_interval = 0.5\n')


def test_bad_requests(tmp_path):
    async def test(app, browser, path):
        for page in ("/", "/app.js", "/app.css"):
            assert (await browser(page))[0] == 200
        assert (await browser("/../config.py"))[0] == 404
        assert (await browser("/api/login", {"code": app.code}, kind="text/plain"))[0] == 415
        assert (await browser.raw(b"nonsense\r\n\r\n"))[0] == 400
        assert (await browser.raw(b"GET / HTTP/1.1\r\nX: " + b"x" * 20000 + b"\r\n\r\n"))[0] == 431
        assert (await browser.raw(b"POST /api/login HTTP/1.1\r\nContent-Length: 99999999\r\n\r\n"))[0] == 413

    with_app(tmp_path, test, "")


def test_scope_in_the_browser(tmp_path):
    async def test(app, browser, path):
        assert (await browser("/api/scope"))[0] == 401
        await browser("/api/login", {"code": app.code})
        assert await browser("/api/scope") == (200, b"")  # no server yet
        app.server = build(parse(ACCOUNT))
        frame = bytearray(4096)
        frame[:850] = bytes(i % 256 for i in range(850))
        frame[3038:3042] = (14074000).to_bytes(4, "big")
        app.server._on_scope_frame(bytes(frame))
        assert await browser("/api/scope") == (200, bytes(frame[:850]))
        _, head, _ = await browser.raw(f"GET /api/scope HTTP/1.1\r\nCookie: {browser.cookie}\r\n\r\n".encode())
        assert "X-VFO: 14074000" in head and "X-Frame: 1" in head
        app.server._on_scope_frame(b"\xe9" * 4096)  # no believable frequency
        _, head, _ = await browser.raw(f"GET /api/scope HTTP/1.1\r\nCookie: {browser.cookie}\r\n\r\n".encode())
        assert "X-VFO: 0" in head.split("\r\n")
        app.server = None

    with_app(tmp_path, test, "")


def test_udp_port_in_use_is_shown_not_fatal(tmp_path):
    async def main(base):
        path = tmp_path / "c.toml"
        settings.save(path, {"network": {"base_port": base}} | ACCOUNT)
        app = WebApp(path, build)
        await app._start_server()
        assert "cannot start" in app.problem and app.server is None

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("0.0.0.0", 0))
        asyncio.run(main(s.getsockname()[1]))


@pytest.mark.parametrize(
    "form",
    [
        {"model": "IC-705"},
        {"port": "/dev/x\n"},
        {"baudrate": "38400"},
        {"base_port": 80},
        {"gpio": 26},
        {"gpio": True},
        {"max_tx_seconds": -1},
        {"audio_in": "a; rm"},
        {"username": "with space"},
        {"username": "x" * 33},
        {"password": "short"},
        {"password": "é" * 10},
        {"username": ["op"]},
    ],
)
def test_bad_settings_are_refused(form):
    before = json.dumps(ACCOUNT)
    with pytest.raises(ConfigError):
        settings.update(ACCOUNT, form)
    assert json.dumps(ACCOUNT) == before


def test_settings_follow_the_radio():
    data = settings.update(ACCOUNT, {"model": "FT-710"})
    assert data["scope"]["source"] == "ft4222" and data["radio"]["port"] == "auto" and data["audio"]["source"] == "alsa"
    data = settings.update(data, {"scope": False, "transmit": False})
    assert (data["scope"]["source"], data["audio"]["tx"]) == ("off", "off")
    assert settings.update(data, {"model": "FTDX10"})["scope"]["source"] == "off"


@pytest.mark.parametrize("name", ["deploy/piscu-lan.toml", "config/piscu-lan.example.toml"])
def test_config_file_round_trip(tmp_path, name):
    data = tomllib.loads((ROOT / name).read_text(encoding="utf-8"))
    data.setdefault("radio", {})["port"] = 'a"b\\c\té'
    settings.save(tmp_path / "c.toml", data)
    assert settings.load_raw(tmp_path / "c.toml") == data


def test_log_drops_repeated_warnings():
    log = logging.Logger("x")
    recent = RecentLog()
    log.addHandler(recent)
    for text in ("off", "off", "other", "off"):
        log.warning("radio: %s", text)
        log.info("fine")
    assert [line.split("  ")[-1] for line in recent.lines if "radio" in line] == ["radio: off", "radio: other", "radio: off"]
    assert sum("fine" in line for line in recent.lines) == 4


class FakeSerial:
    def __init__(self, url, baudrate, **kw):
        self.ok, self.out = baudrate == 4800, b""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def write(self, data):
        self.out = b"?;ID0761;" if self.ok else b"\xff\x00"

    def read(self, n):
        out, self.out = self.out[:4], self.out[4:]
        return out


def test_probe_finds_baud_rate_and_model():
    expected = {"port": "/dev/x", "baudrate": 4800, "id": "0761", "model": "FTDX10"}
    assert probe_radio("/dev/x", FakeSerial, wait=0.02) == expected
