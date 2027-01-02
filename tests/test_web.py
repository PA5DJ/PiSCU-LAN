"""The web interface: wizard, login, settings file."""

import asyncio
import io
import json
import logging
import os
import re
import socket
import time
import tomllib
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from piscu_lan import __version__, detect, settings
from piscu_lan.cat import SimulatedRadio
from piscu_lan.client import ScuLanClient
from piscu_lan.config import ConfigError, parse
from piscu_lan.network import Network
from piscu_lan.probe import probe_radio
from piscu_lan.server.udp import ScuLanServer
from piscu_lan.web import app as web_app
from piscu_lan.web.app import RecentLog, WebApp, commit_of

from test_network import CLUB, FIXED, HOME, WIRED, FakeNmcli

ROOT = Path(__file__).parents[1]
WIZARD = {
    "model": "FTDX101D",
    "baudrate": 38400,
    "transmit": True,
    "scope": True,
    "username": "oper",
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


def with_app(tmp_path, test, config, features=True):
    """``features``: FT8 / FT4 and the logbook are on; None is a Pi that has no file about them yet."""
    if features is not None:
        (tmp_path / "features.json").write_text(json.dumps({"radio": features, "digi": features, "logbook": features}))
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
        assert await browser("/api/state") == (200, {"new": True, "login": False, "version": __version__, "update": False, "hotspot": False, "setup": "code"})
        assert app.server is None  # no server with a factory login meanwhile
        assert (await browser("/api/settings", WIZARD))[0] == 401
        assert (await browser("/api/login", {"code": "000000"}))[0] == 403
        assert (await browser("/api/login", {"code": "123456"}))[0] == 200
        assert (await browser("/api/find-radio", {}))[1]["model"] == "FTDX10"
        found = (await browser("/api/devices"))[1]
        assert found["scope"]["method"] in ("pio", "pcm") and len(found["wiring"]) == 4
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
        assert isinstance(status["addresses"], list)
        async with ScuLanClient("127.0.0.1", base, "oper", "long enough") as c:
            assert await c.query("ID;") == "ID0681;"
            assert (await browser("/api/status"))[1]["client"]["user"] == "oper"
        assert (await browser("/api/find-radio", {}))[0] == 409  # in use

        # Saving restarts the server on the same ports, also with a client connected.
        async with ScuLanClient("127.0.0.1", base, "oper", "long enough") as c:
            await c.query("ID;")
            for seconds in (100, 120):
                assert (await browser("/api/settings", {"max_tx_seconds": seconds}))[0] == 200
                assert (await browser("/api/status"))[1]["problem"] == ""
        assert (await browser("/api/restart", {}))[0] == 200 and app.server is not None

        # The setup code no longer opens anything.
        other = Browser(browser.port)
        assert (await other("/api/login", {"code": "123456"}))[0] == 403
        assert (await other("/api/login", {"username": "oper", "password": "long enough"}))[0] == 200
        assert (await other("/api/status"))[0] == 200
        # A new password ends other logins, not this one.
        assert (await browser("/api/settings", {"password": "another one"}))[0] == 200
        assert (await other("/api/status"))[0] == 401
        assert (await browser("/api/status"))[0] == 200
        await browser("/api/logout", {})
        assert (await browser("/api/status"))[0] == 401

    with_app(tmp_path, test, '[web]\nsetup_code = "123456"\n[cat]\npoll_interval = 0.5\n')


def test_a_login_lasts_over_a_restart(tmp_path):
    seen = {}

    async def first(app, browser, path):
        await browser("/api/login", {"code": app.code})
        assert (await browser("/api/status"))[0] == 200
        seen["cookie"] = browser.cookie
        logins = path.parent / web_app.LOGINS_FILE
        # Only this program reads the file, and it holds no cookie, only its hash.
        if os.name == "posix":
            assert logins.stat().st_mode & 0o777 == 0o600
        assert browser.cookie.split("=", 1)[1] not in logins.read_text()

    async def again(app, browser, path):
        browser.cookie = seen["cookie"]
        assert (await browser("/api/status"))[0] == 200  # the same login, after the restart
        await browser("/api/logout", {})
        browser.cookie = seen["cookie"]
        assert (await browser("/api/status"))[0] == 401

    with_app(tmp_path, first, '[web]\nsetup_code = "123456"\n')
    with_app(tmp_path, again, '[web]\nsetup_code = "123456"\n')


def test_logins_that_ended_or_cannot_be_read_are_left_out(tmp_path):
    (tmp_path / "piscu-lan.toml").write_text("")
    (tmp_path / web_app.LOGINS_FILE).write_text(json.dumps({"a": [time.time() - 1, "old"], "b": [time.time() + 60, "new"]}))
    app = WebApp(tmp_path / "piscu-lan.toml", build)
    assert list(app.logins) == ["b"]
    (tmp_path / web_app.LOGINS_FILE).write_text("not json")
    assert WebApp(tmp_path / "piscu-lan.toml", build).logins == {}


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
        assert "X-Low" not in head  # no range in the frame
        frame[0x0BD6] = 0x04  # 20 kHz CENTER around 14.074 MHz
        frame[0x0BE2:0x0BE6] = (14074000).to_bytes(4, "big")
        app.server._on_scope_frame(bytes(frame))
        status, head, body = await browser.raw(f"GET /api/scope HTTP/1.1\r\nCookie: {browser.cookie}\r\n\r\n".encode())
        assert body == bytes(frame[29:821])
        assert "X-Low: 14064000" in head and "X-High: 14084000" in head and "X-Mode: CENTER" in head
        before = app.config
        app.config = replace(before, radio=replace(before.radio, model="FTDX101MP"))
        assert await browser("/api/scope") == (200, bytes(frame[:850]))  # its range sits elsewhere
        real = (Path(__file__).parent / "data" / "ftdx101-frame.bin").read_bytes()
        app.server._on_scope_frame(real)  # MAIN, and SUB while the keys work on that
        assert await browser("/api/scope") == (200, real[29:821])
        app.rig.state.feed("VS1;")
        _, head, _ = await browser.raw(f"GET /api/scope HTTP/1.1\r\nCookie: {browser.cookie}\r\n\r\n".encode())
        assert await browser("/api/scope") == (200, real[879:1671])
        assert "X-VFO: 14075960" in head and "X-Low: 13975960" in head
        app.config = before
        app.server._on_scope_frame(b"\xe9" * 4096)  # no believable frequency
        _, head, _ = await browser.raw(f"GET /api/scope HTTP/1.1\r\nCookie: {browser.cookie}\r\n\r\n".encode())
        assert "X-VFO: 0" in head.split("\r\n")
        app.server = None

    with_app(tmp_path, test, "")


def test_setup_without_a_code(tmp_path, monkeypatch):
    base = free_udp_base()

    async def test(app, browser, path):
        app.config = parse(app.data)
        # Seconds since the Pi started; only for this module, asyncio needs the real clock.
        monkeypatch.setattr(web_app, "time", SimpleNamespace(monotonic=lambda: 1801.0, time=time.time))
        assert (await browser("/api/state"))[1]["setup"] == "closed"
        assert (await browser("/api/login", {}))[0] == 403
        assert (await browser("/api/login", {"code": app.code}))[0] == 403
        monkeypatch.setattr(web_app, "time", SimpleNamespace(monotonic=lambda: 60.0, time=time.time))
        assert (await browser("/api/state"))[1]["setup"] == "open"
        assert (await browser("/api/login", {}))[0] == 200
        assert (await browser("/api/settings", WIZARD | {"base_port": base}))[0] == 200
        assert "setup_minutes" not in path.read_text()
        # Once there is a login, only that works.
        other = Browser(browser.port)
        assert "setup" not in (await other("/api/state"))[1]
        assert (await other("/api/login", {}))[0] == 403

    with_app(tmp_path, test, "[web]\nsetup_minutes = 30\n")


def test_users(tmp_path):
    base = free_udp_base()

    async def test(app, browser, path):
        assert (await browser("/api/users"))[0] == 401
        await browser("/api/login", {"code": app.code})
        # The wizard comes first: it also makes the setup code useless.
        assert (await browser("/api/users/add", {"username": "guest", "password": "0123456789"}))[0] == 409
        await browser("/api/settings", WIZARD | {"base_port": base})
        guest = {"username": "guest", "password": "guest's password"}
        assert await browser("/api/users/add", guest) == (200, {})
        assert await browser("/api/users") == (200, {"users": ["oper", "guest"], "you": "oper"})
        for wrong in (guest, {"username": "abc", "password": "0123456789"}, {"username": "other"}, {}):
            assert (await browser("/api/users/add", wrong))[0] == 400
        assert "guest's password" not in path.read_text()

        # A new user can connect at once; adding one leaves a connection alone.
        async with ScuLanClient("127.0.0.1", base, "guest", "guest's password") as c:
            server = app.server
            await browser("/api/users/add", {"username": "third", "password": "0123456789"})
            assert app.server is server and await c.query("ID;") == "ID0681;"
            assert (await browser("/api/status"))[1]["client"]["user"] == "guest"
            # Removing the one that is connected ends the connection.
            assert (await browser("/api/users/remove", {"username": "guest"}))[0] == 200
            assert app.server is not server and (await browser("/api/status"))[1]["client"] is None

        other = Browser(browser.port)
        assert (await other("/api/login", guest))[0] == 403
        await other("/api/login", {"username": "third", "password": "0123456789"})
        # A new password: other logins of that user end, the one that changed it stays.
        second = Browser(browser.port)
        await second("/api/login", {"username": "third", "password": "0123456789"})
        assert (await other("/api/users/password", {"username": "third", "password": "9876543210"}))[0] == 200
        assert [(await b("/api/users"))[0] for b in (browser, other, second)] == [200, 200, 401]

        assert (await browser("/api/users/remove", {"username": "third"}))[0] == 200
        assert (await other("/api/users"))[0] == 401
        status, answer = await browser("/api/users/remove", {"username": "oper"})
        assert status == 400 and "last user" in answer["error"]
        assert (await browser("/api/users/remove", {"username": "nobody"}))[0] == 400

    with_app(tmp_path, test, "")


def test_network_page(tmp_path, monkeypatch):
    monkeypatch.setattr(Network, "available", staticmethod(lambda: True))

    async def test(app, browser, path):
        app.network = Network(FakeNmcli())
        for page in ("/api/network", "/api/wifi/scan", "/api/network/confirm"):
            assert (await browser(page))[0] == 401
        await browser("/api/login", {"code": app.code})
        status, net = await browser("/api/network")
        assert status == 200 and net["wired"]["uuid"] == WIRED and net["hostname"] and net["confirm"] == 0
        assert (await browser("/api/wifi/scan"))[1]["networks"][0]["ssid"] == "Open:one"

        status, answer = await browser("/api/network/ip", {"uuid": WIRED, "method": "manual", "address": "x"})
        assert status == 400 and "not valid" in answer["error"]
        assert (await browser("/api/network/keep", {}))[0] == 400  # nothing to confirm
        assert await browser("/api/network/ip", {"uuid": WIRED, **FIXED}) == (200, {"confirm": 180})
        assert not any("modify" in c for c in app.network.run.calls)  # the answer goes first
        await app._applying
        assert any("modify" in c for c in app.network.run.calls)
        assert (await browser("/api/network/confirm"))[1]["confirm"] > 170
        assert await browser("/api/network/keep", {}) == (200, {})
        assert await browser("/api/network/confirm") == (200, {"confirm": 0})

        assert await browser("/api/wifi/order", {"uuids": [HOME, CLUB]}) == (200, {})
        assert (await browser("/api/wifi/order", {"uuids": "x"}))[0] == 400
        assert (await browser("/api/wifi/forget", {"uuid": WIRED}))[0] == 400
        assert (await browser("/api/wifi/add", {"ssid": "New", "password": "12345678", "method": "auto"}))[0] == 200
        assert (await browser("/api/wifi/country", {"country": "../x"}))[0] == 400

    with_app(tmp_path, test, "")


def test_each_udp_port_can_be_chosen(tmp_path):
    base = free_udp_base()
    ports = {"base_port": base + 2, "cat_port": base, "audio_port": base + 3, "scope_port": base + 1}

    async def test(app, browser, path):
        await browser("/api/login", {"code": "123456"})
        assert await browser("/api/settings", WIZARD | ports) == (200, {})
        assert ports.items() <= (await browser("/api/settings"))[1].items()
        by_channel = {channel: ports[key] for key, channel in settings.UDP_PORTS.items()}
        assert app.server.ports == by_channel
        async with ScuLanClient("127.0.0.1", username="oper", password="long enough", ports=by_channel) as c:
            assert await c.query("ID;") == "ID0681;"

    with_app(tmp_path, test, '[web]\nsetup_code = "123456"\n')


def test_udp_ports_follow_the_control_port_until_they_are_chosen():
    data = settings.update(ACCOUNT, {"base_port": 49990})
    assert [settings.current(data)[key] for key in settings.UDP_PORTS] == [49990, 49991, 49992, 49993]
    data = settings.update(data, {"scope_port": 50005})
    assert [settings.current(data)[key] for key in settings.UDP_PORTS] == [49990, 49991, 49992, 50005]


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
        {"baudrate": 115200},
        {"base_port": 80},
        {"cat_port": 50000},  # the control port already
        {"scope_port": "50003"},
        {"audio_port": 65536},
        {"max_tx_seconds": -1},
        {"username": "with space"},
        {"username": "x" * 33},
        {"username": "abc"},
        {"password": "nine char"},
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
    deaf = 0  # how many requests after opening the port get lost

    def __init__(self, url, baudrate, **kw):
        self.ok, self.out, self.lost = baudrate == 4800, b"\x00old", 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def reset_input_buffer(self):
        self.out = b""

    def write(self, data):
        self.lost += 1
        if self.lost > self.deaf:
            self.out = b"?;ID0761;" if self.ok else b"\xff\x00"

    def read(self, n):
        out, self.out = self.out[:4], self.out[4:]
        return out


def test_probe_finds_baud_rate_and_model():
    expected = {"port": "/dev/x", "baudrate": 4800, "id": "0761", "model": "FTDX10"}
    assert probe_radio("/dev/x", FakeSerial, wait=0.04, first_wait=0.04, settle=0) == expected


class Ftdx10Serial(FakeSerial):
    """As an FTDX10 on 38400: an empty command gives "?;", and the rest of that write is dropped."""

    def __init__(self, url, baudrate, **kw):
        super().__init__(url, baudrate)
        self.ok, self.out = baudrate == 38400, b""

    def write(self, data):
        if not self.ok:
            self.out += b"\xde{"
        elif data.startswith(b";"):
            self.out += b"?;"
        elif data == b"ID;":
            self.out += b"ID0761;"


def test_probe_asks_only_id_which_the_radio_answers():
    found = probe_radio("/dev/ttyUSB0", Ftdx10Serial, wait=0.04, first_wait=0.2, settle=0)
    assert found == {"port": "/dev/ttyUSB0", "baudrate": 38400, "id": "0761", "model": "FTDX10"}


def test_probe_asks_again_when_the_first_question_is_lost(monkeypatch):
    monkeypatch.setattr(FakeSerial, "deaf", 1)
    assert probe_radio("/dev/x", FakeSerial, wait=0.2, first_wait=0.04, ask_every=0.05, settle=0)["model"] == "FTDX10"
    monkeypatch.setattr(FakeSerial, "deaf", 99)
    with pytest.raises(OSError, match="CAT RATE") as error:
        probe_radio("/dev/x", FakeSerial, wait=0.04, first_wait=0.04, ask_every=0.05, settle=0)
    # It says what came in, at which rate.
    assert "38400: nothing; 4800: nothing" in str(error.value)


def test_update_progress_outlives_the_login_and_old_files(tmp_path, monkeypatch):
    request, progress = tmp_path / "update", tmp_path / "progress"
    monkeypatch.setattr(web_app, "UPDATE_REQUEST", request)
    monkeypatch.setattr(web_app, "UPDATE_PROGRESS", progress)

    async def test(app, browser, path):
        async def state():  # no login needed
            status, answer = await browser("/api/update/progress")
            assert status == 200
            return answer["percent"], answer["step"], answer["failed"]

        assert await state() == (100, "", False)  # no update
        progress.write_text("failed\n")
        os.utime(progress, (1000, 1000))
        assert (await browser("/api/update", {}))[0] == 401
        await browser("/api/login", {"code": "123456"})
        assert (await browser("/api/update", {}))[0] == 200 and request.exists()
        assert await state() == (0, "", False)  # the file is about an earlier update
        progress.write_text("35 Download from GitHub\n")
        assert await state() == (35, "Download from GitHub", False)
        app._update_asked = 0.0  # as after the restart
        assert await state() == (35, "Download from GitHub", False)
        progress.write_text("")  # just being written
        assert await state() == (1, "", False)
        progress.write_text("failed\n")
        assert await state() == (0, "", True)
        progress.unlink()
        app._update_asked = 1000.0  # systemd never started it
        assert await state() == (0, "", True)

    with_app(tmp_path, test, '[web]\nsetup_code = "123456"\n')


def test_reset_to_defaults_starts_the_wizard_again(tmp_path):
    base = free_udp_base()

    async def test(app, browser, path):
        assert (await browser("/api/login", {"code": "123456"}))[0] == 200
        assert (await browser("/api/settings", WIZARD | {"base_port": base, "max_tx_seconds": 60}))[0] == 200
        other = Browser(browser.port)
        assert (await other("/api/login", {"username": "oper", "password": "long enough"}))[0] == 200
        assert app.server is not None

        assert (await browser("/api/reset", {}))[0] == 400  # not without confirming
        assert (await other("/api/status"))[0] == 200
        status, answer = await browser("/api/reset", {"confirm": True})
        assert status == 200 and re.fullmatch(r"\d{6}", answer["code"])

        saved = tomllib.loads(path.read_text())
        assert "account" not in saved and "network" not in saved and "cat" not in saved
        assert saved["web"] == {"port": 80, "setup_code": answer["code"]}
        assert {k: saved[k] for k in settings.DEFAULTS} == settings.DEFAULTS
        assert app.server is None  # the radio is free, nobody can connect
        # This browser goes on with the wizard; every other login has ended.
        assert await browser("/api/state") == (200, {"new": True, "login": True, "version": __version__, "update": False, "hotspot": False, "radio": False, "digi": False, "logbook": False,
                                                   "plugins": [], "setup": "code"})
        assert (await other("/api/status"))[0] == 401
        assert (await other("/api/login", {"username": "oper", "password": "long enough"}))[0] == 403
        assert (await Browser(browser.port)("/api/login", {"code": answer["code"]}))[0] == 200

        assert (await browser("/api/settings", WIZARD | {"base_port": base}))[0] == 200
        assert app.server is not None and "setup_code" not in tomllib.loads(path.read_text())["web"]

    with_app(tmp_path, test, '[web]\nport = 80\nsetup_code = "123456"\n[cat]\npoll_interval = 0.5\n')


def test_defaults_are_the_installers():
    installed = tomllib.loads((ROOT / "deploy/piscu-lan.toml").read_text("utf-8"))
    assert {k: v for k, v in installed.items() if k != "web"} == settings.DEFAULTS
    assert settings.reset({"web": {"port": 8080, "setup_minutes": 30}}, "000001")["web"] == {"port": 8080, "setup_code": "000001"}


def test_pi5_wiring_and_bluetooth_only_when_there(tmp_path, monkeypatch):
    monkeypatch.setattr(detect, "pi_model", lambda: "Raspberry Pi 5 Model B Rev 1.0")

    async def test(app, browser, path):
        assert (await browser("/api/login", {"code": "123456"}))[0] == 200
        found = (await browser("/api/devices"))[1]
        assert found["board_method"] == "pio" and "wirings" not in found
        assert ["Clock", "pin 5", "pin 12 (GPIO 18)"] in found["wiring"]
        for there in (False, True):
            monkeypatch.setattr(detect, "has_bluetooth", lambda: there)
            assert (await browser("/api/settings"))[1]["has_bluetooth"] is there
        # Saving drops the wiring settings of an older version.
        assert (await browser("/api/settings", WIZARD))[0] == 200
        assert "pins" not in tomllib.loads(path.read_text())["scope"]

    toml = '[web]\nsetup_code = "123456"\n[network]\nbase_port = %d\n[scope]\nsource = "acc"\npins = "pi5"\ngpio = 23\n'
    with_app(tmp_path, test, toml % free_udp_base())


def test_wiring_follows_the_pi(tmp_path, monkeypatch):
    monkeypatch.setattr(detect, "pi_model", lambda: "Raspberry Pi 4 Model B Rev 1.1")

    async def test(app, browser, path):
        assert (await browser("/api/login", {"code": "123456"}))[0] == 200
        found = (await browser("/api/devices"))[1]
        assert found["board"].startswith("Raspberry Pi 4") and found["scope"]["method"] == found["board_method"] == "pcm"
        assert ["Clock", "pin 5", "pin 12 (GPIO 18)"] in found["wiring"]

    with_app(tmp_path, test, '[web]\nsetup_code = "123456"\n')


def test_the_page_can_be_an_app_with_its_own_icon(tmp_path):
    async def test(app, browser, path):
        page = (await browser("/"))[1].decode()
        for link in ("icon.svg", "icons/icon-full.png", "app.webmanifest"):
            assert f'href="{link}"' in page
        assert (await browser("/icon.svg"))[1].startswith(b"<svg")
        status, head, body = await browser.raw(b"GET /app.webmanifest HTTP/1.1\r\nHost: pi\r\n\r\n")  # a browser asks for it without a login
        assert status == 200 and "application/manifest+json" in head
        for icon in json.loads(body)["icons"]:
            status, png = await browser("/" + icon["src"])
            assert status == 200 and png.startswith(b"\x89PNG\r\n\x1a\n")
            assert "x".join(str(int.from_bytes(png[at : at + 4], "big")) for at in (16, 20)) == icon["sizes"]

    with_app(tmp_path, test, "")


def test_page_knows_every_step_of_the_installer():
    steps = re.findall(r'^ +step (\d+) "(.+)"$', (ROOT / "deploy/install.sh").read_text("utf-8"), re.M)
    percents = [int(n) for n, _ in steps]
    assert percents == sorted(percents) and percents[-1] == 100
    script = (ROOT / "src/piscu_lan/web/static/app.js").read_text("utf-8")
    known = script.partition("UPDATE_STEPS = {")[2].partition("}")[0]
    assert all(name in known for _, name in steps[:-1])


def test_newest_version_comes_from_gits_list_of_branches():
    a, b, c = "a" * 40, "b" * 40, "c" * 40
    refs = (
        f"001e# service=git-upload-pack\n0000015{a} HEAD\0multi_ack symref=HEAD:refs/heads/main agent=git\n"
        f"003d{b} refs/heads/main\n0041{c} refs/heads/main-old\n0000"
    ).encode()
    assert commit_of(refs) == b
    assert commit_of(refs, "main-old") == c
    with pytest.raises(ValueError):
        commit_of(refs, "main.old")  # a dot is a dot
    with pytest.raises(ValueError):
        commit_of(b"<html>no</html>")


def test_a_pi_follows_its_branch_until_it_is_gone(monkeypatch, tmp_path):
    a, b = "a" * 40, "b" * 40
    refs = f"003d{a} refs/heads/main\n0044{b} refs/heads/rig-control\n0000".encode()

    class Answer(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(web_app.urllib.request, "urlopen", lambda *a, **k: Answer(refs))
    branch = tmp_path / "BRANCH"
    monkeypatch.setattr(web_app, "BRANCH_FILE", branch)
    assert web_app.followed_branch() == "main" and web_app.newest_commit() == a  # no file: main
    branch.write_text("rig-control\n")
    assert web_app.followed_branch() == "rig-control" and web_app.newest_commit() == b
    branch.write_text("merged-and-gone\n")
    assert web_app.newest_commit() == a  # back to main, as the installer does
    branch.write_text("../../etc;x\n")
    assert web_app.followed_branch() == "main"


def test_changes_come_newest_first_with_only_their_first_line(monkeypatch):
    asked = []

    def fetch(url, limit=0):
        asked.append(url)
        commit = lambda text, day: {"commit": {"message": text, "author": {"date": f"2026-12-{day}T20:28:47Z"}}}
        return json.dumps({
            "total_commits": 5,
            "commits": [commit("HAT: J2 further out\n\nWhy it moved.", 18), commit("", 18), commit("Version 0.2.3", 19)],
        }).encode()

    monkeypatch.setattr(web_app, "_fetch", fetch)
    assert web_app.changes_between("a" * 40, "b" * 40) == {
        "commits": [{"title": "Version 0.2.3", "date": "2026-12-19"}, {"title": "HAT: J2 further out", "date": "2026-12-18"}],
        "more": 2,
    }
    assert asked == [f"https://api.github.com/repos/PA5DJ/PiSCU-LAN/compare/{'a' * 40}...{'b' * 40}"]


def test_the_menu_says_when_an_update_waits(tmp_path, monkeypatch):
    commit_file = tmp_path / "COMMIT"
    commit_file.write_text("a" * 40 + "\n")
    monkeypatch.setattr(web_app, "COMMIT_FILE", commit_file)
    newest, asked = ["b" * 40], []
    monkeypatch.setattr(web_app, "newest_commit", lambda: asked.append(1) or newest[0])

    async def test(app, browser, path):
        for _ in range(100):  # the first check runs at the start
            if app.newest:
                break
            await asyncio.sleep(0.01)
        assert asked == [1]
        assert (await browser("/api/state"))[1]["update"] is False  # not logged in: says nothing
        await browser("/api/login", {"code": "123456"})
        assert (await browser("/api/state"))[1]["update"] is True
        newest[0] = "a" * 40  # installed meanwhile; the update page asks again
        await browser("/api/update")
        assert (await browser("/api/state"))[1]["update"] is False
        commit_file.unlink()  # a copy from a checkout cannot update itself
        newest[0] = "c" * 40
        await browser("/api/update")
        assert (await browser("/api/state"))[1]["update"] is False

    with_app(tmp_path, test, '[web]\nsetup_code = "123456"\n')


def test_update_check_waits_less_after_a_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(web_app, "COMMIT_FILE", tmp_path / "COMMIT")
    (tmp_path / "COMMIT").write_text("a" * 40)
    waits = []

    def offline():
        raise OSError("no internet")

    async def sleep(seconds):
        waits.append(seconds)
        raise asyncio.CancelledError

    monkeypatch.setattr(web_app, "newest_commit", offline)
    (tmp_path / "piscu-lan.toml").write_text("")
    app = WebApp(tmp_path / "piscu-lan.toml", build)
    monkeypatch.setattr(web_app.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(app._watch_updates())
    assert waits == [web_app.UPDATE_CHECK_RETRY] and app.newest == ""


def test_update_page_tells_what_the_update_brings(tmp_path, monkeypatch):
    installed, newest = "a" * 40, "b" * 40
    commit_file = tmp_path / "COMMIT"
    monkeypatch.setattr(web_app, "COMMIT_FILE", commit_file)
    monkeypatch.setattr(web_app, "UPDATE_REQUEST", tmp_path / "update")
    monkeypatch.setattr(web_app, "newest_commit", lambda: newest)
    monkeypatch.setattr(web_app, "version_at", lambda commit: "9.9.9")
    changes = {"commits": [{"title": "Version 9.9.9", "date": "2026-12-20"}], "more": 0}
    monkeypatch.setattr(web_app, "changes_between", lambda a, b: changes)

    async def test(app, browser, path):
        await browser("/api/login", {"code": "123456"})
        commit_file.write_text(installed + "\n")
        status, u = await browser("/api/update")
        assert status == 200
        assert (u["version"], u["newest_version"], u["changes"]) == (__version__, "9.9.9", changes)
        assert u["changes_url"] == "https://github.com/PA5DJ/PiSCU-LAN/compare/aaaaaaaaaaaa...bbbbbbbbbbbb"

        def no_github(*args):
            raise OSError("rate limit exceeded")

        # Without the list or the version the update itself can still go ahead.
        monkeypatch.setattr(web_app, "changes_between", no_github)
        monkeypatch.setattr(web_app, "version_at", no_github)
        status, u = await browser("/api/update")
        assert status == 200 and u["changes"] is None and u["newest_version"] == "" and u["changes_url"]
        # A copy from a checkout does not know its commit: no list, no link.
        commit_file.write_text("checkout\n")
        status, u = await browser("/api/update")
        assert u["changes"] is None and u["changes_url"] == ""
        # Up to date: nothing to ask GitHub.
        commit_file.write_text(newest + "\n")
        status, u = await browser("/api/update")
        assert u["installed"] == u["newest"] and u["changes"] is None

    with_app(tmp_path, test, '[web]\nsetup_code = "123456"\n')


def test_shutting_down_and_restarting(tmp_path, monkeypatch):
    from piscu_lan import power

    request, updating = tmp_path / "power", []
    monkeypatch.setattr(power, "REQUEST", request)
    monkeypatch.setattr(power.request, "__defaults__", (lambda: bool(updating),))

    async def test(app, browser, path):
        assert (await browser("/api/power", {"do": "off"}))[0] == 401
        assert (await browser("/api/login", {"code": "123456"}))[0] == 200
        for wrong in ({}, {"do": "halt"}, {"do": ["off"]}):
            assert (await browser("/api/power", wrong))[0] == 409
        updating.append(1)
        status, answer = await browser("/api/power", {"do": "off"})
        assert status == 409 and "update" in answer["error"]
        updating.clear()
        server, app.server = app.server, SimpleNamespace(sessions=SimpleNamespace(ptt=SimpleNamespace(keyed=True)))
        status, answer = await browser("/api/power", {"do": "off"})
        app.server = server
        assert status == 409 and "transmitting" in answer["error"] and not request.exists()
        for way in ("off", "restart"):
            assert (await browser("/api/power", {"do": way}))[0] == 200
            assert request.read_text() == way + "\n"

    with_app(tmp_path, test, '[web]\nsetup_code = "123456"\n[network]\nbase_port = %d\n' % free_udp_base())


def test_the_units_of_shutting_down():
    deploy = ROOT / "deploy"
    service, path = ((deploy / f"piscu-lan-power.{x}").read_text("utf-8") for x in ("service", "path"))
    assert "PathExists=/run/piscu-lan/power\n" in path and service.index("rm -f /run/piscu-lan/power;") < service.index("poweroff") and "reboot" in service
    install = (deploy / "install.sh").read_text("utf-8")
    assert install.count("piscu-lan-power.path") == 2 and "hotspot,power}" in install


def test_ssh_is_switched_through_a_request_file(tmp_path, monkeypatch):
    from piscu_lan import ssh

    request = tmp_path / "ssh"
    monkeypatch.setattr(ssh, "REQUEST", request)
    monkeypatch.setattr(ssh.request, "__defaults__", (request,))
    monkeypatch.setattr(ssh, "state", lambda: {"on": request.exists(), "user": "pi", "user_exists": False, "password": "pisculan"})

    async def test(app, browser, path):
        assert (await browser("/api/login", {"code": "123456"}))[0] == 200
        assert (await browser("/api/ssh"))[1]["on"] is False
        assert (await browser("/api/ssh", {"on": "yes"}))[0] == 400
        assert (await browser("/api/ssh", {"on": True}))[0] == 200
        assert request.read_text() == "on"
        assert (await browser("/api/ssh", {"on": False}))[0] == 200
        assert request.read_text() == "off"

    with_app(tmp_path, test, '[web]\nsetup_code = "123456"\n[network]\nbase_port = %d\n' % free_udp_base())


def test_ssh_state_without_systemd():
    from piscu_lan import ssh

    assert ssh.state(lambda: True, lambda: False) == {"on": True, "user": "pi", "user_exists": False, "password": "pisculan"}


def test_ssh_state_works_anywhere():
    from piscu_lan import ssh

    assert set(ssh.state()) == {"on", "user", "user_exists", "password"}
