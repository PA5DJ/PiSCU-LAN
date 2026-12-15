"""Pauses in the sound, on the radio's side and on the network."""

import asyncio

from piscu_lan.cat import SimulatedRadio
from piscu_lan.client import ScuLanClient
from piscu_lan.config import parse
from piscu_lan.server import udp
from piscu_lan.server.gaps import GapMeter
from piscu_lan.server.udp import ScuLanServer

from test_web import ACCOUNT, free_udp_base


def test_counts_pauses_in_a_stream_only():
    g = GapMeter(0.06)
    for now in (0, 5, 6):  # keepalives
        g.packet(now, streaming=False)
    assert g.report() == ""
    for now in (7, 7.01, 7.02, 7.33):
        g.packet(now)
    assert g.report() == "1 pause, the longest 310 ms" and g.report() == ""
    g.packet(7.34, streaming=False)  # a keepalive in between changes nothing
    g.packet(7.5)
    g.packet(8.0)
    assert g.report() == "2 pauses, the longest 500 ms"
    g.stop()
    g.packet(99)
    assert g.report() == ""


def test_the_server_logs_them(caplog, monkeypatch):
    caplog.set_level("INFO")
    monkeypatch.setattr(udp, "REPORT_INTERVAL", 0.2)

    async def main():
        base = free_udp_base()
        cfg = parse({"network": {"bind": "127.0.0.1", "base_port": base}, **ACCOUNT})
        async with ScuLanServer(cfg.server, SimulatedRadio("FTDX10")) as server:
            server._on_audio_chunk(bytes(640))
            await asyncio.sleep(0.2)  # before the session: does not count
            async with ScuLanClient("127.0.0.1", base, "op", "x") as c:
                await c.query("ID;")
                server._on_audio_chunk(bytes(640))
                await asyncio.sleep(0.3)
                server._on_audio_chunk(bytes(640))
                await asyncio.sleep(0.9)

    asyncio.run(main())
    lines = [m for m in caplog.messages if "stuttered" in m]
    assert len(lines) == 1 and lines[0].startswith("sound from the radio stuttered: 1 pause, the longest 3"), lines
