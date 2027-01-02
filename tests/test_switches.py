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


def panel(plugins, key="meister"):
    return plugins.panel(key)


def test_the_meister_follows(tmp_path):
    async def test(plugins, am):
        await plugins.change("meister", form(am))
        await until(lambda: one(plugins).connected)
        assert one(plugins).antennas[1] == "Dipole 80/40" and len(one(plugins).antennas) == 8
        assert one(plugins).info == {"name": "Shack switch", "serial": "1234", "version": ""}
        am.radio.hz = 7_100_000  # antenna 1
        await until(lambda: panel(plugins)["state"] == "ok" and am.selected[1] == 1)
        am.radio.hz = 14_074_000  # 2 and 4 are ticked: the first
        await until(lambda: am.selected[1] == 2)
        am.radio.hz = 14_200_000  # the same band: nothing to say
        await until(lambda: "14.200" in one(plugins).status)
        am.radio.hz = 3_700_000
        await until(lambda: am.selected[1] == 1)
        # The Meister chooses, as with Station Manager: it only gets the frequency.
        assert sets(am) == ["port set 1 freq=7100000", "port set 1 freq=14074000", "port set 1 freq=3700000"]
        assert am.selected[2] == 3 and am.auto[2]  # the other port is not ours
        await until(lambda: plugins.known()[1]["status"] == {"ok": True, "text": "Port A: Dipole 80/40. The radio is on 3.700 MHz (80m)."})
        am.radio.hz = 10_120_000
        await until(lambda: panel(plugins)["state"] == "oob" and "in no band" in one(plugins).status)
        am.radio.hz = 21_200_000
        await until(lambda: panel(plugins)["state"] == "noant" and "no antenna for this band" in one(plugins).status)
        # A new connection: told again.
        am.commands.clear()
        am.drop()
        await until(lambda: sets(am) == ["port set 1 freq=21200000"])

    with_switch(tmp_path, test)


def test_the_genius_follows(tmp_path):
    async def test(plugins, ag_):
        ag_.radio.hz = 14_350_000  # the edge is in the band
        await plugins.change("genius", form(ag_, port=2))
        await until(lambda: ag_.selected[2] == 2)
        ag_.radio.hz = 1_850_000
        await until(lambda: ag_.selected[2] == 3)
        # MANUAL goes first, in a command of its own, and once.
        assert sets(ag_) == ["port set 2 source=MANUAL", "port set 2 rxant=2 txant=2", "port set 2 rxant=3 txant=3"]
        assert ag_.selected[1] == 1

    with_switch(tmp_path, test, fake=FakeGenius)


def test_when_there_is_nothing_to_choose(tmp_path):
    async def test(plugins, ag_):
        await plugins.change("genius", form(ag_))
        for hz, says in ((None, "Waiting for the frequency"), (10_120_000, "in no band of the switch"), (21_200_000, "no antenna for 15m")):
            ag_.radio.hz = hz
            await until(lambda says=says: one(plugins, "genius").connected and says in one(plugins, "genius").status)
            await asyncio.sleep(0.1)
        assert sets(ag_) == []

    with_switch(tmp_path, test, fake=FakeGenius)


def test_the_other_port_has_it(tmp_path):
    async def test(plugins, ag_):
        ag_.selected[2] = 2
        ag_.radio.hz = 14_074_000
        await plugins.change("genius", form(ag_))
        await until(lambda: "Beam is in use on port B" in one(plugins, "genius").status)
        await asyncio.sleep(0.1)
        assert sets(ag_) == [] and panel(plugins, "genius")["state"] == "busy"
        # With the failsafe it goes to another antenna for as long as that lasts.
        await plugins.options("genius", {"failsafe": True, "failsafe_antenna": 8})
        await until(lambda: ag_.selected[1] == 8 and panel(plugins, "genius")["failsafe"])
        ag_.selected[2] = 3
        ag_.status()
        await until(lambda: ag_.selected[1] == 2 and not panel(plugins, "genius")["failsafe"])
        ag_.radio.hz = 10_120_000  # outside the bands only when that is ticked
        await until(lambda: panel(plugins, "genius")["state"] == "oob")
        await asyncio.sleep(0.1)
        assert ag_.selected[1] == 2
        await plugins.options("genius", {"failsafe_oob": True})
        await until(lambda: ag_.selected[1] == 8)
        assert len([c for c in ag_.commands if c == "info get"]) == 1  # one connection all along

    with_switch(tmp_path, test, fake=FakeGenius)


def test_the_failsafe_of_the_meister(tmp_path):
    async def test(plugins, am):
        am.failsafe |= {"enabled": 1, "busy": 1, "primary": 8}
        am.selected[2], am.radio.hz = 2, 14_074_000
        await plugins.change("meister", form(am))
        await until(lambda: panel(plugins)["failsafe"])
        shown = panel(plugins)
        assert shown["state"] == "busy" and shown["ports"][1] == {"antenna": 8} and "in use on the other port" in shown["status"]

    with_switch(tmp_path, test)


def test_the_keys_of_the_meister(tmp_path):
    async def test(plugins, am):
        am.radio.hz = 14_074_000
        await plugins.change("meister", form(am))
        await until(lambda: am.selected[1] == 2)
        with pytest.raises(PluginError, match="MANUAL first"):
            await plugins.act("meister", "antenna", 1)
        am.commands.clear()
        await plugins.act("meister", "auto", False)
        assert not am.auto[1] and am.auto[2] and not panel(plugins)["auto"]
        await plugins.act("meister", "antenna", 5)
        assert am.selected[1] == 5 and panel(plugins)["ports"][1] == {"antenna": 5}
        await plugins.act("meister", "antenna", 0)
        assert am.selected[1] == 0
        with pytest.raises(PluginError, match="in use on port B"):
            await plugins.act("meister", "antenna", 3)
        assert not am.locked[1]  # not even asked: that would block PTT
        am.radio.hz = 7_100_000
        await asyncio.sleep(0.1)
        assert sets(am) == ["port set 1 source=MANUAL", "port set 1 rxant=5", "port set 1 rxant=0"] and "MANUAL" in one(plugins).status
        # Back: first the frequency, or it goes to the antenna for the one before.
        am.commands.clear()
        await plugins.act("meister", "auto", True)
        assert am.selected[1] == 1 and sets(am) == ["port set 1 freq=7100000", "port set 1 source=AUTO"]
        await plugins.act("meister", "swap")
        assert am.selected == {1: 3, 2: 1}
        await until(lambda: not panel(plugins)["auto"])  # both ports, by the Meister itself
        for wrong in (("antenna", 9), ("antenna", -1), ("antenna", True), ("antenna", "1"), ("auto", 1), ("port", 3), ("other", 1), (None, None)):
            with pytest.raises(PluginError):
                await plugins.act("meister", *wrong)
        await plugins.act("meister", "port", 2)
        assert panel(plugins)["port"] == 2 and json.loads((tmp_path / "plugins.json").read_text())["meister"]["port"] == 2
        assert len([c for c in am.commands if c == "info get"]) == 0

    with_switch(tmp_path, test)


def test_the_keys_of_the_genius(tmp_path):
    async def test(plugins, ag_):
        ag_.radio.hz = 14_074_000
        await plugins.change("genius", form(ag_))
        await until(lambda: ag_.selected[1] == 2)
        await plugins.act("genius", "auto", False)
        await plugins.act("genius", "antenna", 6)
        ag_.radio.hz = 1_850_000
        await asyncio.sleep(0.1)
        assert ag_.selected[1] == 6 and json.loads((tmp_path / "plugins.json").read_text())["genius"]["auto"] is False
        with pytest.raises(PluginError):
            await plugins.act("genius", "swap")
        ag_.selected[2] = 1
        ag_.status()
        await plugins.act("genius", "auto", True)
        await until(lambda: ag_.selected[1] == 3)

    with_switch(tmp_path, test, fake=FakeGenius)


@pytest.mark.parametrize("key, fake", [("meister", FakeMeister), ("genius", FakeGenius)])
def test_nothing_switches_while_transmitting(tmp_path, key, fake):
    async def test(plugins, am):
        am.radio.why = "the radio is transmitting"
        am.radio.hz = 14_074_000
        await plugins.change(key, form(am))
        await until(lambda: "Not switched: the radio is transmitting" in one(plugins, key).status)
        for what, value in (("auto", True), ("antenna", 4), ("swap", None)):
            if what == "antenna":
                am.auto[1] = False  # as chosen before
                am.status()
                if key == "genius":
                    await plugins.change(key, {"auto": False})
                await until(lambda: not plugins.panel(key)["auto"])
            if what == "swap" and key == "genius":
                continue
            with pytest.raises(PluginError, match="the radio is transmitting"):
                await plugins.act(key, what, value)
        now = await plugins.config(key)
        rows = [{**now["switch"]["antennas"][0], "name": "New"}]
        wanted = await plugins.write(key, "antennas", rows, None)
        with pytest.raises(PluginError, match="the radio is transmitting; 0 of 1"):
            await plugins.write(key, "antennas", rows, wanted["changes"])
        assert not [c for c in am.commands if " set " in c or "swap" in c]
        assert not plugins.switching

    with_switch(tmp_path, test, fake=fake)


def test_after_the_transmission(tmp_path):
    async def test(plugins, am):
        am.radio.why = "the radio is transmitting"
        am.radio.hz = 14_074_000
        await plugins.change("meister", form(am))
        await until(lambda: "Not switched" in one(plugins).status)
        am.radio.why = ""
        await until(lambda: am.selected[1] == 2)  # by itself
        # The Meister sees PTT, where the radio did not say so.
        am.ptt[2] = True
        with pytest.raises(PluginError, match="one of its ports transmits"):
            await plugins.act("meister", "swap")
        await plugins.act("meister", "auto", False)
        am.ptt[1] = True
        with pytest.raises(PluginError, match="says that the radio transmits"):
            await plugins.act("meister", "antenna", 4)
        assert am.selected == {1: 2, 2: 3}

    with_switch(tmp_path, test)


def test_taken_at_the_same_moment(tmp_path):
    async def test(plugins, am):
        am.auto[1] = False
        await plugins.change("meister", form(am))
        await until(lambda: one(plugins).connected)
        am.selected[2] = 2  # its status is still on its way
        with pytest.raises(PluginError, match="just taken"):
            await plugins.act("meister", "antenna", 2)
        am.radio.hz = 14_074_000
        await until(lambda: "blocks PTT" in panel(plugins)["note"])
        await plugins.act("meister", "antenna", 4)
        await until(lambda: not panel(plugins)["note"])

    with_switch(tmp_path, test)


def test_another_program_chooses(tmp_path):
    async def test(plugins, ag_):
        ag_.radio.hz = 14_074_000
        await plugins.change("genius", form(ag_))
        await until(lambda: ag_.selected[1] == 2)
        await asyncio.sleep(0.1)
        ag_.selected[1] = 5
        ag_.status()
        await until(lambda: "Another program chose" in one(plugins, "genius").status)
        assert ag_.selected[1] == 5  # no fight over it
        ag_.radio.hz = 14_075_000
        await until(lambda: ag_.selected[1] == 2)

    with_switch(tmp_path, test, fake=FakeGenius)


def test_turning_the_dial_over_bands(tmp_path):
    async def test(plugins, am):
        await plugins.change("meister", form(am))
        await until(lambda: one(plugins).connected)
        am.radio.sweep = [14_000_000, 7_000_000] * 5  # another one each time it is asked: no relays yet
        am.radio.hz = 7_000_000
        await until(lambda: not am.radio.sweep)
        await until(lambda: sets(am) == ["port set 1 freq=7000000"])

    with_switch(tmp_path, test)


def test_connect_and_disconnect(tmp_path):
    async def test(plugins, am):
        await plugins.change("meister", form(am, autostart=False))
        await until(lambda: one(plugins).connected)  # just switched on
        await plugins.act("meister", "connect", False)
        await until(lambda: not am.writers)
        assert panel(plugins)["link"] == {"connected": False, "trying": False, "text": "Disconnected"}
        assert plugins.active() == [{"key": "meister", "title": "Antenna Meister"}]  # still in the menu
        with pytest.raises(PluginError, match="no connection"):
            await plugins.act("meister", "swap")
        again = Plugins(tmp_path / "plugins.json", KINDS, am.radio.on_air, am.radio.frequency)
        again.start()
        await asyncio.sleep(0.1)
        assert not am.writers  # no autostart
        await again.stop()
        await plugins.act("meister", "connect", True)
        await plugins.act("meister", "connect", True)
        await until(lambda: one(plugins).connected and len(am.writers) == 1)

    with_switch(tmp_path, test)


async def write(plugins, key, part, values):
    """As the page does: ask, show, and again with what was shown."""
    asked = await plugins.write(key, part, values, None)
    assert not asked["done"]
    done = await plugins.write(key, part, values, asked["changes"])
    assert done["done"]
    return done["changes"]


def test_the_settings_in_the_meister(tmp_path, monkeypatch):
    monkeypatch.setattr(ag, "READ_SOON", 0)

    async def test(plugins, am):
        await plugins.change("meister", form(am))
        await until(lambda: one(plugins).connected)
        switch = (await plugins.config("meister"))["switch"]
        assert len(switch["bands"]) == 31 and switch["bands"][3] == {"n": 4, "name": "40m", "start": 7_000_000, "stop": 7_200_000, "output": 0}
        am.commands.clear()
        # Unchanged: nothing to write.
        for part in ("basic", "bands", "antennas", "failsafe", "stack"):
            assert await plugins.write("meister", part, switch[part], None) == {"changes": [], "done": False}
        bands = [dict(b) for b in switch["bands"]]
        bands[3] |= {"stop": 7_300_000, "output": 5}
        bands[4] |= {"name": "30 m", "start": 10_100_000, "stop": 10_150_000}
        asked = await plugins.write("meister", "bands", bands, None)
        assert asked["changes"] == ["Band 4: 40m, 7.000 MHz to 7.300 MHz, output 5", "Band 5: 30 m, 10.100 MHz to 10.150 MHz, output 0"]
        # Agreed with something else: nothing is done.
        assert not (await plugins.write("meister", "bands", bands, asked["changes"][:1]))["done"]
        assert not (await plugins.write("meister", "bands", bands, True))["done"]
        assert not [c for c in am.commands if " set " in c]
        await write(plugins, "meister", "bands", bands)
        assert [c for c in am.commands if " set " in c] == ["band set 4 name=40m freq_start=7.000000 freq_stop=7.300000 output=5",
                                                            "band set 5 name=30_m freq_start=10.100000 freq_stop=10.150000 output=0"]  # fmt: skip
        await until(lambda: 5 in one(plugins).bands)
        am.commands.clear()
        antennas = [dict(a) for a in switch["antennas"]]
        antennas[7] |= {"name": "Dummy load", "tx": 1 << 5 | 1 << 31, "rx": 1 << 5}
        assert await write(plugins, "meister", "antennas", antennas) == ["Antenna 8: Dummy load; RX 30 m; TX 30 m"]
        await write(plugins, "meister", "basic", {"name": "My switch"})
        failsafe = {"enabled": True, "busy": True, "oob": False, "noant": True, "primary": 8, "secondary": 0}
        assert await write(plugins, "meister", "failsafe", failsafe) == [
            "Failsafe on; when the antenna is busy, no antenna for the band; first antenna: Dummy load; second antenna: none"]
        assert [c for c in am.commands if " set " in c] == [
            "antenna set 8 name=Dummy_load rx=00000020 tx=80000020", "conf set name=My_switch",
            "conf set failsafe_enabled=1 failsafe_busy=1 failsafe_oob=0 failsafe_noant=1 failsafe_primary=8 failsafe_secondary=0"]
        # A slave: antennas 9 to 16 after a new connection.
        await write(plugins, "meister", "stack", {"in_use": True, "serial": "AM-77"})
        await until(lambda: one(plugins).connected and len(one(plugins).antennas) == 16)
        assert am.stack == ["1", "AM-77"]

    with_switch(tmp_path, test)


def test_the_settings_in_the_genius(tmp_path):
    async def test(plugins, ag_):
        await plugins.change("genius", form(ag_))
        await until(lambda: one(plugins, "genius").connected)
        found = await plugins.config("genius")
        switch = found["switch"]
        assert found["own_failsafe"] and switch["basic"] == {"name": "Shack switch", "inband_port": 0, "bandcheck": True}
        assert [b["n"] for b in switch["bands"]] == list(range(1, 16))
        antenna = switch["antennas"][1] | {"inband": 1 << 4, "hotkey": 7}
        assert await write(plugins, "genius", "antennas", [antenna]) == ["Antenna 2: Beam; RX 20 m; TX 20 m; INH 40m"]
        await write(plugins, "genius", "bands", [switch["bands"][0] | {"stop": 1_900_000}])
        await write(plugins, "genius", "basic", {"name": "Genius", "inband_port": 2, "bandcheck": False})
        assert [c for c in ag_.commands if " set " in c] == [
            "antenna set 2 name=Beam rx=0040 tx=0040 inband=0010 hotkey=2", "band set 1 name=160m freq_start=1.800000 freq_stop=1.900000",
            "conf set name=Genius", "conf set inband_port=2", "conf set bandcheck=0"]
        with pytest.raises(PluginError):
            await plugins.write("genius", "stack", {"in_use": False}, None)

    with_switch(tmp_path, test, fake=FakeGenius)


@pytest.mark.parametrize("part, wrong", [
    ("bands", None), ("bands", [1]), ("bands", [{"n": 0}]), ("bands", [{"n": 32}]), ("bands", [{"n": [1]}]), ("other", {}), (["bands"], []), ("conf", {}),
    ("bands", [{"n": 4, "name": "40m", "start": 7_200_000, "stop": 7_000_000, "output": 0}]),
    ("bands", [{"n": 4, "name": "40m", "start": 7.1, "stop": 7_200_000, "output": 0}]),
    ("bands", [{"n": 4, "name": "40m", "start": 7_000_000, "stop": 7_200_000, "output": 9}]),
    ("bands", [{"n": 4, "name": "x" * 16, "start": 7_000_000, "stop": 7_200_000, "output": 0}]),
    ("antennas", [{"n": 1, "name": "a\r\nC9|port swap", "rx": 0, "tx": 0}]), ("antennas", [{"n": 1, "name": "rx=1", "rx": 0, "tx": 0}]),
    ("antennas", [{"n": 1, "name": "a|b", "rx": 0, "tx": 0}]), ("antennas", [{"n": 1, "name": "é", "rx": 0, "tx": 0}]),
    ("antennas", [{"n": 1, "name": "a", "rx": 2**32, "tx": 0}]), ("antennas", [{"n": 1, "name": "a", "rx": "0", "tx": 0}]),
    ("basic", {"name": ""}), ("basic", []), ("basic", {"name": "a b\n"[:3] + "|"}), ("stack", {"in_use": True, "serial": "XX"}), ("stack", {"in_use": 1}),
    ("failsafe", {"enabled": True, "busy": True, "oob": True, "noant": True, "primary": 0, "secondary": 0}),
    ("failsafe", {"enabled": True, "busy": True, "oob": True, "noant": True, "primary": 9, "secondary": 0}), ("failsafe", {})])
def test_wrong_settings_for_the_switch(tmp_path, part, wrong):
    async def test(plugins, am):
        await plugins.change("meister", form(am))
        await until(lambda: one(plugins).connected)
        with pytest.raises(PluginError):
            await plugins.write("meister", part, wrong, None)
        assert not [c for c in am.commands if " set " in c]

    with_switch(tmp_path, test)


def test_the_log_of_the_page(tmp_path):
    async def test(plugins, am):
        am.radio.hz = 14_074_000
        await plugins.change("meister", form(am, password="s3cret-one"))
        await until(lambda: am.selected[1] == 2)
        await asyncio.sleep(0.1)
        lines = panel(plugins)["log"]
        text = json.dumps(lines)
        assert "auth code=***" in text and "s3cret" not in text and "freq=14074000" in text and "ping" not in text
        assert {kind for _, _, kind, _ in lines} >= {"tx", "rx", "info"}
        assert [n for n, *_ in plugins.panel("meister", lines[-2][0])["log"]][0] == lines[-1][0]

    with_switch(tmp_path, test, password="s3cret-one")


def test_changes_in_the_switch_are_read_again(tmp_path, monkeypatch):
    monkeypatch.setattr(ag, "READ_AGAIN", 0.1)

    async def test(plugins, am):
        am.radio.hz = 14_074_000
        await plugins.change("meister", form(am))
        await until(lambda: am.selected[1] == 2)
        am.tx[2], am.names[4] = 0, "Big_beam"
        am.hz[1] = 0  # as the real one: it looks again after a change of its bands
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
        await plugins.change("meister", form(am) | {"auth": False})  # dropped
        await until(lambda: "asks for a password" in one(plugins).problem)
        with pytest.raises(PluginError, match="type the password"):
            await plugins.change("meister", form(am) | {"auth": True})
        await plugins.change("meister", form(am, password="s3cret-one", auth=True))
        await until(lambda: one(plugins).connected)
        # Another address does not get it.
        other = await FakeMeister().start()
        try:
            await plugins.change("meister", form(other))
            await until(lambda: one(plugins).connected)
            assert not any("auth" in c for c in other.commands) and not plugins.known()[1]["has_password"]
            # Also when the page still says that it asks for one: the address can always be changed.
            await plugins.change("meister", form(am, password="s3cret-one", auth=True))
            await plugins.change("meister", form(other, auth=True))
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
                                   {"password": "two words"}, {"password": "x\r\nC1|port"}, {"password": "é"}, {"password": "x" * 65}, {"autostart": 1},
                                   {"failsafe_antenna": 0}, {"bcd": True}, {"bcd_port": 1}, {"bcd_map": [1]}, {"bcd_map": [16] * 15}])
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


def test_the_page_of_a_plugin(tmp_path, monkeypatch):
    async def test(app, browser, path):
        am = await FakeMeister().start()
        requests = [("/api/plugins/panel", {}), ("/api/plugins/do", {}), ("/api/plugins/config", {}), ("/api/plugins/options", {}), ("/api/plugins/write", {})]
        for request in requests:
            assert (await browser(*request))[0] == 401
        assert "plugins" not in (await browser("/api/state"))[1]
        await browser("/api/login", {"code": app.code})
        for request, form_ in requests:  # off
            assert (await browser(request, form_ | {"plugin": "meister"}))[0] == 409
            assert (await browser(request, form_))[0] == 409
        typed = {"plugin": "meister", "on": True, "port": 1, "host": "127.0.0.1", "tcp": am.port}
        assert (await browser("/api/plugins", typed))[0] == 200
        assert (await browser("/api/state"))[1]["plugins"] == [{"key": "meister", "title": "Antenna Meister"}]
        await until(lambda: one(app.plugins).connected)
        status, shown = await browser("/api/plugins/panel", {"plugin": "meister", "after": 0})
        assert status == 200 and shown["ports"]["1"] == {"antenna": 1} and len(shown["antennas"]) == 8 and shown["log"]
        # Without an answer of the radio nothing switches, whatever is asked.
        status, answer = await browser("/api/plugins/do", {"plugin": "meister", "do": "swap"})
        assert status == 409 and "PiSCU-LAN is not running" in answer["error"] and "port swap" not in am.commands
        name = {"plugin": "meister", "part": "basic", "values": {"name": "New"}}
        status, asked = await browser("/api/plugins/write", name)
        assert status == 200 and asked == {"changes": ["Name: New"], "done": False} and am.name == "Shack_switch"

        async def quiet():
            return ""

        monkeypatch.setattr(app.plugins, "_on_air", quiet)
        status, answer = await browser("/api/plugins/write", name | {"confirm": asked["changes"]})
        assert status == 200 and answer["done"] and am.name == "New"
        # An option does not change the address, whatever is sent along.
        status, answer = await browser("/api/plugins/options", {"plugin": "meister", "autostart": False, "host": "10.0.0.1", "on": False})
        assert status == 200 and answer["options"]["autostart"] is False and "password" not in json.dumps(answer)
        assert app.plugins.known()[1]["host"] == "127.0.0.1" and app.plugins.known()[1]["on"]
        await am.stop()

    with_app(tmp_path, test, "")
