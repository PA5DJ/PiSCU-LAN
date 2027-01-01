"""The antenna switches against fake ones on this computer: nothing here goes to the network."""

import asyncio
import json
import logging
import socket

import pytest

from piscu_lan.plugins import KINDS, PluginError, Plugins, ag, manager

from fake_switch import FakeGenius, FakeMeister
from test_plugins import Radio, until
from test_web import with_app


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(manager, "RETRY", 0.05)
    monkeypatch.setattr(manager, "FOLLOW", 0.02)
    monkeypatch.setattr(manager, "FOLLOW_AGAIN", 0.05)
    monkeypatch.setattr(ag, "ANSWER_TIMEOUT", 0.5)
    monkeypatch.setattr(ag, "PING", 0.05)


def form(am, **more):
    return {"on": True, "port": 1, "host": "127.0.0.1", "tcp": am.port, "password": ""} | more


def with_switch(tmp_path, test, fake=FakeMeister, **how):
    async def main():
        am, radio = await fake(**how).start(), Radio()
        am.radio = radio
        plugins = Plugins(tmp_path / "plugins.json", KINDS, radio.on_air, radio.frequency)
        try:
            await test(plugins, am)
        finally:
            await plugins.stop()
            await am.stop()

    asyncio.run(main())


def one(plugins, key="meister"):
    return plugins.running[key]


def sets(am):
    return [c for c in am.commands if c.startswith("port set")]


def test_the_meister_follows(tmp_path):
    async def test(plugins, am):
        await plugins.change("meister", form(am))
        await until(lambda: one(plugins).connected)
        assert one(plugins).antennas[1] == "Dipole 80/40" and len(one(plugins).antennas) == 8
        am.radio.hz = 7_100_000  # antenna 1, which it has
        await until(lambda: "7.100 MHz (40m)" in one(plugins).status)
        assert sets(am) == []
        am.radio.hz = 14_074_000  # 2 and 4 are ticked: the first
        await until(lambda: am.selected[1] == 2)
        am.radio.hz = 3_700_000
        await until(lambda: am.selected[1] == 1)
        # MANUAL goes first, in a command of its own, and once: the Meister writes it to its memory.
        assert sets(am) == ["port set 1 source=MANUAL", "port set 1 rxant=2", "port set 1 rxant=1"]
        assert am.selected[2] == 3 and am.auto[2]  # the other port is not ours
        status = plugins.known()[1]["status"]
        assert status == {"ok": True, "text": "Port A: Dipole 80/40. The radio is on 3.700 MHz (80m)."}

    with_switch(tmp_path, test)


def test_the_genius_follows(tmp_path):
    async def test(plugins, ag_):
        ag_.radio.hz = 14_350_000  # the edge is in the band
        await plugins.change("genius", form(ag_, port=2))
        await until(lambda: ag_.selected[2] == 2)
        ag_.radio.hz = 1_850_000
        await until(lambda: ag_.selected[2] == 3)
        assert sets(ag_) == ["port set 2 source=MANUAL", "port set 2 rxant=2 txant=2", "port set 2 rxant=3 txant=3"]
        assert ag_.selected[1] == 1

    with_switch(tmp_path, test, fake=FakeGenius)


def test_when_there_is_nothing_to_choose(tmp_path):
    async def test(plugins, am):
        await plugins.change("meister", form(am))
        for hz, says in ((None, "Waiting for the frequency"), (10_120_000, "in no band of the switch"), (21_200_000, "no antenna for 15m")):
            am.radio.hz = hz
            await until(lambda says=says: one(plugins).connected and says in one(plugins).status)
            await asyncio.sleep(0.1)
        assert sets(am) == []

    with_switch(tmp_path, test)


def test_the_other_port_has_it(tmp_path):
    async def test(plugins, am):
        am.selected[2] = 2
        am.radio.hz = 14_074_000
        await plugins.change("meister", form(am))
        await until(lambda: "Beam is in use on port B" in one(plugins).status)
        await asyncio.sleep(0.1)
        assert sets(am) == [] and not am.locked[1]  # not even asked: that would block PTT
        am.selected[2] = 3
        am.status()
        await until(lambda: am.selected[1] == 2)

    with_switch(tmp_path, test)


def test_taken_at_the_same_moment(tmp_path):
    async def test(plugins, am):
        await plugins.change("meister", form(am))
        await until(lambda: one(plugins).connected)
        am.selected[2] = 2  # its status is still on its way
        am.radio.hz = 14_074_000
        await until(lambda: am.locked[1] and "blocks PTT" in plugins.known()[1]["status"]["text"])
        am.selected[2] = 3
        am.status()
        await until(lambda: am.selected[1] == 2 and not am.locked[1])
        await until(lambda: "blocks PTT" not in plugins.known()[1]["status"]["text"])

    with_switch(tmp_path, test)


def test_not_while_transmitting(tmp_path):
    async def test(plugins, am):
        am.radio.why = "the radio is transmitting"
        am.radio.hz = 14_074_000
        await plugins.change("meister", form(am))
        await until(lambda: "Not switched: the radio is transmitting" in one(plugins).status)
        await asyncio.sleep(0.2)
        assert sets(am) == [] and "the radio is transmitting" in one(plugins).status
        am.radio.why = ""
        am.ptt[1] = True  # the Meister sees PTT, where the radio did not say so
        await until(lambda: "says that the radio transmits" in one(plugins).status)
        assert am.selected[1] == 1
        am.ptt[1] = False
        await until(lambda: am.selected[1] == 2)  # by itself, afterwards

    with_switch(tmp_path, test)


def test_another_program_chooses(tmp_path):
    async def test(plugins, am):
        am.radio.hz = 14_074_000
        await plugins.change("meister", form(am))
        await until(lambda: am.selected[1] == 2)
        await asyncio.sleep(0.1)
        am.selected[1] = 5
        am.status()
        await until(lambda: "Another program chose" in one(plugins).status)
        assert am.selected[1] == 5  # no fight over it
        am.radio.hz = 14_075_000
        await until(lambda: am.selected[1] == 2)

    with_switch(tmp_path, test)


def test_turning_the_dial_over_bands(tmp_path):
    async def test(plugins, am):
        await plugins.change("meister", form(am))
        await until(lambda: one(plugins).connected)
        am.radio.sweep = [14_000_000, 7_000_000] * 5  # another one each time it is asked: no relays yet
        am.radio.hz = 7_000_000
        await until(lambda: not am.radio.sweep)
        await asyncio.sleep(0.1)
        assert sets(am) == []

    with_switch(tmp_path, test)


def test_changes_in_the_switch_are_read_again(tmp_path, monkeypatch):
    monkeypatch.setattr(ag, "READ_AGAIN", 0.1)

    async def test(plugins, am):
        am.radio.hz = 14_074_000
        await plugins.change("meister", form(am))
        await until(lambda: am.selected[1] == 2)
        am.rx[2], am.names[4] = 0, "Big_beam"
        am.radio.hz = 14_075_000
        await until(lambda: am.selected[1] == 4 and one(plugins).antennas[4] == "Big beam")

    with_switch(tmp_path, test, antennas=16)


def test_the_connection_comes_back(tmp_path):
    async def test(plugins, am):
        await plugins.change("meister", form(am))
        await until(lambda: one(plugins).connected)
        am.drop()
        await until(lambda: not one(plugins).connected and "closed the connection" in one(plugins).problem)
        await until(lambda: one(plugins).connected)
        am.mute = True  # the cable is out: no answers, and no end of the connection
        await until(lambda: not one(plugins).connected and "does not answer" in one(plugins).problem)
        am.mute = False
        await until(lambda: one(plugins).connected)
        await plugins.change("meister", form(am, on=False))
        await until(lambda: not am.writers)  # it has room for four only

    with_switch(tmp_path, test)


def test_password(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)

    async def test(plugins, am):
        await plugins.change("meister", form(am))
        await until(lambda: "asks for a password" in one(plugins).problem)
        await plugins.change("meister", form(am, password="wr0ng-one"))
        await until(lambda: "refuses the password" in one(plugins).problem)
        await plugins.change("meister", form(am, password="s3cret-one"))
        await until(lambda: one(plugins).connected)
        assert plugins.known()[1]["has_password"] and "s3cret" not in json.dumps(plugins.known())
        await plugins.change("meister", form(am, port=2))  # without typing it again
        await until(lambda: one(plugins).connected)
        assert one(plugins).port == 2
        # Another address does not get it.
        other = await FakeMeister().start()
        try:
            await plugins.change("meister", form(other))
            await until(lambda: one(plugins).connected)
            assert not any("auth" in c for c in other.commands) and not plugins.known()[1]["has_password"]
        finally:
            await other.stop()

    with_switch(tmp_path, test, password="s3cret-one")
    assert "s3cret" not in caplog.text and "wr0ng" not in caplog.text


@pytest.mark.parametrize("greeting", ["V4.0.22 AG AUTH", "SSH-2.0-OpenSSH_9.2", "x" * 70000])
def test_something_else_answers(tmp_path, greeting):
    async def test(plugins, am):
        am.greeting = greeting
        await plugins.change("meister", form(am))
        await until(lambda: one(plugins).problem)
        assert not one(plugins).connected and am.commands == []

    with_switch(tmp_path, test)


def test_full_or_not_there(tmp_path):
    async def test(plugins, am):
        others = [await asyncio.open_connection("127.0.0.1", am.port) for _ in range(4)]
        await until(lambda: len(am.writers) == 4)
        await plugins.change("meister", form(am))
        await until(lambda: "too many programs" in one(plugins).problem)
        for _, w in others:
            w.close()
            await w.wait_closed()
        await until(lambda: one(plugins).connected)
        with socket.socket() as s:  # a port that nobody listens on
            s.bind(("127.0.0.1", 0))
            await plugins.change("meister", form(am, tcp=s.getsockname()[1]))
            for _ in range(60):
                if one(plugins).problem:
                    break
                await asyncio.sleep(0.1)
            assert "127.0.0.1" in one(plugins).problem

    with_switch(tmp_path, test)


@pytest.mark.parametrize("wrong", [{"host": ""}, {"host": "a b"}, {"host": "http://x"}, {"tcp": 0}, {"tcp": "9007"}, {"tcp": 70000},
                                   {"password": "two words"}, {"password": "x\r\nC1|port"}, {"password": "é"}, {"password": "x" * 65}])
def test_wrong_settings(tmp_path, wrong):
    async def test(plugins, am):
        with pytest.raises(PluginError):
            await plugins.change("meister", form(am) | wrong)
        assert plugins.running == {}

    with_switch(tmp_path, test)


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
        assert (await browser("/api/plugins/find", {"plugin": "other"}))[0] == 409
        # A password goes over HTTPS only, when there is HTTPS.
        app.https = object()
        typed = {"plugin": "meister", "on": False, "port": 1, "host": "10.0.0.8", "tcp": 9007, "password": "x"}
        status, answer = await browser("/api/plugins", typed)
        app.https = None
        assert status == 403 and "HTTPS" in answer["error"] and not (tmp_path / "plugins.json").exists()

    with_app(tmp_path, test, "")
