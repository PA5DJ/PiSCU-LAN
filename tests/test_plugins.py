"""The plugins: switched on in the web interface, kept running, and no antenna switched while transmitting."""

import asyncio
import json
import os
from dataclasses import replace

import pytest

from piscu_lan.config import parse
from piscu_lan.plugins import KINDS, Plugin, PluginError, Plugins, manager, simulated
from piscu_lan.web import rig as web_rig

from test_web import ACCOUNT, build, free_udp_base, with_app
from test_websocket import Client


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(simulated, "SWITCH_TIME", 0.05)
    monkeypatch.setattr(manager, "RETRY", 0.01)


async def until(test):
    for _ in range(200):
        if test():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("not seen")


def with_plugins(tmp_path, test, kinds=KINDS, on_air=""):
    async def answer():
        await asyncio.sleep(0)
        return on_air

    async def main():
        plugins = Plugins(tmp_path / "plugins.json", kinds, answer)
        plugins.start()
        try:
            await test(plugins)
        finally:
            await plugins.stop()

    asyncio.run(main())


def test_on_off_and_kept_over_a_restart(tmp_path):
    async def switch_on(plugins):
        assert plugins.state() == [] and [(p["key"], p["on"]) for p in plugins.known()] == [("meister", False), ("simulated", False)]
        await plugins.change("simulated", {"on": True, "port": 2})
        await until(lambda: plugins.state()[0]["connected"])
        assert plugins.state()[0]["port"] == 2

    async def still_on(plugins):
        await until(lambda: plugins.state()[0]["connected"])
        await plugins.change("simulated", {"on": False, "port": 2})
        assert plugins.state() == [] and not plugins._tasks

    async def still_off(plugins):
        assert plugins.state() == [] and plugins.known()[1]["port"] == 2
        await plugins.forget()
        assert not (tmp_path / "plugins.json").exists()

    for test in (switch_on, still_on, still_off):
        with_plugins(tmp_path, test)


@pytest.mark.skipif(os.name == "nt", reason="file modes")
def test_the_settings_are_private(tmp_path):
    with_plugins(tmp_path, lambda plugins: plugins.change("simulated", {"on": True, "port": 1}))
    assert (tmp_path / "plugins.json").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("text", ["", "[]", '{"simulated": 1}', '{"simulated": {"on": true}}', '{"other": {"on": true, "port": 1}}'])
def test_settings_that_cannot_be_read_are_all_off(tmp_path, text):
    (tmp_path / "plugins.json").write_text(text)

    async def test(plugins):
        assert plugins.state() == []

    with_plugins(tmp_path, test)


@pytest.mark.parametrize("args", [("nothing", True, 1), (None, True, 1), (["simulated"], True, 1), ("simulated", 1, 1),
                                  ("simulated", True, 3), ("simulated", True, True), ("simulated", True, "1"), ("simulated", True, [1])])
def test_wrong_settings_are_refused(tmp_path, args):
    async def test(plugins):
        with pytest.raises(PluginError):
            await plugins.change(args[0], {"on": args[1], "port": args[2]})
        assert not (tmp_path / "plugins.json").exists()

    with_plugins(tmp_path, test)


def test_choosing_an_antenna(tmp_path):
    async def test(plugins):
        with pytest.raises(PluginError, match="no connection"):
            await plugins.select("simulated", 2)
        await plugins.change("simulated", {"on": True, "port": 1})
        await until(lambda: plugins.state()[0]["connected"])
        choice = asyncio.create_task(plugins.select("simulated", 2))
        await until(lambda: plugins.switching)
        with pytest.raises(PluginError, match="being switched"):
            await plugins.select("simulated", 4)
        with pytest.raises(PluginError, match="being switched"):
            await plugins.change("simulated", {"on": False, "port": 1})
        await choice
        assert plugins.state()[0]["selected"] == 2 and not plugins.switching
        for antenna, why in ((3, "in use on port B"), (9, "no such"), (0, "no such"), ("2", "choose"), (True, "choose")):
            with pytest.raises(PluginError, match=why):
                await plugins.select("simulated", antenna)
        assert plugins.state()[0]["selected"] == 2

    with_plugins(tmp_path, test)


def test_nothing_is_switched_when_the_radio_may_transmit(tmp_path):
    async def test(plugins):
        await plugins.change("simulated", {"on": True, "port": 1})
        await until(lambda: plugins.state()[0]["connected"])
        with pytest.raises(PluginError, match="transmitting"):
            await plugins.select("simulated", 2)
        assert plugins.state()[0]["selected"] == 1 and not plugins.switching

    with_plugins(tmp_path, test, on_air="the radio is transmitting")


class Broken(Plugin):
    """Loses its connection each time, or has a mistake in it, and does not answer a choice."""

    key, title, runs = "broken", "Broken", 0

    async def run(self):
        Broken.runs += 1
        self.antennas, self.connected = {1: "One", 2: "Two"}, True
        if Broken.runs == 1:
            raise ValueError("a mistake")
        if Broken.runs == 2:
            raise ConnectionError("gone")
        if Broken.runs > 3:
            await asyncio.Event().wait()

    async def select(self, antenna):
        await asyncio.Event().wait()


def test_a_plugin_that_fails_starts_again(tmp_path, monkeypatch):
    monkeypatch.setattr(manager, "SELECT_TIMEOUT", 0.05)
    monkeypatch.setattr(Broken, "runs", 0)

    async def test(plugins):
        await plugins.change("broken", {"on": True, "port": 1})
        await until(lambda: Broken.runs == 4 and plugins.state()[0]["connected"])
        with pytest.raises(PluginError, match="does not answer"):
            await plugins.select("broken", 2)
        assert not plugins.switching

    with_plugins(tmp_path, test, {"broken": Broken})


def test_the_web_interface(tmp_path, monkeypatch):
    monkeypatch.setattr(web_rig, "ON_AIR_WAIT", 0.2)
    heard = []

    async def test(app, browser, path):
        for request in (("/api/plugins",), ("/api/plugins", {}), ("/api/antenna", {})):
            assert (await browser(*request))[0] == 401
        await browser("/api/login", {"code": app.code})
        choose = lambda n: browser("/api/antenna", {"plugin": "simulated", "antenna": n})  # noqa: E731
        assert (await browser("/api/plugins", {"plugin": "simulated", "on": True, "port": 5}))[0] == 400
        status, answer = await browser("/api/plugins", {"plugin": "simulated", "on": True, "port": 1})
        assert status == 200 and answer["plugins"][1]["on"]
        await until(lambda: app.plugins.state()[0]["connected"])
        status, answer = await choose(2)
        assert status == 409 and "not running" in answer["error"]

        config = parse(ACCOUNT | {"radio": {"port": "simulate", "model": "FTDX10"}, "network": {"base_port": free_udp_base()}})
        app.server = server = build(config)
        await server.start()
        try:
            c, _ = await Client.open(app.port, "/api/ws/rig", browser.cookie)
            hello = json.loads((await c.receive())[1])
            assert hello["plugins"][0]["selected"] == 1 and hello["plugins"][0]["other"] == 3
            assert (await choose(2))[0] == 200  # nobody has the radio: it is asked
            while (message := json.loads((await c.receive())[1]))["plugins"][0]["selected"] != 2:
                pass
            assert message["type"] == "state"
            # Keyed at the radio itself, or through CAT: no.
            server.radio.tx = True
            status, answer = await choose(1)
            assert status == 409 and "transmitting" in answer["error"]
            server.radio.tx = False
            # Another client has the radio: only its own questions tell.
            assert server.sessions.serial_open("WSJT-X")
            status, answer = await choose(1)
            assert status == 409 and "does not say" in answer["error"]
            asking = asyncio.create_task(choose(1))
            while not asking.done():
                server._on_radio_data(b"TX0;")
                await asyncio.sleep(0.02)
            assert (await asking)[0] == 200
            # It keys through PiSCU-LAN: known at once.
            server._execute(server.sessions.serial_data(b"TX1;", server.clock()))
            assert server.sessions.ptt.keyed and await app.rig.on_air() == "the radio is transmitting"
            heard.append(len(server.cat_listeners))
            c.close()
        finally:
            await server.stop()
            app.server = None

        # While an antenna is switched the web cannot key; a reset switches the plugins off.
        monkeypatch.setattr(type(app.rig), "in_control", True)
        app.config = replace(app.config, audio=replace(app.config.audio, tx="alsa"))
        assert app._may_transmit() == ""
        app.plugins.switching.add("simulated")
        assert app._may_transmit() == "the antenna is being switched"
        app.plugins.switching.clear()
        await browser("/api/reset", {"confirm": True})
        assert app.plugins.state() == [] and not (tmp_path / "plugins.json").exists()

    with_app(tmp_path, test, "")
    assert heard == [2]  # only those of the panel are left


def test_a_radio_that_tunes(monkeypatch):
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
