"""Sound in the browser: RX audio over a web socket, and PTT with a dead man's switch."""

import asyncio
import dataclasses
import json
import struct

from piscu_lan.audio import SimulatedAudio
from piscu_lan.config import parse
from piscu_lan.server.session import SessionConfig, SessionManager, TxState
from piscu_lan.web import audio as web_audio

from test_web import ACCOUNT, build, free_udp_base, with_app
from test_websocket import Client


class Sink:
    def __init__(self):
        self.written = []

    async def start(self):
        pass

    async def stop(self):
        pass

    def write(self, pcm):
        self.written.append(pcm)


def test_web_ptt_goes_through_the_guard():
    sm = SessionManager(SessionConfig(accounts=()))
    assert sm.web_ptt(True, 0.0) == []  # not without the radio
    sm.web_take("dev", 0.0)
    actions = sm.web_ptt(True, 1.0)
    assert sm.ptt.keyed and TxState(True) in actions and any(getattr(a, "text", "") == "TX1;" for a in actions)
    sm.web_alive(3.0)
    assert sm.tick(3.2) == [] and sm.ptt.keyed  # still held
    sm.tick(6.0)  # nothing from the web for longer than link_timeout: the guard unkeys
    assert not sm.ptt.keyed
    sm.web_ptt(False, 7.0)
    sm.web_ptt(True, 8.0)
    assert sm.ptt.keyed
    released = sm.web_release(9.0)
    assert not sm.ptt.keyed and any(getattr(a, "text", "").startswith("TX0;") for a in released)


def test_sound_and_ptt_over_the_web_socket(tmp_path, monkeypatch):
    monkeypatch.setattr(web_audio, "DEAD_MAN", 0.3)

    async def test(app, browser, path):
        _, head = await Client.open(app.port, "/api/ws/audio")
        assert head.startswith("HTTP/1.1 401 ")
        await browser("/api/login", {"code": app.code})
        app.server = build(parse(ACCOUNT | {"radio": {"port": "simulate"}, "network": {"base_port": free_udp_base()}}))
        app.server.audio, app.server.tx_audio = SimulatedAudio(seed=1), Sink()
        await app.server.start()
        try:
            c, head = await Client.open(app.port, "/api/ws/audio", browser.cookie)
            assert head.startswith("HTTP/1.1 101 ")

            async def until(test, what=None):
                for _ in range(200):
                    op, data = await c.receive()
                    message = data if op == 0x2 else json.loads(data)
                    if test(message):
                        return message
                raise AssertionError(f"not seen: {what}")

            # RX: 20 ms of 16 kHz mono per message, the tone of channel 0.
            pcm = await until(lambda m: isinstance(m, bytes))
            samples = struct.unpack(f"<{len(pcm) // 2}h", pcm)
            assert len(samples) == 320 and max(samples) > 3000

            async def say(data):
                await c.send(0x1, json.dumps(data).encode())

            is_error = lambda m: isinstance(m, dict) and m["type"] == "error"  # noqa: E731
            await say({"ptt": 1})
            assert "Start control" in (await until(is_error))["text"]
            app.rig.start("op")
            await say({"ptt": 1})
            assert "transmit audio is off" in (await until(is_error))["text"]
            cfg = app.config
            app.config = dataclasses.replace(cfg, audio=dataclasses.replace(cfg.audio, tx="wav"))
            # Microphone audio before PTT is not used.
            await c.send(0x2, b"\x01\x00" * 320)
            await say({"ptt": 1})
            await until(lambda m: isinstance(m, dict) and m.get("type") == "ptt" and m["on"], "keyed")
            assert app.server.sessions.ptt.keyed and app.server.tx_audio.written == []
            await c.send(0x2, b"\x01\x00" * 320)
            for _ in range(50):
                await asyncio.sleep(0.01)
                if app.server.tx_audio.written:
                    break
            assert app.server.tx_audio.written[0] == b"\x01\x00\x00\x00" * 320  # stereo, channel 0
            # The key is not repeated: the dead man's switch unkeys.
            await until(lambda m: isinstance(m, dict) and m.get("type") == "ptt" and not m["on"], "unkeyed")
            assert not app.server.sessions.ptt.keyed
            # Keyed again, then the page closes: unkeyed.
            await say({"ptt": 0})
            await say({"ptt": 1})
            await until(lambda m: isinstance(m, dict) and m.get("type") == "ptt" and m["on"], "keyed again")
            c.close()
            for _ in range(50):
                await asyncio.sleep(0.02)
                if not app.server.sessions.ptt.keyed:
                    break
            assert not app.server.sessions.ptt.keyed
            # Stop control while keyed unkeys too.
            c2, _ = await Client.open(app.port, "/api/ws/audio", browser.cookie)
            await c2.send(0x1, json.dumps({"ptt": 1}).encode())
            for _ in range(50):
                await asyncio.sleep(0.02)
                if app.server.sessions.ptt.keyed:
                    break
            assert app.server.sessions.ptt.keyed
            app.rig.stop()
            assert not app.server.sessions.ptt.keyed
            c2.close()
        finally:
            await app.server.stop()
            app.server = None

    with_app(tmp_path, test, "")
