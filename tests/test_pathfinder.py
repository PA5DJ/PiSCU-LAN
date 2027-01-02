"""The rotator behind PathFinder's TCP server, and a page with only the map."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from piscu_lan import panel
from piscu_lan.plugins import PluginError, Rotator, pathfinder, rotator

from fake_pathfinder import FakePathFinder
from fake_rotor import FakeRotor
from test_plugins import until


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    for name, value in {"RETRY": 0.05, "POLL": 0.01, "ANSWER": 0.1, "PUSHED": 0.1, "START_WAIT": 0.3, "HOLD": 0.3, "STALL": 0.6, "SETTLE": 0.15}.items():
        monkeypatch.setattr(rotator, name, value)
    monkeypatch.setattr(pathfinder, "CONNECT", 1.0)


def run(tmp_path, test, *, fake=None, connected=True, **form):
    async def main():
        async def on_air():
            return ""

        server = fake or FakePathFinder(FakeRotor())
        await server.start()
        r = Rotator(tmp_path / "rotator.json", on_air, lambda: "", tuned=lambda: {"hz": 14_200_000, "mode": "2"})
        try:
            await r.change({"on": True, "kind": "pathfinder", "host": "127.0.0.1", "tcp": server.port, "password": "secret"} | form)
            if connected:
                await until(lambda: r.connected)
            await test(r, server)
        finally:
            await r.stop()
            await server.stop()

    asyncio.run(main())


@pytest.mark.parametrize("command, words", [
    ("M005", ("GOTO 5",)), ("W120 045", ("GOTO 120", "GOTO_EL 45")), ("R", ("CW",)), ("L", ("CCW",)), ("U", ("UP",)), ("D", ("DOWN",)), ("S", ("STOP",))])  # fmt: skip
def test_the_commands(command, words):
    assert pathfinder.words(command) == words


def test_turning(tmp_path):
    async def test(r, server):
        assert (r.az, r.el, r.panel()["home"]) == (100, None, "JO22LO49")
        await r.go(140)
        await until(lambda: not r.doing)
        assert r.az == 140 and server.heard == ["GOTO 140"]
        await r.turn("ccw", "p1")
        await asyncio.sleep(0.2)
        await r.release("p1")
        assert r.doing == ""
        await until(lambda: server.heard[-1] == "STOP" and not server.rotor.turning)  # it comes over the network
        # A page that is gone.
        await r.turn("cw", "p2")
        await until(lambda: not r.doing)
        await until(lambda: server.heard[-1] == "STOP")
        assert "secret" not in json.dumps(r.panel()) + json.dumps(await r.known())

    run(tmp_path, test, fake=FakePathFinder(FakeRotor(speed=100)))


def test_elevation_is_what_the_server_says(tmp_path):
    async def test(r, server):
        assert r.panel()["elevation"] and r.el == 10
        with pytest.raises(PluginError, match="one at a time"):
            await r.go(150, 40)
        assert not server.heard
        await r.go(100, 40)
        await until(lambda: not r.doing)
        assert server.heard == ["GOTO 100", "GOTO_EL 40"] and (r.az, r.el) == (100, 40)

    run(tmp_path, test, fake=FakePathFinder(FakeRotor(el=10), elevation=True))


@pytest.mark.parametrize("fake, password, says", [
    ({}, "wrong", "refuses the password"), ({}, "", "asks for a password"), ({"full": True}, "secret", "too many connections")])  # fmt: skip
def test_it_does_not_let_us_in(tmp_path, fake, password, says):
    server = FakePathFinder(FakeRotor())
    server.full = fake.get("full", False)

    async def test(r, _):
        await until(lambda: says in r.problem)
        assert not r.connected and "wrong" not in json.dumps(r.panel())
        with pytest.raises(PluginError):
            await r.go(10)

    run(tmp_path, test, fake=server, connected=False, password=password)


def test_without_a_password(tmp_path):
    async def test(r, server):
        assert r.az == 100

    run(tmp_path, test, fake=FakePathFinder(FakeRotor(), password=""), password="")


def test_no_answer_is_not_north(tmp_path):
    """The server says 0 when the interface does not answer."""

    async def test(r, server):
        server.dead = True
        await until(lambda: r.misses or not r.connected)
        assert r.az != 0

    run(tmp_path, test)


def test_north_itself(tmp_path):
    async def test(r, server):
        await r.go(0)
        await until(lambda: not r.doing)
        assert r.az == 0 and r.connected

    run(tmp_path, test, fake=FakePathFinder(FakeRotor(az=30, speed=60)))


def test_the_network_fails_while_it_turns(tmp_path):
    async def test(r, server):
        await r.go(300)
        await until(lambda: server.heard)
        server.drop()
        await until(lambda: "may not have arrived" in r.note)
        await until(lambda: r.connected)  # again, and it does not turn by itself
        assert r.doing == "" and server.heard.count("GOTO 300") == 1

    run(tmp_path, test, fake=FakePathFinder(FakeRotor(speed=10)))


def test_the_password_goes_to_no_other_address(tmp_path):
    async def test(r, server):
        await r.change({"locator": "JO21"})
        assert r.settings.password == "secret" and (await r.known())["has_password"]
        await r.change({"host": "localhost"})
        assert r.settings.password == ""

    run(tmp_path, test)


@pytest.mark.parametrize("wrong", [{"kind": "usb"}, {"kind": []}, {"host": ""}, {"host": "a b"}, {"tcp": 0}, {"tcp": "7373"}, {"password": "a b"}, {"password": "a\r\nCW"}, {"password": None}])
def test_wrong_settings(tmp_path, wrong):
    async def main():
        r = Rotator(tmp_path / "rotator.json", None)
        with pytest.raises(PluginError):
            await r.change({"on": True, "kind": "pathfinder", "host": "127.0.0.1"} | wrong)
        assert not r.settings.on

    asyncio.run(main())


BEAM = {"name": " Beam ", "antenna": "beam", "ground": "average", "noise": "city", "bands": ["10m", "20m"], "turns": True, "gain": 6}


def test_the_beamwidth_of_an_older_version(tmp_path):
    """It was one for the rotator."""
    path = tmp_path / "rotator.json"
    path.write_text(json.dumps({"locator": "JO21", "beam": 35, "antennas": [BEAM, BEAM | {"name": "Other", "width": 20}]}))
    settings = Rotator(path, None).settings
    assert settings.locator == "JO21" and [a["width"] for a in settings.antennas] == [35, 20]


def test_only_the_map(tmp_path):
    async def main():
        r = Rotator(tmp_path / "rotator.json", None, tuned=lambda: {"hz": 7_100_000, "mode": "1"})
        await r.change({"on": True, "kind": "none"})
        assert r._task is None and r.active()
        for what in ({"do": "go", "az": 10}, {"do": "turn", "way": "cw", "press": "p"}):
            with pytest.raises(PluginError, match="no rotator"):
                await r.act(what["do"], what)
        await r.act("antennas", {"value": [BEAM]})
        p = r.panel(0, True)
        assert p["radio"] == {"hz": 7_100_000, "mode": "1"} and r.panel()["radio"] is None and p["kind"] == "none"
        assert p["antennas"] == ({"name": "Beam", "antenna": "beam", "ground": "average", "noise": "city", "power": 100, "cable": 1, "height": 10, "toward": 0, "gain": 6, "back": 20, "loss": 3, "width": 60,
                                  "bands": ["20m", "10m"], "turns": True},)
        assert Rotator(tmp_path / "rotator.json", None).settings == r.settings

    asyncio.run(main())


@pytest.mark.parametrize("wrong", [
    [{}], [None], "x", [BEAM, BEAM | {"name": "BEAM"}], [BEAM | {"name": " "}], [BEAM | {"antenna": "yagi"}], [BEAM | {"bands": []}], [BEAM | {"bands": ["160m"]}], [BEAM | {"bands": [[]]}], [BEAM | {"turns": 1}],
    [BEAM | {"gain": 26}], [BEAM | {"width": 0}], [BEAM | {"width": 361}], [BEAM | {"width": "60"}], [BEAM | {"power": float("nan")}], [BEAM | {"height": "10"}], [BEAM | {"noise": 1}], [BEAM | {"name": f"b{i}"} for i in range(21)]])  # fmt: skip
def test_wrong_antennas(tmp_path, wrong):
    async def main():
        with pytest.raises(PluginError):
            await Rotator(tmp_path / "rotator.json", None).act("antennas", {"value": wrong})

    async def on():
        r = Rotator(tmp_path / "rotator.json", None)
        await r.change({"on": True, "kind": "none"})
        with pytest.raises(PluginError):
            await r.act("antennas", {"value": wrong})
        assert r.settings.antennas == ()

    asyncio.run(main())
    asyncio.run(on())


def test_temperatures(tmp_path):
    (tmp_path / "zone").write_text("57312\n")
    for i, (name, files) in enumerate({"cpu_thermal": {"temp1_input": "57312"}, "rp1_adc": {"temp1_input": "49800"}, "pwmfan": {"fan1_input": "0"}}.items()):
        (at := tmp_path / f"hwmon{i}").mkdir()
        (at / "name").write_text(name + "\n")
        for file, text in files.items():
            (at / file).write_text(text + "\n")
    assert panel.temperatures(tmp_path / "zone", tmp_path) == {"temperatures": [("Processor", 57.3), ("I/O chip (RP1)", 49.8)], "own_fan": 0}
    assert panel.temperatures(tmp_path / "none", tmp_path / "none") == {"temperatures": [], "own_fan": None}


def test_what_the_radio_is_tuned_to():
    from piscu_lan.web.rig import RigLink

    sent = []
    server = SimpleNamespace(user="", cat_from_web=lambda text: sent.append(text) or True, radio=None)
    rig = RigLink(lambda: server, lambda: "FTDX10")
    rig.attach = lambda: None
    rig._attached = server
    assert rig.tuned() is None
    rig.state.values |= {"vfo": 0, "split": 1, "freq_a": 1, "freq_b": 21_200_000, "mode0": "3"}
    assert rig.tuned() == {"hz": 21_200_000, "mode": "3"} and len(sent) == 2  # it was asked once
