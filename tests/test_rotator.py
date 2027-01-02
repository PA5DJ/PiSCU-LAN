"""The rotator, against an interface that behaves as PathFinder."""

import asyncio
import json
import struct
from importlib.resources import files
from types import SimpleNamespace

import pytest

from piscu_lan.plugins import PluginError, Rotator, bcd, gs232, rotator
from piscu_lan.plugins.rotator import Settings, avoided, heading
from piscu_lan.web.http import Response

from fake_rotor import FakeRotor
from test_bcd import ARDUINO, RADIO
from test_plugins import until
from test_web import with_app


@pytest.fixture(autouse=True)
def plugged(monkeypatch):
    here = SimpleNamespace(ports=[ARDUINO, *RADIO], rotor=FakeRotor(), opened=[])

    def open_(device, baud):
        here.opened.append((device, baud))
        here.rotor.closed = False
        return here.rotor

    monkeypatch.setattr(bcd, "_all", lambda: here.ports)
    monkeypatch.setattr(gs232, "_open", open_)
    for name, value in {"RETRY": 0.05, "POLL": 0.01, "ANSWER": 0.1, "START_WAIT": 0.3, "HOLD": 0.3, "STALL": 0.6, "SETTLE": 0.15}.items():
        monkeypatch.setattr(rotator, name, value)
    return here


PORT = bcd._identity(ARDUINO)


def with_rotator(tmp_path, test, **form):
    async def main():
        air = SimpleNamespace(why="")

        async def on_air():
            await asyncio.sleep(0)
            return air.why

        r = Rotator(tmp_path / "rotator.json", on_air, lambda: "/dev/ttyUSB0")
        r.air = air
        r.start()
        try:
            await r.change({"on": True, "port": PORT} | form)
            await until(lambda: r.connected)
            await test(r)
        finally:
            await r.stop()
        assert r._task is None and r._port is None

    asyncio.run(main())


# ---------------------------------------------------------------- the protocol


@pytest.mark.parametrize("line, at", [
    ("AZ=123", (123, None)), ("AZ=123 EL=045", (123, 45)), ("AZ=123  EL=045", (123, 45)), ("+0123", (123, None)), ("+0123+0045", (123, 45)), ("+0450", (450, None)),
    ("AZ=451", None), ("?>", None), (">>ERROR<< AZ RANGE 0-359", None), ("+012", None), ("", None),
])  # fmt: skip
def test_positions(line, at):
    assert gs232.position(line) == at


def test_an_answer_in_pieces_and_with_noise(plugged):
    heard = []
    port = gs232.Port("x", 9600, heard.append)
    plugged.rotor.silent = True
    pieces = [b"\xff?>\r", b"\nAZ=1", b"2", b"3\r\n"]
    plugged.rotor.read = lambda size=1: pieces.pop(0) if pieces and not size == 0 else b""
    assert port.ask("C", 0.5) == (123, None) and len(heard) == 1
    assert port.ask("C", 0.05) is None


# ---------------------------------------------------------------- which way


def test_the_way_to_a_heading():
    s = Settings()
    assert heading(s, 350, 10) == 10 and heading(s, 10, 360) == 0
    wide = Settings(range=450)
    assert heading(wide, 350, 10) == 370 and heading(wide, 100, 10) == 10 and heading(wide, 400, 95) == 95
    assert heading(wide, 400, 90) == 450 and heading(wide, 50, 359) == 359


def test_the_sector_to_stay_out_of():
    s = Settings(avoid=True, avoid_from=350, avoid_to=20)
    assert [avoided(s, az) for az in (349, 350, 0, 20, 21, 380)] == [False, True, True, True, False, True]
    with pytest.raises(PluginError, match="in the sector"):
        heading(s, 100, 5)
    assert heading(s, 340, 30) == 30  # back round, over south
    assert heading(s, 10, 100) == 100  # out of it
    north = Settings(avoid=True, avoid_from=90, avoid_to=100)
    with pytest.raises(PluginError, match="the way to 180"):
        heading(north, 0, 180)
    # With the end stop in the south it goes over north.
    south = Settings(end=180, avoid=True, avoid_from=90, avoid_to=100)
    assert heading(south, 80, 200) == 200
    with pytest.raises(PluginError, match="the way"):
        heading(south, 80, 170)
    wide = Settings(range=450, avoid=True, avoid_from=200, avoid_to=210)
    assert heading(wide, 300, 45) == 405
    with pytest.raises(PluginError, match="the way"):
        heading(wide, 300, 120)


# ---------------------------------------------------------------- turning


@pytest.mark.parametrize("b", [True, False])
def test_to_a_heading(tmp_path, plugged, b):
    plugged.rotor.b = b

    async def test(r):
        assert r.panel()["az"] == 100 and plugged.opened == [("/dev/ttyACM0", 9600)]
        await r.go(150)
        assert r.panel()["doing"] == "to" and r.panel()["target"] == 150
        await until(lambda: not r.doing)
        assert r.az == 150 and plugged.rotor.wrote == ["M150"] and not r.note

    with_rotator(tmp_path, test)


def test_the_other_way_while_it_turns(tmp_path, plugged):
    async def test(r):
        await r.go(300)
        await until(lambda: r.az > 110)
        await r.go(50)  # PathFinder would only stop
        await until(lambda: not r.doing)
        assert r.az == 50 and plugged.rotor.wrote == ["M300", "S", "M050"]

    with_rotator(tmp_path, test)


def test_elevation(tmp_path, plugged):
    async def test(r):
        await r.go(120, 30)
        await until(lambda: not r.doing)
        assert (r.az, r.el) == (120, 30) and plugged.rotor.wrote == ["W120 030"]
        await r.turn("up", "a")
        await until(lambda: r.el > 35)
        await r.release("a")
        assert plugged.rotor.wrote[1:] == ["U", "S"] or plugged.rotor.wrote[1:] == ["S", "U", "S"]

    with_rotator(tmp_path, test, elevation=True)


def test_without_elevation(tmp_path, plugged):
    async def test(r):
        for doing in (r.go(120, 30), r.turn("up", "a"), r.go(361), r.go(-1), r.go("12"), r.go(True), r.turn("left", "a"), r.turn("cw", ""), r.turn("cw", None)):
            with pytest.raises(PluginError):
                await doing
        assert not plugged.rotor.wrote and r.panel()["el"] is None

    with_rotator(tmp_path, test)


def test_a_key_turns_as_long_as_it_is_held(tmp_path, plugged):
    async def test(r):
        await r.turn("cw", "a")
        for _ in range(12):  # longer than HOLD
            await asyncio.sleep(0.04)
            r.hold("a")
        assert r.doing == "cw" and plugged.rotor.turning == 1
        await r.release("a")
        assert not r.doing and plugged.rotor.turning == 0 and plugged.rotor.wrote == ["R", "S"]
        r.hold("a")
        await r.turn("cw", "a")  # comes too late
        await r.release("b")  # before its start
        await r.turn("ccw", "b")
        assert plugged.rotor.wrote == ["R", "S"] and not r.doing

    with_rotator(tmp_path, test)


def test_it_stops_when_the_page_is_gone(tmp_path, plugged):
    async def test(r):
        await r.turn("ccw", "a")
        await until(lambda: plugged.rotor.wrote == ["L", "S"])
        assert "not heard" in r.note and not r.doing and plugged.rotor.turning == 0

    with_rotator(tmp_path, test)


def test_the_other_key(tmp_path, plugged):
    async def test(r):
        await r.turn("cw", "a")
        await until(lambda: r.az > 105)
        await r.turn("ccw", "b")
        await r.release("a")  # the old one: this must not stop the new one
        await asyncio.sleep(0.1)
        assert r.doing == "ccw" and plugged.rotor.turning == -1 and plugged.rotor.wrote == ["R", "S", "L"]

    with_rotator(tmp_path, test)


# ---------------------------------------------------------------- stopping


def test_a_stop_drops_what_was_not_sent_yet(tmp_path, plugged):
    async def test(r):
        for start in (lambda: r.go(200), lambda: r.turn("cw", "x")):
            going = asyncio.create_task(start())
            await asyncio.sleep(0)  # it asks the radio
            await r.halt()
            await going
            assert not r.doing
        await asyncio.sleep(0.1)
        assert plugged.rotor.wrote == ["S", "S"] and plugged.rotor.turning == 0

    with_rotator(tmp_path, test, quiet=True)


def test_a_stop_does_not_wait_for_an_answer(tmp_path, plugged, monkeypatch):
    monkeypatch.setattr(rotator, "ANSWER", 2.0)

    async def test(r):
        await r.go(300)
        plugged.rotor.silent = True
        await asyncio.sleep(0.05)
        began = asyncio.get_running_loop().time()
        await r.halt()
        assert asyncio.get_running_loop().time() - began < 0.5 and plugged.rotor.wrote[-1] == "S"

    with_rotator(tmp_path, test)


def test_a_stop_that_cannot_be_sent(tmp_path, plugged):
    async def test(r):
        await r.go(300)
        plugged.rotor.no_stop = True
        with pytest.raises(PluginError, match="control box"):
            await r.halt()
        assert "control box" in r.panel()["note"]
        plugged.rotor.no_stop = False

    with_rotator(tmp_path, test)


def test_it_stops_when_it_is_stuck(tmp_path, plugged):
    plugged.rotor.stuck = True

    async def test(r):
        await r.go(300)
        await until(lambda: not r.doing)
        await until(lambda: plugged.rotor.wrote == ["M300", "S"])  # the note is there a moment earlier
        assert "does not turn" in r.note

    with_rotator(tmp_path, test)


def test_a_potentiometer_that_jumps_a_degree(tmp_path, plugged):
    plugged.rotor.stuck = True

    async def test(r):
        await r.go(300)
        for i in range(200):
            plugged.rotor.az = 100 + i % 2
            await asyncio.sleep(0.01)
            if not r.doing:
                break
        assert "does not turn" in r.note

    with_rotator(tmp_path, test)


def test_a_key_stops_at_the_sector(tmp_path, plugged):
    plugged.rotor.speed = 50  # or a busy computer lets it go on for the 10 degrees between

    async def test(r):
        await r.turn("cw", "a")
        while r.doing:
            r.hold("a")
            await asyncio.sleep(0.01)
        assert "sector" in r.note and 110 <= r.az < 130
        plugged.rotor.az = 126
        await until(lambda: r.az == 126)
        with pytest.raises(PluginError, match="sector"):
            await r.turn("cw", "b")
        with pytest.raises(PluginError, match="sector"):
            await r.go(200)
        await r.go(50)
        assert r.doing == "to"

    with_rotator(tmp_path, test, avoid=True, avoid_from=130, avoid_to=140)


def test_out_of_the_sector(tmp_path, plugged):
    async def test(r):
        await r.turn("cw", "a")
        for _ in range(30):
            r.hold("a")
            await asyncio.sleep(0.01)
        assert r.doing == "cw" and r.az > 120

    with_rotator(tmp_path, test, avoid=True, avoid_from=90, avoid_to=110)


def test_while_the_radio_transmits(tmp_path, plugged):
    async def test(r):
        r.air.why = "the radio is transmitting"
        for doing in (r.go(200), r.turn("cw", "a")):
            with pytest.raises(PluginError, match="transmitting"):
                await doing
        assert not plugged.rotor.wrote and r._press is None
        await r.change({"quiet": False})  # needs no new connection
        assert r.connected and len(plugged.opened) == 1
        await r.go(200)
        r.air.why = ""

    with_rotator(tmp_path, test, quiet=True)


# ---------------------------------------------------------------- the connection


def test_no_answer_is_not_north(tmp_path, plugged):
    async def test(r):
        await r.go(300)
        await until(lambda: r.az > 110)
        plugged.rotor.silent = True
        await until(lambda: r.misses)
        assert r.panel()["old"] and r.panel()["az"] > 110
        with pytest.raises(PluginError, match="where it is"):
            await r.go(50)
        await until(lambda: r.problem)
        assert plugged.rotor.wrote == ["M300", "S"] and "does not answer" in r.problem  # stopped before it was let go
        with pytest.raises(PluginError, match="no connection"):
            await r.go(50)
        plugged.rotor.silent = False
        await until(lambda: r.connected)
        assert len(plugged.opened) > 1 and not r.doing

    with_rotator(tmp_path, test)


def test_unplugged(tmp_path, plugged):
    async def test(r):
        plugged.ports, plugged.rotor.gone = RADIO, True
        await until(lambda: "not plugged in" in r.problem)
        await asyncio.sleep(0.3)  # it keeps trying, and says so once
        assert sum("not plugged in" in line[-1] for line in r.panel()["log"]) == 1
        with pytest.raises(PluginError, match="control box"):
            await r.act("stop", {})
        plugged.ports, plugged.rotor.gone = [*RADIO, ARDUINO], False
        await until(lambda: r.connected)

    with_rotator(tmp_path, test)


def test_it_stops_when_the_connection_ends(tmp_path, plugged):
    async def test(r):
        for end in (lambda: r.change({"on": False}), lambda: r.change({"range": 450})):
            await r.change({"on": True})
            await until(lambda: r.connected)
            plugged.rotor.wrote.clear()
            await r.go(300)
            await end()
            assert plugged.rotor.wrote == ["M300", "S"]
        plugged.rotor.wrote.clear()
        await until(lambda: r.connected)
        await r.go(300)

    with_rotator(tmp_path, test)
    assert plugged.rotor.wrote == ["M300", "S"] and plugged.rotor.closed


def test_the_radios_port_is_never_offered_or_opened(tmp_path, plugged):
    async def main():
        r = Rotator(tmp_path / "rotator.json", None, lambda: "/dev/ttyUSB0")
        assert [p["id"] for p in (await r.known())["ports"]] == [PORT]
        await r.change({"on": True, "port": bcd._identity(RADIO[0])})
        await until(lambda: "not plugged in" in r.problem)
        await r.stop()

    asyncio.run(main())
    assert not plugged.opened


@pytest.mark.parametrize("wrong", [{"on": 1}, {"port": ""}, {"port": 5}, {"baud": 300}, {"range": 400}, {"end": 90}, {"avoid_from": 360}, {"avoid_to": "1"}, {"avoid": True},
                                   {"locator": "ZZ99"}, {"presets": [["", 5]]}, {"presets": [["Japan", 360]]}, {"presets": ["Japan"]}, {"presets": [["x", 1]] * 13}])  # fmt: skip
def test_wrong_settings_are_refused(tmp_path, wrong):
    async def main():
        r = Rotator(tmp_path / "rotator.json", None)
        with pytest.raises(PluginError):
            await r.change({"on": True, "port": PORT} | wrong)
        assert r.settings == Settings() and not (tmp_path / "rotator.json").exists()

    asyncio.run(main())


@pytest.mark.parametrize("text", ["", "[]", "{", '{"range": 5}', '{"strange": 1}'])
def test_settings_that_cannot_be_read(tmp_path, text):
    (tmp_path / "rotator.json").write_text(text)
    assert Rotator(tmp_path / "rotator.json", None).settings == Settings()


def test_on_the_web(tmp_path, plugged):
    async def test(app, browser, path):
        for request in (("/api/rotator", {}), ("/api/rotator/do", {"do": "stop"})):
            assert (await browser(*request))[0] == 401
        await browser("/api/login", {"code": app.code})
        row = next(p for p in (await browser("/api/plugins"))[1]["plugins"] if p["key"] == "rotator")
        assert row["key"] == "rotator" and not row["on"] and row["ports"][0]["id"] == PORT
        assert (await browser("/api/rotator/do", {"do": "go", "az": 20}))[0] == 409
        status, answer = await browser("/api/plugins", {"plugin": "rotator", "on": True, "port": PORT})
        assert status == 200 and next(p for p in answer["plugins"] if p["key"] == "rotator")["on"]
        assert {"key": "rotator", "title": "Rotator"} in (await browser("/api/state"))[1]["plugins"]
        await until(lambda: app.rotator.connected)
        assert (await browser("/api/rotator/do", {"do": "turn", "way": "cw", "press": "p1"}))[1]["doing"] == "cw"
        assert (await browser("/api/rotator/do", {"do": "hold", "press": "p1"}))[0] == 200
        assert (await browser("/api/rotator/do", {"do": "release", "press": "p1"}))[1]["doing"] == ""
        assert (await browser("/api/rotator/do", {"do": "dance"}))[0] == 409
        assert (await browser("/api/rotator", {}))[1]["log"]
        await browser("/api/reset", {"confirm": True})
        assert not app.rotator.settings.on and not (path.parent / "rotator.json").exists()

    with_app(tmp_path, test, "")
    assert plugged.rotor.closed


def test_what_is_only_for_the_page(tmp_path, plugged):
    async def test(r):
        r._home = lambda: "JO21"
        assert r.panel()["home"] == "JO21"
        await r.go(300)
        await r.change({"locator": "jo22lo"})
        await r.act("presets", {"value": [[" Japan ", 35], ["VK", 75]]})
        p = r.panel()
        assert (p["home"], p["presets"]) == ("JO22LO", (("Japan", 35), ("VK", 75)))
        assert r.doing == "to" and len(plugged.opened) == 1  # it goes on turning
        assert Rotator(tmp_path / "rotator.json", None).settings == r.settings

    with_rotator(tmp_path, test)


def map_end(data):
    """Goes through the map as rotormap.js does, to where its last line ends."""
    at = 13 + struct.unpack_from("<I", data, 9)[0]
    for _ in ("coast", "borders"):
        lines = struct.unpack_from("<I", data, at)[0]
        at += 4
        for _ in range(lines):
            points = shift = 0
            while True:
                byte = data[at]
                at += 1
                points |= (byte & 127) << shift
                shift += 7
                if byte < 128:
                    break
            at += 4 * points
    return at


def test_openstreetmap_may_be_shown():
    head = Response(b"").encode().decode()
    assert "default-src 'self'; img-src 'self' data: https://tile.openstreetmap.org;" in head
    assert "Referrer-Policy" not in head  # OpenStreetMap wants to know which page asks


def test_the_map_is_there(tmp_path):
    async def test(app, browser, path):
        from piscu_lan.web.app import STATIC

        for name in ("/rotormap.js", "/worldmap.bin"):
            assert name in STATIC
        data = (files("piscu_lan.web") / "static" / "worldmap.bin").read_bytes()
        assert data[:5] == b"PFWM\x01"
        assert map_end(data) == len(data)  # complete: Git once changed line endings in it

    with_app(tmp_path, test, "")


def test_kept_over_a_restart(tmp_path, plugged):
    async def test(r):
        await until(lambda: r.connected)  # by itself

    with_rotator(tmp_path, test, range=450)
    assert json.loads((tmp_path / "rotator.json").read_text())["range"] == 450
    assert Rotator(tmp_path / "rotator.json", None).settings.on


def test_it_ends_while_it_stops_an_unplugged_rotator(tmp_path, plugged, monkeypatch):
    """The end of the program came just while a rotator that was pulled out was being stopped; it was missed, and the program never ended."""

    async def test(r):
        halt, halting = r.halt, asyncio.Event()

        async def slow(note=""):
            halting.set()
            await asyncio.sleep(0.05)
            await halt(note)

        monkeypatch.setattr(r, "halt", slow)
        await r.turn("cw", "a")

        def gone(*_):
            raise OSError("gone")

        monkeypatch.setattr(plugged.rotor, "read", gone)
        await asyncio.wait_for(halting.wait(), 2)
        task = r._task
        ending = asyncio.ensure_future(r.stop())
        await asyncio.wait([ending], timeout=1)
        assert task.done()

    with_rotator(tmp_path, test)
