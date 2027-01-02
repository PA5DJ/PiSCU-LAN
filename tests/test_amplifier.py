"""The plugin for an SPE Expert amplifier, with one that is not there."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from fake_spe import FakeSpe
from test_plugins import until
from test_web import with_app

from piscu_lan.plugins import Amplifier, PluginError, amplifier, bcd, spe

USB = SimpleNamespace(device="/dev/ttyUSB3", vid=0x0403, pid=0x6001, serial_number="AQ1", location="1-1.4", description="USB Serial", interface=None, product=None)
PORT = bcd._identity(USB)


@pytest.fixture(autouse=True)
def plugged(monkeypatch):
    here = SimpleNamespace(ports=[USB], amp=FakeSpe(), opened=[])

    def open_(device, baud):
        here.opened.append((device, baud))
        return here.amp

    monkeypatch.setattr(bcd, "_all", lambda: here.ports)
    monkeypatch.setattr(spe, "_open", open_)
    for name, value in {"RETRY": 0.05, "POLL": 0.01, "ANSWER": 0.1, "SETTLE": 0.3}.items():
        monkeypatch.setattr(amplifier, name, value)
    return here


def with_amplifier(tmp_path, test):
    async def main():
        air = SimpleNamespace(why="")

        async def on_air():
            await asyncio.sleep(0)
            return air.why

        a = Amplifier(tmp_path / "amplifier.json", on_air, lambda: "/dev/ttyUSB0")
        a.air = air
        a.start()
        assert a._task is None  # off until somebody switches it on
        try:
            await a.change({"on": True, "port": PORT})
            await until(lambda: a.connected)
            await test(a)
        finally:
            await a.stop()
        assert a._task is None and a._port is None

    asyncio.run(main())


def test_it_only_looks_by_itself(tmp_path, plugged):
    async def test(a):
        await asyncio.sleep(0.2)
        s = a.panel()["status"]
        assert (s["name"], s["operate"], s["band"], s["level"], s["tuner"], s["most"]) == ("Expert 1.3K-FA", False, "20m", "LOW", "on", 1300)
        assert (await a.known())["status"] == {"ok": True, "text": "Expert 1.3K-FA, STANDBY."}
        assert json.dumps(a.panel()) and plugged.amp.keys == []

    with_amplifier(tmp_path, test)
    assert plugged.opened == [("/dev/ttyUSB3", 115200)]
    assert Amplifier(tmp_path / "amplifier.json", None, None).settings.on


def test_operate_is_what_was_asked(tmp_path, plugged):
    async def test(a):
        for value, keys in ((True, 1), (True, 1), (False, 2), (False, 2)):
            await a.act("operate", {"value": value})
            assert plugged.amp.operate == value and len(plugged.amp.keys) == keys
        # The page is behind: somebody pressed the key of the amplifier itself.
        plugged.amp.operate = True
        await a.act("operate", {"value": True})
        assert plugged.amp.operate and len(plugged.amp.keys) == 2 and a.note == ""
        for form in ({}, {"value": 1}, {"value": "on"}):
            with pytest.raises(PluginError, match="no such key"):
                await a.act("operate", form)

    with_amplifier(tmp_path, test)


def test_the_other_keys(tmp_path, plugged):
    async def test(a):
        for key, name, value in (("power", "level", "MID"), ("antenna", "antenna", 2), ("input", "input", 2), ("band+", "band", "17m"), ("band-", "band", "20m")):
            await a.act(key, {})
            assert a.panel()["status"][name] == value and a.note == ""
        await a.act("tune", {})
        assert plugged.amp.keys == [0x0B, 0x04, 0x01, 0x03, 0x02, 0x09] and a.note == ""
        for key in ("off", "set", "display", "left", None, 9):
            with pytest.raises(PluginError, match="no such key"):
                await a.act(key, {})

    with_amplifier(tmp_path, test)


def test_not_while_it_transmits(tmp_path, plugged):
    async def test(a):
        plugged.amp.operate = plugged.amp.sending = True
        for key in ("power", "antenna", "input", "band+", "tune"):
            with pytest.raises(PluginError, match="transmits"):
                await a.act(key, {})
        await a.act("operate", {"value": False})  # always
        assert plugged.amp.keys == [0x0D] and not plugged.amp.operate
        plugged.amp.sending = False
        for a.air.why in amplifier.BUSY:
            with pytest.raises(PluginError, match="transmits"):
                await a.act("operate", {"value": True})
        a.air.why = "the radio does not say"  # the amplifier itself does
        await a.act("operate", {"value": True})
        assert plugged.amp.operate

    with_amplifier(tmp_path, test)


def test_not_in_a_menu(tmp_path, plugged):
    """INPUT is "factory defaults" in the display settings."""

    async def test(a):
        plugged.amp.screen = "DISPLAY SETTINGS"
        for key, form in (("input", {}), ("tune", {}), ("operate", {"value": True})):
            with pytest.raises(PluginError, match="menu"):
                await a.act(key, form)
        assert plugged.amp.keys == []
        plugged.amp.operate = True
        await a.act("operate", {"value": False})
        assert not plugged.amp.operate

    with_amplifier(tmp_path, test)


def test_one_press_is_one_key(tmp_path, plugged):
    async def test(a):
        plugged.amp.deaf = True
        for key, form in (("operate", {"value": True}), ("tune", {})):
            plugged.amp.keys.clear()
            await a.act(key, form)
            assert len(plugged.amp.keys) == 1 and "did not change" in a.note

    with_amplifier(tmp_path, test)


def test_an_unknown_type_is_only_read(tmp_path, plugged):
    plugged.amp.text = lambda: ",99K,S,R,A,1,05,1a,0r,L,0000, 0.00, 0.00, 0.0, 0.0,033,000,000,N,N,"

    async def test(a):
        assert a.panel()["status"]["known"] is False
        with pytest.raises(PluginError, match="only read"):
            await a.act("operate", {"value": True})
        assert plugged.amp.keys == []

    with_amplifier(tmp_path, test)


def test_switched_off_and_on(tmp_path, plugged):
    """The port stays open: opening it can switch the amplifier."""

    async def test(a):
        plugged.amp.on = False
        await until(lambda: not a.connected)
        assert a.panel()["old"] and "switched on" in a.problem
        with pytest.raises(PluginError, match="no connection"):
            await a.act("operate", {"value": False})
        await asyncio.sleep(0.3)
        plugged.amp.on = True
        await until(lambda: a.connected)
        assert len(plugged.opened) == 1 and plugged.amp.keys == [] and a.problem == ""

    with_amplifier(tmp_path, test)


def test_unplugged(tmp_path, plugged):
    async def test(a):
        plugged.ports, plugged.amp.gone = [], True
        await until(lambda: "not plugged in" in a.problem)
        await asyncio.sleep(0.3)
        assert sum("not plugged in" in line[-1] for line in a.panel()["log"]) == 1
        plugged.ports, plugged.amp.gone = [USB], False
        await until(lambda: a.connected)
        assert plugged.amp.keys == []

    with_amplifier(tmp_path, test)


def test_alarms_in_words(tmp_path, plugged):
    async def test(a):
        plugged.amp.warning, plugged.amp.alarm = "O", "S"
        await until(lambda: a.panel()["status"]["alarm"])
        s = a.panel()["status"]
        assert (s["warning"], s["alarm"]) == ("Overheating", "SWR exceeds the limits")
        assert any("Alarm: SWR" in line[-1] for line in a.panel()["log"])

    with_amplifier(tmp_path, test)


def test_wrong_settings(tmp_path):
    async def main():
        a = Amplifier(tmp_path / "amplifier.json", None, lambda: "")
        for form in ({"on": 1}, {"on": True}, {"port": 5}, {"baud": 1}, {"on": True, "port": "x" * 300}):
            with pytest.raises(PluginError):
                await a.change(form)
        with pytest.raises(PluginError, match="off"):
            await a.act("operate", {"value": True})

    asyncio.run(main())


def test_on_the_web(tmp_path, plugged):
    async def test(app, browser, path):
        for request in (("/api/amplifier", {}), ("/api/amplifier/do", {"do": "tune"})):
            assert (await browser(*request))[0] in (401, 403)
        await browser("/api/login", {"code": app.code})
        assert (await browser("/api/amplifier/do", {"do": "tune"}))[0] == 409  # off
        known = (await browser("/api/plugins", {"plugin": "amplifier", "on": True, "port": PORT}))[1]["plugins"]
        assert next(p for p in known if p["key"] == "amplifier")["on"]
        await until(lambda: app.amplifier.connected)
        assert {"key": "amplifier", "title": "Amplifier", "kind": "amplifier"} in (await browser("/api/state"))[1]["plugins"]
        assert (await browser("/api/amplifier/do", {"do": "power"}))[1]["status"]["level"] == "MID"
        assert (await browser("/api/amplifier", {}))[1]["log"]

    with_app(tmp_path, test, "")
