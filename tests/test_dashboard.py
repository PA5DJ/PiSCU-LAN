"""The plugin that feeds the HAM4LIFE dashboard, with a website that is not there. Nothing goes to the real one."""

import asyncio
import json
import urllib.parse
from types import SimpleNamespace

import pytest
from test_plugins import until
from test_web import with_app

from piscu_lan.plugins import Dashboard, PluginError, dashboard
from piscu_lan.web.logbook import Logbook

KEY = "h4l-secret&1"
FORM = {"on": True, "feed": "portable", "api_key": KEY}


@pytest.fixture(autouse=True)
def site(monkeypatch):
    there = SimpleNamespace(got=[], urls=[], answer=(200, "", '{"success":true,"data":{"saved":true}}'))

    def fetch(url, body, headers):
        there.urls.append(url)
        there.got.append(dict(urllib.parse.parse_qsl(body.decode(), keep_blank_values=True)))
        if isinstance(there.answer, Exception):
            raise there.answer
        return there.answer

    monkeypatch.setattr(dashboard, "fetch", fetch)
    monkeypatch.setattr(dashboard, "LOOK", 0.01)
    return there


def with_dashboard(tmp_path, test, form=FORM):
    async def main():
        seen = {"hz": 14_074_000, "band": "20m", "mode": "FT8", "radio": "FTDX10", "heard": 1.0, "station": "PA5DJ", "operator": "", "locator": "JO21", "location": "Shack", "last": ""}

        async def look():
            return None if seen["hz"] is None else dict(seen)

        d = Dashboard(tmp_path / "dashboard.json", look)
        d.start()
        assert d._task is None  # off until somebody switches it on
        try:
            await d.change(form)
            await test(d, seen)
        finally:
            await d.stop()

    asyncio.run(main())


def test_what_the_website_gets(tmp_path, site):
    async def test(d, seen):
        await until(lambda: d.sent)
        assert site.urls == ["https://dashboard.ham4life.com/?station_update=portable"]
        assert site.got == [{"freq": "14.074", "band": "20m", "mode": "FT8", "mycall": "PA5DJ", "opcall": "PA5DJ", "radio": "FTDX10", "radio_label": "FTDX10", "op_status": "",
                             "app": "PiSCU-LAN", "contestname": "", "locator": "JO21", "location": "Shack", "call": "", "api_key": KEY}]  # fmt: skip
        known = await d.known()
        assert known["status"]["ok"] and "ON AIR: 14.074 MHz, 20m, FT8, PA5DJ" in known["status"]["text"]
        assert known["has_key"] and KEY not in json.dumps(known) and KEY not in repr(d.settings)

    with_dashboard(tmp_path, test)
    assert Dashboard(tmp_path / "dashboard.json", None).settings.api_key == KEY


def test_when_it_sends(tmp_path, site, monkeypatch):
    async def test(d, seen):
        await until(lambda: d.sent)
        seen["hz"] = 7_010_000
        await asyncio.sleep(0.1)
        assert len(site.got) == 1  # not before the interval
        seen["last"] = "K1ABC"  # but a new QSO goes at once
        await until(lambda: len(site.got) == 2)
        assert (site.got[1]["call"], site.got[1]["freq"]) == ("K1ABC", "7.010")
        d._at -= 31
        await asyncio.sleep(0.1)
        assert len(site.got) == 2  # nothing changed
        d._at -= 31
        await until(lambda: len(site.got) == 3)  # or it would go OFF AIR
        seen["hz"] = 7_020_000
        d._at -= 31
        await until(lambda: len(site.got) == 4)

    with_dashboard(tmp_path, test)


@pytest.mark.parametrize("gone", [{"hz": None}, {"heard": 20.0}])
def test_a_radio_that_is_off_is_off_air(tmp_path, site, gone):
    async def test(d, seen):
        await until(lambda: d.sent)
        seen.update(gone)
        d._at -= 1000
        await until(lambda: "radio does not answer" in d.problem)
        await asyncio.sleep(0.05)
        assert len(site.got) == 1 and (await d.known())["status"]["ok"] is False
        seen.update({"hz": 14_000_000, "heard": 0.0})
        await until(lambda: len(site.got) == 2)
        assert d.problem == ""

    with_dashboard(tmp_path, test)


def test_what_is_left_out(tmp_path, site):
    async def test(d, seen):
        seen["last"] = "K1ABC"
        await until(lambda: d.sent)
        assert all(one["locator"] == one["location"] == one["call"] == "" for one in site.got)

    with_dashboard(tmp_path, test, FORM | {"place": False, "last": False})


@pytest.mark.parametrize("answer, why", [
    ((403, "", '{"success":false}'), "refuses"), ((429, "", ""), "too many"), ((302, "", ""), "no good answer"), ((200, "", "<html>"), "no good answer"),
    ((200, "", "[]"), "no good answer"), (OSError(KEY), "cannot be reached")])  # fmt: skip
def test_refused(tmp_path, site, answer, why, caplog):
    site.answer = answer

    async def test(d, seen):
        await until(lambda: why in d.problem)
        seen["last"] = "K1ABC"
        await asyncio.sleep(0.1)
        assert len(site.got) == 1 and not d.sent  # it waits
        assert KEY not in caplog.text and KEY not in d.problem
        site.answer = (200, "", '{"success":true}')
        await d.change({"interval": 10})  # other settings: at once
        await until(lambda: d.sent)
        assert d.problem == ""

    with_dashboard(tmp_path, test)


def test_the_address_is_fixed(tmp_path, site):
    async def test(d, seen):
        await d.change({"url": "https://example.com", "interval": 10})
        await until(lambda: d.sent)
        assert all(url.startswith("https://dashboard.ham4life.com/?") for url in site.urls)

    with_dashboard(tmp_path, test)
    path = tmp_path / "dashboard.json"
    kept = json.loads(path.read_text())
    assert "url" not in kept
    for url, key in (("https://dashboard.ham4life.com", KEY), ("https://example.com", "")):  # from when it could be changed
        path.write_text(json.dumps(kept | {"url": url}))
        old = Dashboard(path, None).settings
        assert (old.api_key, old.on, old.feed) == (key, bool(key), "portable")


def test_wrong_settings(tmp_path, site):
    async def main():
        d = Dashboard(tmp_path / "dashboard.json", None)
        for form in ({"on": True}, {"on": 1}, {"on": True, "feed": "a"}, {"feed": "a b"}, {"feed": "a&b=c"}, {"feed": 5},
                     {"api_key": "a b"}, {"interval": 1}, {"interval": True}, {"place": "yes"}):  # fmt: skip
            with pytest.raises(PluginError):
                await d.change(form)
        await d.forget()

    asyncio.run(main())
    assert site.got == []


@pytest.mark.parametrize("code, name", [("3", "CW"), ("7", "CW"), ("2", "USB"), ("9", "RTTY"), ("C", "DATA-U"), ("B", "FM"), ("E", "PSK"), ("", "")])
def test_names_of_the_modes(code, name):
    assert dashboard.mode_name(code) == name


def test_the_last_callsign(tmp_path):
    book = Logbook(tmp_path / "logbook.db")
    book.open()
    assert book.last("2000") == ""
    book.create({"name": "Test", "station": "PA5DJ", "locator": "JO21"})
    for call, start in (("K1ABC", "2027-01-02 10:00:00"), ("G4ABC", "2027-01-02 09:00:00")):
        book.add({"callsign": call, "start": start, "freq": 14_010_000, "mode": "CW"})
    assert book.last("2027-01-01 00:00") == "K1ABC" and book.last("2027-01-03 00:00") == ""
    book.close()


def test_on_the_web(tmp_path, site):
    async def test(app, browser, path):
        assert (await browser("/api/plugins", {"plugin": "dashboard", **FORM}))[0] in (401, 403)
        await browser("/api/login", {"code": app.code})
        app.rig.tuned = lambda: {"hz": 14_074_000, "mode": "C"}
        status, answer = await browser("/api/plugins", {"plugin": "dashboard", **FORM})
        assert status == 200 and KEY not in json.dumps(answer)
        row = next(p for p in answer["plugins"] if p["key"] == "dashboard")
        assert row["on"] and row["has_key"] and row["page"] is False
        await until(lambda: "radio does not answer" in app.dashboard.problem)
        app.rig._hear("FA014074000")
        await until(lambda: app.dashboard.sent)
        assert (site.got[0]["freq"], site.got[0]["band"], site.got[0]["mode"]) == ("14.074", "20m", "DATA-U")
        app.digi.mode = "FT8"
        assert (await app._on_dashboard())["mode"] == "FT8"
        app.digi.mode = ""
        assert all(p["key"] != "dashboard" for p in (await browser("/api/state"))[1]["plugins"])  # nothing in the menu

    with_app(tmp_path, test, "")
