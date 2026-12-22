"""The SWR guard: a warning while transmitting, and a countdown that ends the panel's transmission."""

import asyncio
import json
import re

import pytest

from piscu_lan.config import parse
from piscu_lan.rig.models import SWR_LIMIT
from piscu_lan.rig.swr import CLEAR, SwrWatch
from piscu_lan.web import audio as web_audio
from piscu_lan.web import rig as web_rig

from test_web import ACCOUNT, build, free_udp_base, with_app
from test_websocket import Client

HIGH, LOW = SWR_LIMIT + 40, 30


def test_one_high_reading_is_no_warning():
    w = SwrWatch()
    assert not w.reading(HIGH, 100)
    assert not w.reading(LOW, 100)
    assert not w.reading(HIGH, 100)
    assert w.reading(HIGH, 100) and w.worst == HIGH


def test_a_pause_in_speech_does_not_end_the_warning():
    w = SwrWatch()
    w.reading(HIGH, 100), w.reading(HIGH, 100)
    for _ in range(20):
        assert w.reading(0, 0)  # no power: says nothing about the antenna
    for _ in range(CLEAR - 1):
        assert w.reading(LOW, 100)
    assert not w.reading(LOW, 100)


def with_panel(tmp_path, monkeypatch, body, stop_after=1.0):
    """``body(app, radio, link, until)`` with the panel in control of a simulated radio."""
    monkeypatch.setattr(web_rig, "METER_INTERVAL", 0.03)
    monkeypatch.setattr(web_rig, "GROUP_PAUSE", 0.01)
    monkeypatch.setattr(web_rig, "STOP_AFTER", stop_after)

    async def test(app, browser, path):
        await browser("/api/login", {"code": app.code})
        cfg = {"radio": {"port": "simulate"}, "network": {"base_port": free_udp_base()}, "audio": {"tx": "wav", "tx_wav": "x.wav"}}
        app.config = parse(ACCOUNT | cfg)
        app.server = build(app.config)
        await app.server.start()

        async def until(what, seconds=3.0):
            for _ in range(int(seconds / 0.01)):
                if what():
                    return
                await asyncio.sleep(0.01)
            raise AssertionError("not seen")

        try:
            app.rig.open("op")
            app.rig.start("op")
            await body(app, app.server.radio, app.rig, until, browser)
        finally:
            await app.rig.close("op")
            await app.server.stop()
            app.server = None

    with_app(tmp_path, test, "")


def test_a_held_transmission_is_stopped_and_stays_off(tmp_path, monkeypatch):
    async def body(app, radio, link, until, browser):
        radio.swr = HIGH
        listener = app.audio.join()

        async def hold():  # what the page does with the key held
            while True:
                try:
                    app.audio.ptt(listener, True)
                except web_audio.Refused:
                    refused.append(1)
                await asyncio.sleep(0.02)

        refused = []
        holding = asyncio.create_task(hold())
        try:
            await until(lambda: link.swr and link.swr["left"] is not None)
            assert app.server.sessions.ptt.keyed and not link.swr["stopped"]
            await until(lambda: link.swr and link.swr["stopped"])
            assert not app.server.sessions.ptt.keyed
            await asyncio.sleep(0.4)  # still held: not on the air again
            assert refused and not app.server.sessions.ptt.keyed and not radio.tx and link.swr["stopped"]
        finally:
            holding.cancel()
        # Released and pressed again, with a good antenna: on the air, the message is gone.
        app.audio.ptt(listener, False)
        radio.swr = LOW
        assert app.audio.ptt(listener, True)
        await until(lambda: link.swr is None)
        app.audio.leave(listener)

    with_panel(tmp_path, monkeypatch, body)


def test_releasing_or_a_good_swr_ends_the_countdown(tmp_path, monkeypatch):
    async def body(app, radio, link, until, browser):
        server = app.server
        for end in ("release", "good"):
            radio.swr = HIGH
            server.web_ptt(True)
            await until(lambda: link.swr and link.swr["left"] is not None)
            if end == "release":
                server.web_ptt(False)
            else:
                radio.swr = LOW
                monkeypatch.setattr(radio._rng, "randint", lambda a, b: b)  # with power
            await until(lambda: link.swr is None)
            assert link._swr_stop is None and server.sessions.ptt.keyed == (end == "good")
            server.web_ptt(False)

    with_panel(tmp_path, monkeypatch, body, stop_after=30)


@pytest.mark.parametrize("what", ["tune", "radio"])
def test_a_tune_is_left_alone_and_the_radios_own_ptt_only_warned(tmp_path, monkeypatch, what):
    async def body(app, radio, link, until, browser):
        plain = radio.execute

        def execute(cmd):
            if what == "radio" and cmd == "TX;":
                return "TX2;"
            if what == "tune" and cmd == "AC;":
                return "AC002;"
            if re.fullmatch("RM6;", cmd):
                return f"RM6{HIGH}000;"
            return plain(cmd)

        radio.execute = execute
        if what == "tune":
            await until(lambda: link.state.values.get("tuner") == 2)
            app.server.web_ptt(True)
            await until(lambda: link.state.values.get("tx") == 1)
            await asyncio.sleep(0.4)
            assert link.swr is None and app.server.sessions.ptt.keyed
        else:
            await until(lambda: link.swr is not None)
            await asyncio.sleep(0.5)
            assert link.swr["left"] is None and not link.swr["stopped"]

    with_panel(tmp_path, monkeypatch, body, stop_after=0.2)


def test_the_page_is_told(tmp_path, monkeypatch):
    async def body(app, radio, link, until, browser):
        c, _ = await Client.open(app.port, "/api/ws/rig", browser.cookie)
        hello = json.loads((await c.receive())[1])
        assert hello["swr"] is None and hello["model"]["swr_limit"] == SWR_LIMIT
        radio.swr = HIGH
        app.server.web_ptt(True)
        seen = []
        for _ in range(100):
            swr = json.loads((await c.receive())[1]).get("swr")
            if swr:
                seen.append(swr)
                if swr["stopped"]:
                    break
        assert seen[0]["left"] is not None and seen[0]["value"] >= SWR_LIMIT and seen[-1]["stopped"]
        # Stop control clears it.
        link.stop()
        assert link.swr is None
        c.close()

    with_panel(tmp_path, monkeypatch, body)
