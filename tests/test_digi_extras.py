"""PSK Reporter and the colours of the FT8 page."""

import asyncio
import struct
import time

import pytest

from piscu_lan.web import digi, digi_kinds, dxcc, pskreporter

from test_dxcc import CTY


def sets(packet):
    """{set number: its data} of a packet, with the lengths checked."""
    version, length = struct.unpack(">HH", packet[:4])
    assert (version, length) == (10, len(packet)) and len(packet) % 4 == 0
    found, at = {}, 16
    while at < length:
        number, size = struct.unpack(">HH", packet[at : at + 4])
        found[number] = packet[at + 4 : at + size]
        at += size
    assert at == length
    return found


def test_the_example_of_the_protocol():
    # The receiver record of https://pskreporter.info/pskdev.html.
    data = b"".join(pskreporter._text(t) for t in ("N1DQ", "FN42hn", "Homebrew v5.6"))
    assert pskreporter._set(0x9992, data).hex() == "99920020044e314451" "06464e3432686e" "0d486f6d65627265772076352e36" "0000"
    assert len(pskreporter.RECEIVER) == 0x24 and len(pskreporter.SENDER) == 0x44


def reporter():
    packets = []
    return pskreporter.Reporter(lambda sock, packet: packets.append(packet)), packets


def test_reports_go_together_and_not_too_often(monkeypatch):
    r, packets = reporter()
    now = [1000.0]
    monkeypatch.setattr(pskreporter.time, "monotonic", lambda: now[0])

    async def test():
        await r.tick("PA5DJ", "JO22TC")
        r.heard("K1ABC", "20m", 14_075_234, -12, "FT8", "FN42", 1_700_000_000.0)
        r.heard("K1ABC", "20m", 14_075_300, -10, "FT8", "FN42", 1_700_000_015.0)  # once an hour is enough
        r.heard("K1ABC", "40m", 7_075_234, -10, "FT8", "FN42", 1_700_000_015.0)
        await r.tick("PA5DJ", "JO22TC")
        assert not packets
        now[0] += 121
        await r.tick("PA5DJ", "")  # nobody's reports
        assert not packets
        await r.tick("PA5DJ", "JO22TC")
        assert len(packets) == 1 and r.state()["sent"] == 2 and r.state()["waiting"] == 0
        r.heard("W9XYZ", "20m", 14_075_000, 3, "FT4", "EN37", 1_700_000_100.0)
        now[0] += 299
        await r.tick("PA5DJ", "JO22TC")
        assert len(packets) == 1
        now[0] += 32
        await r.tick("PA5DJ", "JO22TC")
        assert len(packets) == 2

    asyncio.run(test())
    r.close()
    first, second = (sets(p) for p in packets)
    assert packets[0][16 : 16 + 0x68] == pskreporter.RECEIVER + pskreporter.SENDER
    assert first[0x9992].startswith(b"\x05PA5DJ\x06JO22TC") and b"PiSCU-LAN" in first[0x9992]
    assert first[0x9993].startswith(b"\x05K1ABC" + struct.pack(">Ibb", 14_075_234, -12, 0) + b"\x03FT8\x01\x04FN42" + struct.pack(">I", 1_700_000_000))
    assert b"W9XYZ" in second[0x9993]
    numbers = [struct.unpack(">I", p[8:12])[0] for p in packets]
    assert numbers == [1, 4] and packets[0][12:16] == packets[1][12:16]  # counts records; the same sender


def test_reports_wait_when_there_is_no_internet(monkeypatch):
    now, broken, sent = [1000.0], [True], []
    monkeypatch.setattr(pskreporter.time, "monotonic", lambda: now[0])

    def send(sock, packet):
        if broken[0]:
            raise OSError("no route")
        sent.append(packet)

    r = pskreporter.Reporter(send)

    async def test():
        for n in range(pskreporter.FULL):  # full: at once
            r.heard(f"K{n % 10}AB{chr(65 + n % 26)}", f"{n}m", 14_075_000, 0, "FT8", "FN42", 1.0)
        await r.tick("PA5DJ", "JO22")
        assert r.state()["problem"] and r.state()["waiting"] == pskreporter.FULL
        broken[0] = False
        await r.tick("PA5DJ", "JO22")
        assert len(sent) == 1 and len(sent[0]) < 1472 and not r.state()["problem"]
        r.heard("K1ABC", "20m", 1, 0, "FT8", "FN42", 1.0)
        r.forget()
        now[0] += 1000
        await r.tick("PA5DJ", "JO22")
        assert len(sent) == 1

    asyncio.run(test())
    r.close()


class Log:
    current = {"id": 1, "name": "Home", "station": "PA5DJ", "locator": "JO22TC"}
    version = 1
    worked = {("DL1ABC", "20m")}

    def stations(self):
        return [("DL1ABC", "20m", "JO62AA", "230")]


@pytest.mark.parametrize("changed, reported", [
    ({}, True), ({"text": "K1ABC DL9XYZ -10"}, False), ({"text": "CQ PA5DJ JO22"}, False), ({"text": "K1ABC <DL9XYZ> JO62"}, False),
    ({"unsure": True}, False), ({"on": False}, False), ({"mode": "1"}, False), ({"hz": 14_080_000}, False), ({"moved": 150.0}, False), ({"clock": False}, False),
])  # fmt: skip
def test_what_is_reported(monkeypatch, changed, reported):
    monkeypatch.setattr(digi.clock, "is_set", lambda: changed.get("clock", True))
    d = digi.Digi(lambda: None, rig=lambda: {"hz": changed.get("hz", 14_074_000), "mode": changed.get("mode", "C"), "why": ""}, log_=Log())
    d.kept["psk"], d._dial, d._moved = changed.get("on", True), 14_074_000, changed.get("moved", 0.0)
    found = {"text": changed.get("text", "CQ DL9XYZ JO62"), "snr": -7, "hz": 1234, "dt": 0.1, "unsure": changed.get("unsure", False)}
    d._heard_message("FT8", 100.0, found)
    assert d.psk._spots == ([("DL9XYZ", 14_075_234, -7, "FT8", "JO62", 100)] if reported else [])


def test_off_until_the_operator_wants_it():
    d = digi.Digi(lambda: None, log_=Log())
    assert d.state()["psk"] is False


def test_what_is_new():
    countries = dxcc.Countries(CTY, "DL,Fed. Rep. of Germany,230,EU,14,28,51,-10,-1,DA;\nPA,Netherlands,263,EU,14,27,52,-5,-1,PA;\n")
    w = digi_kinds.Worked([("DL1ABC", "20m", "JO62AA", ""), ("DL2ABC", "40m", "", "230")], countries)
    assert w.new("DL1ABC", "20m", "JO62") == []
    assert w.new("DL1ABC", "40m", "JO62") == ["call_band", "grid_band"]
    assert w.new("DL3ABC", "15m", "JO63") == ["dxcc_band", "cont_band", "cqz_band", "ituz_band", "call", "call_band", "grid", "grid_band"]
    assert w.new("PA3XYZ", "20m", "") == ["dxcc", "dxcc_band", "ituz", "ituz_band", "call", "call_band"]
    assert "cont" not in countries.about("PA3XYZ")  # that is for a logbook
    assert digi_kinds.Worked([], None).new("PA3XYZ", "20m", "") == ["call", "call_band"]


def test_the_colours_are_the_operators(tmp_path):
    async def test():
        d = digi.Digi(lambda: None, kept=tmp_path / "digi.json")
        first = d.state()["colours"]
        assert first[0][0] == "me" and {c[0] for c in first} == {"cq", "tx", "me", *(k + b for k in ("dxcc", "cont", "cqz", "ituz", "call", "grid") for b in ("", "_band"))}
        mine = [first[3], *first[:3], *first[4:]]
        mine[0] = [mine[0][0], False, "#123456", "#ffffff"]
        d._set({"colours": mine})
        await d.close()
        assert digi.Digi(lambda: None, kept=tmp_path / "digi.json").state()["colours"] == mine
        for wrong in (mine[1:], "red", [["me", True, "url(x)", "#000000"], *mine[1:]], [mine[0], mine[0], *mine[2:]]):
            d._set({"colours": wrong})
            assert d.state()["colours"] == first
        d._set({"colours": mine})
        d._set({"colours": []})
        assert d.state()["colours"] == first

    asyncio.run(test())


def test_the_colours_follow_the_logbook():
    async def test():
        d = digi.Digi(lambda: None, log_=Log())
        await d._read_worked()
        heard = {"text": "CQ DL1ABC JO62", "snr": 1, "hz": 1}
        d._rig = lambda: {"hz": 14_074_000, "mode": "C", "why": ""}
        assert d._heard_message("FT8", time.time(), heard)["kinds"] == [] and d._worked_version == 1

    asyncio.run(test())
