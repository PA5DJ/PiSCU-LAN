"""End to end: client and emulator talking UDP on localhost, simulated radio."""

import asyncio
import random
import socket

import pytest

from piscu_lan.cat import SimulatedRadio
from piscu_lan.client import LoginError, ScuLanClient
from piscu_lan.protocol import Channel, MsgType, encode
from piscu_lan.server.ptt import PttConfig
from piscu_lan.server.session import Account, SessionConfig, SessionEnded, SessionStarted
from piscu_lan.server.udp import ScuLanServer, ServerConfig


def free_base_port() -> int:
    """Four consecutive free UDP ports on localhost."""
    rng = random.Random()
    for _ in range(50):
        base = rng.randrange(20000, 60000)
        socks = []
        try:
            for i in range(4):
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                socks.append(s)
                s.bind(("127.0.0.1", base + i))
            return base
        except OSError:
            continue
        finally:
            for s in socks:
                s.close()
    raise RuntimeError("no free ports")


def make_server(base: int, **kw) -> tuple[ScuLanServer, SimulatedRadio]:
    session_kw = {k: kw.pop(k) for k in ("timeout", "ptt") if k in kw}
    tx_audio = kw.pop("tx_audio", None)
    cfg = ServerConfig(
        session=SessionConfig(accounts=(Account("op", "secret123"),), **session_kw),
        bind="127.0.0.1",
        base_port=base,
        tick_interval=0.05,
        **kw,
    )
    radio = SimulatedRadio(latency=0.002)
    return ScuLanServer(cfg, radio, first_session_id=0x30, tx_audio=tx_audio), radio


def client(base: int, **kw) -> ScuLanClient:
    kw.setdefault("username", "op")
    kw.setdefault("password", "secret123")
    return ScuLanClient("127.0.0.1", base, step_delay=0, timeout=1.0, **kw)


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 15))


def test_login_and_cat_roundtrip():
    async def main():
        base = free_base_port()
        server, radio = make_server(base)
        async with server:
            async with client(base) as c:
                assert c.session_id == 0x30
                assert c.capabilities == bytes.fromhex("0125013f51")
                assert await c.query("FA;") == "FA014074000;"
                c.send_cat("FA007074000;")
                await asyncio.sleep(0.05)
                assert await c.query("FA;") == "FA007074000;"
                assert await c.query("ID;") == "ID0761;"
                assert await c.query("ZZ;") == "?;"
        return server, radio

    server, radio = run(main())
    # Each command reached the radio once, although the client sent it twice.
    # (TX0/MX0/TX are the server's own startup safety check.)
    from_client = [c for c in radio.received if c[:2] not in ("TX", "MX")]
    assert from_client[:4] == ["FA;", "FA007074000;", "FA;", "ID;"]
    assert radio.received.count("FA007074000;") == 1
    # Closing the server ends the session and unkeys the radio.
    assert isinstance(server.events[0], SessionStarted)
    assert server.events[-1] == SessionEnded(0x30, "server shutdown")
    assert radio.received[-1] == "TX0;"


def test_wrong_password_gets_no_answer():
    async def main():
        base = free_base_port()
        server, _ = make_server(base)
        async with server:
            with pytest.raises(LoginError):
                await client(base, password="nope").connect()
        return server

    assert run(main()).events == []


def test_session_times_out_without_keepalives():
    async def main():
        base = free_base_port()
        server, radio = make_server(base, timeout=0.3)
        async with server:
            c = client(base, keepalive_interval=0.1)
            await c.connect()
            await asyncio.sleep(0.5)
            assert server.sessions.session is not None  # keepalives keep it alive
            await c.stop_keepalives()
            await asyncio.sleep(0.6)
            assert server.sessions.session is None
            await c.close()
        return server, radio

    server, radio = run(main())
    assert SessionEnded(0x30, "timeout") in server.events
    assert "TX0;" in radio.received


def test_second_client_takes_over():
    async def main():
        base = free_base_port()
        server, _ = make_server(base)
        async with server:
            async with client(base) as a, client(base) as b:
                assert (a.session_id, b.session_id) == (0x30, 0x31)
                assert await b.query("FA;") == "FA014074000;"
                # The old client's commands carry a stale session id: ignored.
                a.send_cat("FA021074000;")
                await asyncio.sleep(0.05)
                assert await b.query("FA;") == "FA014074000;"
        return server

    events = run(main()).events
    assert SessionEnded(0x30, "replaced by new login") in events


def test_meter_polling_reaches_client():
    async def main():
        base = free_base_port()
        server, _ = make_server(base, poll_commands=("RM1;", "SM0;"), poll_interval=0.05)
        async with server:
            async with client(base) as c:
                seen = set()
                for _ in range(10):
                    seen.add((await asyncio.wait_for(c.cat_responses.get(), 1))[:3])
                return seen

    assert {"RM1", "SM0"} <= run(main())


def test_invalid_datagrams_are_ignored():
    async def main():
        base = free_base_port()
        server, _ = make_server(base)
        async with server:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.sendto(b"garbage", ("127.0.0.1", base))
            s.sendto(encode(1, Channel.CTRL, MsgType.KEEPALIVE, b"\0\0\0\0")[:-1], ("127.0.0.1", base))
            s.close()
            await asyncio.sleep(0.05)
            async with client(base) as c:
                assert await c.query("FA;") == "FA014074000;"

    run(main())


def test_audio_and_scope_stream_to_client():
    from piscu_lan.audio import SimulatedAudio
    from piscu_lan.scope import SimulatedScope
    from piscu_lan.protocol.messages import scope_main_row

    async def main():
        base = free_base_port()
        cfg = ServerConfig(
            session=SessionConfig(accounts=(Account("op", "secret123"),)),
            bind="127.0.0.1",
            base_port=base,
        )
        server = ScuLanServer(cfg, SimulatedRadio(), audio=SimulatedAudio(seed=1), scope=SimulatedScope(seed=1))
        audio, scope = [], []
        async with server:
            await asyncio.sleep(0.1)  # sources run, nothing is sent without a client
            async with client(base) as c:
                c.on_audio = audio.append
                c.on_scope = scope.append
                await asyncio.sleep(1.0)
        return audio, scope

    audio, scope = run(main())
    assert 70 <= len(audio) <= 130  # ~100 packets/s
    assert 18 <= len(scope) <= 32  # ~25 frames/s
    assert all(len(f.pcm) == 640 and f.sample_rate == 16000 for f in audio)
    seqs = [f.frame_seq for f in audio]
    assert seqs == list(range(seqs[0], seqs[0] + len(seqs)))  # in order, none lost on localhost
    assert all(len(b) == 4096 and len(scope_main_row(b)) == 850 for b in scope)


# ------------------------------------------------------------------- transmit


def test_transmit_audio_reaches_the_sink(tmp_path):
    import wave

    from piscu_lan.audio import WavFileSink

    path = tmp_path / "tx.wav"
    chunks = [bytes([i]) * 640 for i in range(30)]

    async def main():
        base = free_base_port()
        server, radio = make_server(base, tx_audio=WavFileSink(path))
        async with server:
            async with client(base) as c:
                c.send_tx_audio(b"\xee" * 640)  # streams while receiving too
                await asyncio.sleep(0.05)
                await c.transmit(chunks)
                await asyncio.sleep(0.05)
                assert not radio.tx
        return radio

    assert "TX1;" in run(main()).received
    with wave.open(str(path)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 2, 2)
        assert w.readframes(10**6) == b"\xee" * 640 + b"".join(chunks)


def test_radio_is_unkeyed_when_client_disappears():
    async def main():
        base = free_base_port()
        server, radio = make_server(base, ptt=PttConfig(link_timeout=0.3))
        async with server:
            c = client(base, keepalive_interval=0.1)
            await c.connect()
            c.send_cat("TX1;")
            await asyncio.sleep(0.5)
            assert radio.tx  # keepalives keep the transmission going
            await c.stop_keepalives()
            await asyncio.sleep(0.5)
            assert not radio.tx
            assert server.sessions.session is not None  # only the transmission ended
            await c.close()

    run(main())


def test_radio_left_keyed_is_unkeyed_at_startup():
    async def main():
        server, radio = make_server(free_base_port())
        radio.tx = True
        async with server:
            await asyncio.sleep(0.2)
            assert not radio.tx
        return radio

    # Confirmed by the radio, so sent once (and not again at shutdown: no session).
    assert run(main()).received == ["TX0;", "MX0;", "TX;"]
