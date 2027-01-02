"""Rig control, FT8 / FT4 and the logbook, switched on and off as the plugins."""

import asyncio
import json

import pytest

from piscu_lan.web import digi
from test_web import with_app
from test_websocket import Client

SET_UP = "[[account]]\nusername = \"operator\"\npassword = \"a long password\"\n"


@pytest.fixture(autouse=True)
def pi4(monkeypatch):
    monkeypatch.setattr(digi, "fast_enough", lambda model: True)


def rows(answer):
    return {p["key"]: p for p in answer["plugins"]}


async def switch(browser, key, on):
    status, answer = await browser("/api/plugins", {"plugin": key, "on": on})
    return status, {k: p["on"] for k, p in rows(answer).items() if k in ("radio", "digi", "logbook")} if status == 200 else answer


def test_off_on_a_new_pi_and_ft8_brings_what_it_needs(tmp_path):
    async def test(app, browser, path):
        assert (await browser("/api/plugins", {"plugin": "digi", "on": True}))[0] == 401
        await browser("/api/login", {"code": app.code})
        state = (await browser("/api/state"))[1]
        assert (state["digi"], state["logbook"]) == (False, False) and app._syncing is None
        assert (await browser("/api/logbook", {"do": "books"}))[0] == 409
        assert "switched off" in app.digi.problem()
        with pytest.raises(ValueError, match="switched off"):
            await app.digi.set_mode("FT8")

        assert await switch(browser, "digi", True) == (200, {"radio": True, "logbook": True, "digi": True})
        state = (await browser("/api/state"))[1]
        assert (state["digi"], state["logbook"]) == (True, True) and not app._syncing.done()
        assert (await browser("/api/logbook", {"do": "books"}))[0] == 200
        assert "switched off" not in app.digi.problem()

        # The logbook stays as long as FT8 / FT4 needs it.
        status, answer = await switch(browser, "logbook", False)
        assert status == 400 and "needs it" in json.dumps(answer)
        assert (await switch(browser, "digi", "yes"))[0] == 400

        fields = {"name": "Home", "station": "PA0TST", "locator": "JO22TC"}
        assert (await browser("/api/logbook", {"do": "create", "fields": fields}))[0] == 200
        assert await switch(browser, "digi", False) == (200, {"radio": True, "logbook": True, "digi": False})
        assert await switch(browser, "logbook", False) == (200, {"radio": True, "logbook": False, "digi": False})
        assert app._syncing is None and app._uploading is None
        assert json.loads((tmp_path / "features.json").read_text()) == {"radio": True, "logbook": False, "digi": False}
        # Nothing is lost.
        assert await switch(browser, "logbook", True) == (200, {"radio": True, "logbook": True, "digi": False})
        assert (await browser("/api/logbook", {"do": "books"}))[1]["books"][0]["name"] == "Home"

    with_app(tmp_path, test, "", features=None)


def test_both_stay_on_where_piscu_lan_was_in_use_already(tmp_path):
    async def test(app, browser, path):
        assert app.features["digi"] and app.features["logbook"] and app.digi.offered

    with_app(tmp_path, test, SET_UP, features=None)


def test_what_was_chosen_stays_after_a_restart(tmp_path):
    async def test(app, browser, path):
        assert not app.features["digi"] and not app.features["logbook"] and app._uploading is None

    with_app(tmp_path, test, SET_UP, features=False)


def test_ft8_cannot_be_switched_on_where_it_cannot_work(tmp_path, monkeypatch):
    monkeypatch.setattr(digi, "fast_enough", lambda model: False)

    async def test(app, browser, path):
        await browser("/api/login", {"code": app.code})
        assert (await switch(browser, "digi", True))[0] == 400
        assert "Pi 4" in rows((await browser("/api/plugins"))[1])["digi"]["problem"]
        assert (await switch(browser, "logbook", True))[0] == 200

    with_app(tmp_path, test, "", features=None)


def test_switching_ft8_off_stops_it(tmp_path, monkeypatch):
    async def test(app, browser, path):
        await browser("/api/login", {"code": app.code})
        ended = []

        async def stop():
            ended.append(1)

        monkeypatch.setattr(app.digi, "stop", stop)
        assert (await switch(browser, "digi", False))[0] == 200 and ended

    with_app(tmp_path, test, "")


def test_without_plugins_it_is_an_scu_lan10(tmp_path):
    """The remote software finds all as it is, the web interface does not touch the radio."""

    async def test(app, browser, path):
        await browser("/api/login", {"code": app.code})
        for what in ("rig", "audio", "scope", "digi"):
            _, head = await Client.open(app.port, f"/api/ws/{what}", browser.cookie)
            assert " 409 " in head, what
        assert (await browser("/api/status"))[0] == 200
        assert await switch(browser, "radio", True) == (200, {"radio": True, "logbook": False, "digi": False})
        ws, head = await Client.open(app.port, "/api/ws/rig", browser.cookie)
        assert " 101 " in head and app.sockets
        # Switched off while a page is open: control ends, and the connection of that page too.
        stopped = []
        app.rig.stop = lambda: stopped.append(1)
        assert (await switch(browser, "radio", False))[0] == 200 and stopped
        for _ in range(100):
            if not app.sockets:
                break
            await asyncio.sleep(0.02)
        assert not app.sockets

    with_app(tmp_path, test, "", features=False)
