"""The plugins: switched on in the web interface, kept running, and what they know of the radio."""

import asyncio
import json
import os
from dataclasses import replace

import pytest

from piscu_lan.config import parse
from piscu_lan.plugins import KINDS, PluginError, Plugins, manager
from piscu_lan.plugins.base import Plugin
from piscu_lan.web import rig as web_rig

from fake_switch import FakeMeister
from test_web import ACCOUNT, build, free_udp_base, with_app
from test_websocket import Client


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(manager, "RETRY", 0.01)
    monkeypatch.setattr(manager, "FOLLOW", 0.02)
    monkeypatch.setattr(manager, "FOLLOW_AGAIN", 0.05)


async def until(test):
    for _ in range(300):
        if test():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("not seen")


class Radio:
    """What the plugins know of the radio."""

    def __init__(self):
        self.hz, self.why, self.sweep = None, "", []

    def frequency(self):
        return self.sweep.pop() if self.sweep else self.hz

    async def on_air(self):
        await asyncio.sleep(0)
        return self.why


class Broken(Plugin):
    """Loses its connection each time, or has a mistake in it; and then does not answer."""

    key, title, runs = "broken", "Broken", 0

    async def run(self):
        Broken.runs += 1
        self.antennas = {1: "One", 2: "Two"}
        self.selected, self.connected = {1: 1, 2: 0}, True
        if Broken.runs == 1:
            raise ValueError("a mistake")
        if Broken.runs == 2:
            raise ConnectionError("gone")
        if Broken.runs > 3:
            await asyncio.Event().wait()

    def look(self, hz):
        self.says = f"The radio is on {hz}."
        return 2 if hz else None

    async def do(self, wish):
        await asyncio.Event().wait()


OFF = {"on": False, "port": 2, "host": "", "tcp": 9007}


def with_plugins(tmp_path, test, kinds=KINDS):
    async def main():
        radio = Radio()
        plugins = Plugins(tmp_path / "plugins.json", kinds, radio.on_air, radio.frequency)
        plugins.radio = radio
        plugins.start()
        try:
            await test(plugins)
        finally:
            await plugins.stop()
        assert plugins._following is None and not plugins._tasks and not plugins.switching

    asyncio.run(main())


def test_on_off_and_kept_over_a_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(Broken, "runs", 9)
    on = OFF | {"on": True, "host": "10.0.0.8"}

    async def switch_on(plugins):
        assert plugins.running == {} and plugins.known()[0]["status"] is None and plugins._following is None
        await plugins.change("broken", on)
        await until(lambda: plugins.running["broken"].connected)

    async def still_on(plugins):
        await until(lambda: plugins.running["broken"].connected)
        assert plugins.running["broken"].port == 2
        await plugins.change("broken", on | {"on": False})
        assert plugins.running == {} and plugins._following is None

    async def still_off(plugins):
        assert plugins.running == {} and plugins.known()[0]["host"] == "10.0.0.8"
        await plugins.forget()
        assert not (tmp_path / "plugins.json").exists()

    for test in (switch_on, still_on, still_off):
        with_plugins(tmp_path, test, {"broken": Broken})


@pytest.mark.skipif(os.name == "nt", reason="file modes")
def test_the_settings_are_private(tmp_path):
    with_plugins(tmp_path, lambda plugins: plugins.change("meister", OFF))
    assert (tmp_path / "plugins.json").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("text", ["", "[]", '{"meister": 1}', '{"meister": {"on": true}}', '{"other": {"on": true, "port": 1}}'])
def test_settings_that_cannot_be_read_are_all_off(tmp_path, text):
    (tmp_path / "plugins.json").write_text(text)

    async def test(plugins):
        assert plugins.running == {}

    with_plugins(tmp_path, test)


@pytest.mark.parametrize("key, wrong", [("nothing", {}), (None, {}), (["meister"], {}), ("meister", {"on": 1}), ("meister", {"port": 3}),
                                        ("meister", {"port": True}), ("meister", {"port": "1"}), ("meister", {"port": [1]})])
def test_wrong_settings_are_refused(tmp_path, key, wrong):
    async def test(plugins):
        with pytest.raises(PluginError):
            await plugins.change(key, OFF | wrong)
        assert not (tmp_path / "plugins.json").exists()

    with_plugins(tmp_path, test)


def test_a_plugin_that_fails_starts_again(tmp_path, monkeypatch):
    monkeypatch.setattr(manager, "SELECT_TIMEOUT", 0.05)
    monkeypatch.setattr(Broken, "runs", 0)

    async def test(plugins):
        plugins.radio.hz = 14_074_000
        await plugins.change("broken", OFF | {"on": True, "port": 1, "host": "x"})
        await until(lambda: Broken.runs == 4 and "does not answer" in plugins.running["broken"].status)
        await until(lambda: not plugins.switching)

    with_plugins(tmp_path, test, {"broken": Broken})


def test_following_goes_on_after_a_mistake(tmp_path, monkeypatch):
    monkeypatch.setattr(Broken, "runs", 9)

    async def test(plugins):
        plugins._frequency = lambda: 1 / 0
        await plugins.change("broken", OFF | {"on": True, "host": "x"})
        await asyncio.sleep(0.1)
        plugins._frequency = lambda: 14_074_000
        await until(lambda: "14074000" in plugins.running["broken"].status)

    with_plugins(tmp_path, test, {"broken": Broken})


def test_from_the_radio_to_the_switch(tmp_path, monkeypatch):
    """With a simulated radio, and no page open on Rig control."""
    monkeypatch.setattr(web_rig, "ON_AIR_WAIT", 0.2)

    async def test(app, browser, path):
        am = await FakeMeister().start()
        form = {"plugin": "meister", "on": True, "port": 1, "host": "127.0.0.1", "tcp": am.port, "password": ""}
        for request in (("/api/plugins",), ("/api/plugins", form)):
            assert (await browser(*request))[0] == 401
        await browser("/api/login", {"code": app.code})
        assert (await browser("/api/plugins", form | {"port": 5}))[0] == 400
        status, answer = await browser("/api/plugins", form)
        assert status == 200 and answer["plugins"][4]["on"] and "password" not in answer["plugins"][4]
        plugin = app.plugins.running["meister"]
        await until(lambda: "Waiting for the frequency" in plugin.status)  # PiSCU-LAN itself does not run yet

        config = parse(ACCOUNT | {"radio": {"port": "simulate", "model": "FTDX10"}, "network": {"base_port": free_udp_base()}})
        app.server = server = build(config)
        radio = server.radio
        await server.start()
        try:
            await until(lambda: am.selected[1] == 2)  # 14.074
            radio.vfo = 1  # B, on 7.074
            await until(lambda: am.selected[1] == 1)
            radio.registers["ST;"] = "ST1;"  # split: transmits on A
            await until(lambda: am.selected[1] == 2)
            radio.registers["ST;"] = "ST0;"
            await until(lambda: am.selected[1] == 1)
            # Keyed at the radio itself: wait for the end of it.
            await until(lambda: server.sessions.ptt._confirm_at is None)  # the stop at the start, until the radio answers
            radio.tx, radio.vfo = 2, 0
            await until(lambda: "the radio is transmitting" in plugin.status)
            assert am.selected[1] == 1
            radio.tx = False
            await until(lambda: am.selected[1] == 2)

            # Another client has the radio: only its own questions tell, and it gets no answers that it did not ask for.
            assert server.sessions.serial_open("WSJT-X")
            await asyncio.sleep(0.1)
            radio.received.clear()
            server._on_radio_data(b"FA007074000;VS0;")
            await until(lambda: "does not say" in plugin.status)
            assert am.selected[1] == 2 and radio.received == []
            for _ in range(100):
                server._on_radio_data(b"TX0;")
                await asyncio.sleep(0.02)
                if am.selected[1] == 1:
                    break
            assert am.selected[1] == 1
            # It keys through PiSCU-LAN: known at once.
            server._execute(server.sessions.serial_data(b"TX1;", server.clock()))
            assert server.sessions.ptt.keyed and await app.rig.on_air() == "the radio is transmitting"

            # Rig control shows nothing of it.
            c, _ = await Client.open(app.port, "/api/ws/rig", browser.cookie)
            assert "plugins" not in json.loads((await c.receive())[1])
            c.close()
        finally:
            await server.stop()
            app.server = None

        # While an antenna is switched the web cannot key; a reset switches the plugins off.
        monkeypatch.setattr(type(app.rig), "in_control", True)
        app.config = replace(app.config, audio=replace(app.config.audio, tx="alsa"))
        assert app._may_transmit() == ""
        app.plugins.switching.add("meister")
        assert app._may_transmit() == "the antenna is being switched"
        app.plugins.switching.clear()
        await browser("/api/reset", {"confirm": True})
        assert app.plugins.running == {} and not (tmp_path / "plugins.json").exists()
        await am.stop()

    with_app(tmp_path, test, "")


def test_a_radio_that_tunes():
    class Server:
        cat_listeners: list = []

        class sessions:
            class ptt:
                keyed = False

        def cat_from_web(self, text):
            asyncio.get_running_loop().call_soon(lambda: [listen(f) for f in self.answers for listen in list(self.cat_listeners)])
            return True

    server = Server()
    link = web_rig.RigLink(lambda: server, lambda: "FTDX10")
    for answers, why in ((("TX0;", "AC002;"), "the radio is tuning"), (("AC000;", "TX2;"), "the radio is transmitting"), (("AC001;", "TX0;"), "")):
        server.answers = answers
        assert asyncio.run(link.on_air()) == why
