"""The Antenna Meister plugin against a fake one on this computer: nothing here goes to the network."""

import asyncio
import json
import logging
import socket

import pytest

from piscu_lan.plugins import KINDS, PluginError, Plugins, ag, manager

from fake_meister import FakeMeister
from test_plugins import until
from test_web import with_app


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(manager, "RETRY", 0.05)
    monkeypatch.setattr(ag, "ANSWER_TIMEOUT", 0.5)
    monkeypatch.setattr(ag, "PING", 0.05)


def form(am, **more):
    return {"on": True, "port": 1, "host": "127.0.0.1", "tcp": am.port, "password": ""} | more


def with_meister(tmp_path, test, **how):
    async def free():
        return ""

    async def main():
        am = await FakeMeister(**how).start()
        plugins = Plugins(tmp_path / "plugins.json", KINDS, free)
        try:
            await test(plugins, am)
        finally:
            await plugins.stop()
            await am.stop()

    asyncio.run(main())


def one(plugins):
    return plugins.state()[0]


def test_it_shows_and_switches(tmp_path):
    async def test(plugins, am):
        await plugins.change("meister", form(am))
        await until(lambda: one(plugins)["connected"])
        s = one(plugins)
        assert (s["selected"], s["other"], s["note"]) == (1, 3, "AUTO") and len(s["antennas"]) == 8
        assert s["antennas"][0] == {"id": 1, "name": "Dipole 80/40"}
        await plugins.select("meister", 2)
        assert am.selected == {1: 2, 2: 3} and one(plugins)["selected"] == 2 and one(plugins)["note"] == "MANUAL"
        await plugins.select("meister", 4)
        sets = [c for c in am.commands if c.startswith("port")]
        assert sets == ["port set 1 source=MANUAL", "port set 1 rxant=2", "port set 1 rxant=4"]  # its memory is written once
        with pytest.raises(PluginError, match="in use on port B"):
            await plugins.select("meister", 3)
        assert len([c for c in am.commands if c.startswith("port")]) == 3 and not am.locked[1]  # not even asked
        # Something else changes it, or gives an antenna another name.
        am.selected[2] = 5
        am.status()
        await until(lambda: one(plugins)["other"] == 5)

    with_meister(tmp_path, test)


def test_port_b_and_a_stack_of_two(tmp_path):
    async def test(plugins, am):
        await plugins.change("meister", form(am, port=2))
        await until(lambda: one(plugins)["connected"])
        assert (one(plugins)["selected"], one(plugins)["other"]) == (3, 1)
        await plugins.select("meister", 16)
        assert am.selected == {1: 1, 2: 16} and am.auto == {1: True, 2: False}

    with_meister(tmp_path, test, antennas=16)


def test_what_it_refuses(tmp_path):
    async def test(plugins, am):
        await plugins.change("meister", form(am))
        await until(lambda: one(plugins)["connected"])
        am.ptt[1] = True
        with pytest.raises(PluginError, match="says that the radio transmits"):
            await plugins.select("meister", 2)
        am.ptt[1] = False
        am.selected[2] = 2  # taken a moment ago: the status is still on its way
        with pytest.raises(PluginError, match="just taken on port B"):
            await plugins.select("meister", 2)
        await until(lambda: "blocks PTT" in one(plugins)["note"])
        await plugins.select("meister", 4)
        assert one(plugins)["note"] == "MANUAL" and not am.locked[1]

    with_meister(tmp_path, test)


def test_new_names_are_read_again(tmp_path, monkeypatch):
    monkeypatch.setattr(ag, "READ_AGAIN", 0.1)

    async def test(plugins, am):
        await plugins.change("meister", form(am))
        await until(lambda: one(plugins)["connected"])
        am.names[2] = "Big_beam"
        await until(lambda: one(plugins)["antennas"][1]["name"] == "Big beam")

    with_meister(tmp_path, test)


def test_the_connection_comes_back(tmp_path):
    async def test(plugins, am):
        await plugins.change("meister", form(am))
        await until(lambda: one(plugins)["connected"])
        am.drop()
        await until(lambda: not one(plugins)["connected"] and "closed the connection" in one(plugins)["problem"])
        await until(lambda: one(plugins)["connected"])
        am.mute = True  # the cable is out: no answers, and no end of the connection
        await until(lambda: not one(plugins)["connected"] and "does not answer" in one(plugins)["problem"])
        am.mute = False
        await until(lambda: one(plugins)["connected"])
        await plugins.change("meister", form(am, on=False))
        await until(lambda: not am.writers)  # it has room for four only

    with_meister(tmp_path, test)


def test_password(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)

    async def test(plugins, am):
        await plugins.change("meister", form(am))
        await until(lambda: "asks for a password" in one(plugins)["problem"])
        await plugins.change("meister", form(am, password="wr0ng-one"))
        await until(lambda: "refuses the password" in one(plugins)["problem"])
        await plugins.change("meister", form(am, password="s3cret-one"))
        await until(lambda: one(plugins)["connected"])
        assert plugins.known()[0]["has_password"] and "s3cret" not in json.dumps([plugins.known(), plugins.state()])
        await plugins.change("meister", form(am, port=2))  # without typing it again
        await until(lambda: one(plugins)["connected"])
        assert one(plugins)["port"] == 2
        # Another address does not get it.
        other = await FakeMeister().start()
        try:
            await plugins.change("meister", form(other))
            await until(lambda: one(plugins)["connected"])
            assert not any("auth" in c for c in other.commands) and not plugins.known()[0]["has_password"]
        finally:
            await other.stop()

    with_meister(tmp_path, test, password="s3cret-one")
    assert "s3cret" not in caplog.text and "wr0ng" not in caplog.text


@pytest.mark.parametrize("greeting", ["V4.0.22 AG", "SSH-2.0-OpenSSH_9.2", "x" * 70000])
def test_something_else_answers(tmp_path, greeting):
    async def test(plugins, am):
        am.greeting = greeting
        await plugins.change("meister", form(am))
        await until(lambda: one(plugins)["problem"])
        assert not one(plugins)["connected"] and am.commands == []

    with_meister(tmp_path, test)


def test_full_or_not_there(tmp_path):
    async def test(plugins, am):
        others = [await asyncio.open_connection("127.0.0.1", am.port) for _ in range(4)]
        await until(lambda: len(am.writers) == 4)
        await plugins.change("meister", form(am))
        await until(lambda: "too many programs" in one(plugins)["problem"])
        for _, w in others:
            w.close()
            await w.wait_closed()
        await until(lambda: one(plugins)["connected"])
        with socket.socket() as s:  # a port that nobody listens on
            s.bind(("127.0.0.1", 0))
            await plugins.change("meister", form(am, tcp=s.getsockname()[1]))
            for _ in range(60):
                if one(plugins)["problem"]:
                    break
                await asyncio.sleep(0.1)
            assert "127.0.0.1" in one(plugins)["problem"]

    with_meister(tmp_path, test)


@pytest.mark.parametrize("wrong", [{"host": ""}, {"host": "a b"}, {"host": "http://x"}, {"tcp": 0}, {"tcp": "9007"}, {"tcp": 70000},
                                   {"password": "two words"}, {"password": "x\r\nC1|port"}, {"password": "é"}, {"password": "x" * 65}])
def test_wrong_settings(tmp_path, wrong):
    async def test(plugins, am):
        with pytest.raises(PluginError):
            await plugins.change("meister", form(am) | wrong)
        assert plugins.state() == []

    with_meister(tmp_path, test)


def test_searching(tmp_path, monkeypatch):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        address = s.getsockname()
    monkeypatch.setattr(ag, "FIND_ADDRESS", address)
    monkeypatch.setattr(ag, "FIND_TIME", 0.5)

    async def test(app, browser, path):
        assert (await browser("/api/plugins/find", {"plugin": "meister"}))[0] == 401
        await browser("/api/login", {"code": app.code})
        asking = asyncio.create_task(browser("/api/plugins/find", {"plugin": "meister"}))
        await asyncio.sleep(0.2)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            for text in (b"I", b"\xff\x00", b"AG ip=10.0.0.9 port=9007 name=Genius", b"AM ip=10.0.0.8 port=99999 serial=12 name=Shack_switch ports=2"):
                s.sendto(text, address)
        status, answer = await asking
        assert status == 200 and answer["found"] == [{"host": "127.0.0.1", "tcp": 9007, "name": "Shack switch", "serial": "12"}]
        assert (await browser("/api/plugins/find", {"plugin": "simulated"}))[0] == 409
        # A password goes over HTTPS only, when there is HTTPS.
        app.https = object()
        typed = {"plugin": "meister", "on": False, "port": 1, "host": "10.0.0.8", "tcp": 9007, "password": "x"}
        status, answer = await browser("/api/plugins", typed)
        app.https = None
        assert status == 403 and "HTTPS" in answer["error"] and not (tmp_path / "plugins.json").exists()

    with_app(tmp_path, test, "")
