"""Making QSOs in FT8 and FT4: the messages, their sound, when it is sent and when it stops."""

import asyncio
import json
import math
import time
from array import array

import pytest

from piscu_lan import clock
from piscu_lan.web import digi, digi_tx, waterfall
from piscu_lan.web.audio import AudioHub, Refused
from piscu_lan.web.digi_qso import CQ, Qso, take_apart
from piscu_lan.web.digi_tx import RATE, WAVE, Tone, Wave, parse_code
from piscu_lan.web.logbook import Logbook

PI4 = "Raspberry Pi 4 Model B Rev 1.1"
FT8CODE = """    Message                               Decoded                             Err i3.n3
----------------------------------------------------------------------------------------------------
 1. HELLO WORLD 73                        HELLO WORLD 7                         *  0.0 Free text                   

Source-encoded message, 77 bits: 
00111100000000100000101100000001111000111000100111001100001110000010000000000

14-bit CRC: 
00011011100011

Channel symbols (79 tones):
  Sync               Data               Sync               Data               Sync
3140652 17001012002414114202505000164 3140652 16463723257133656453624257761 3140652
"""


def me(call="PA5DJ", grid="JO22TC"):
    q = Qso()
    q.me, q.grid = call, grid
    return q


@pytest.mark.parametrize("text, de, to, step, grid, report", [
    ("CQ K1ABC FN42", "K1ABC", "", 6, "FN42", ""), ("CQ DX K1ABC FN42", "K1ABC", "", 6, "FN42", ""),
    ("CQ POTA K1ABC/P FN42", "K1ABC/P", "", 6, "FN42", ""), ("CQ PJ4/K1ABC", "PJ4/K1ABC", "", 6, "", ""),
    ("PA5DJ K1ABC FN42", "K1ABC", "PA5DJ", 1, "FN42", ""), ("<PA5DJ> PJ4/K1ABC", "PJ4/K1ABC", "PA5DJ", 1, "", ""),
    ("PA5DJ K1ABC -07", "K1ABC", "PA5DJ", 2, "", "-07"), ("PA5DJ K1ABC R+03", "K1ABC", "PA5DJ", 3, "", "+03"),
    ("PA5DJ K1ABC RR73", "K1ABC", "PA5DJ", 4, "", ""), ("PA5DJ K1ABC RRR", "K1ABC", "PA5DJ", 4, "", ""),
    ("PA5DJ K1ABC 73", "K1ABC", "PA5DJ", 5, "", ""), ("<...> K1ABC RR73", "K1ABC", "...", 4, "", ""),
])  # fmt: skip
def test_messages_taken_apart(text, de, to, step, grid, report):
    heard = take_apart(text)
    assert (heard.de, heard.to, heard.step, heard.grid, heard.report) == (de, to, step, grid, report)


@pytest.mark.parametrize("text", ["", "TNX BOB 73 GL", "CQ", "HELLO WORLD"])
def test_no_station_in_it(text):
    assert take_apart(text) is None


def test_messages_with_unusual_callsigns():
    q = me()
    assert q.messages()[6] == "CQ PA5DJ JO22" and q.messages()[1] == ""
    q.cq, q.dx, q.sent = "DX", "PJ4/K1ABC", "-05"
    assert q.messages() == {
        1: "<PJ4/K1ABC> PA5DJ", 2: "<PJ4/K1ABC> PA5DJ -05", 3: "<PJ4/K1ABC> PA5DJ R-05", 4: "<PJ4/K1ABC> PA5DJ RR73",
        5: "<PJ4/K1ABC> PA5DJ 73", 6: "CQ DX PA5DJ JO22"}  # fmt: skip
    q = me("PJ4/PA5DJ")
    q.dx = "K1ABC"
    assert (q.messages()[1], q.messages()[2], q.messages()[4], q.messages()[6]) == (
        "<K1ABC> PJ4/PA5DJ", "K1ABC <PJ4/PA5DJ> -10", "<K1ABC> PJ4/PA5DJ RR73", "CQ PJ4/PA5DJ")  # fmt: skip


def test_answering_a_cq():
    q = me()
    q.answer(take_apart("CQ K1ABC FN42"), -12, 100.0)
    assert q.next() == "K1ABC PA5DJ JO22" and q.dx_grid == "FN42"
    assert not q.heard(take_apart("W9XYZ K1ABC -05"), -12, 1, True)  # it answered someone else
    assert q.heard(take_apart("PA5DJ K1ABC -07"), -12, 1, True)
    assert q.next() == "K1ABC PA5DJ R-12" and not q.complete
    assert q.heard(take_apart("PA5DJ K1ABC RR73"), -12, 1, True)
    assert q.next() == "K1ABC PA5DJ 73" and q.complete and q.received == "-07"


def test_calling_cq():
    q = me()
    assert q.next() == "CQ PA5DJ JO22"
    assert not q.heard(take_apart("PA5DJ K1ABC FN42"), 3, 1, False)  # the operator chooses
    assert q.heard(take_apart("PA5DJ K1ABC FN42"), 3, 1, True)
    assert not q.heard(take_apart("PA5DJ W9XYZ EN37"), 3, 1, True)  # the first one goes first
    assert q.next() == "K1ABC PA5DJ +03"
    assert q.heard(take_apart("PA5DJ K1ABC R-09"), 1, 1, True)
    assert q.next() == "K1ABC PA5DJ RR73" and q.complete
    q.logged = True
    q.close()  # sent
    assert q.next() == "" and q.step == CQ
    assert not q.heard(take_apart("PA5DJ W9XYZ EN37"), 3, 1, True)
    assert q.heard(take_apart("PA5DJ K1ABC R-09"), 1, 1, True) and q.next() == "K1ABC PA5DJ RR73"  # it missed ours
    assert q.heard(take_apart("PA5DJ K1ABC 73"), 1, 1, True) is False  # not after it is sent again
    q.close()
    assert q.heard(take_apart("PA5DJ K1ABC 73"), 1, 1, True) and q.next() == "CQ PA5DJ JO22"
    assert q.heard(take_apart("PA5DJ K1ABC R-09"), 1, 1, False) and q.next() == "K1ABC PA5DJ RR73"  # still not heard
    q.close()
    q.waiting = False
    assert q.heard(take_apart("PA5DJ K1ABC FN42"), 5, 1, True) and not q.logged and q.next() == "K1ABC PA5DJ +05"  # a new QSO


def test_the_encoder_tells_what_is_read():
    text, tones = parse_code(FT8CODE, 79)
    assert text == "HELLO WORLD 7" and len(tones) == 79 and tones[:7] == [3, 1, 4, 0, 6, 5, 2]
    with pytest.raises(ValueError):
        parse_code("nothing", 79)


@pytest.mark.parametrize("mode, spacing, seconds", [("FT8", 6.25, 12.64), ("FT4", 20.8333, 5.04)])
def test_the_sound(mode, spacing, seconds):
    n, _, count, _ = WAVE[mode]
    tones = [0] * count
    k = count // 2
    tones[k - 2 : k + 3] = [3] * 5
    wave = Wave(mode, tones, lambda: 1000, lambda: 10000)
    sound = array("h")
    while part := wave.read(320):
        sound += part
    assert len(sound) == round(seconds * RATE) == n * count
    assert max(sound[:20]) < 700 and max(map(abs, sound[-20:])) < 700 and 9900 < max(sound) <= 10000

    def level(at, hz):
        part = sound[at * n : (at + 1) * n]
        return 2 * math.hypot(sum(v * math.cos(2 * math.pi * hz * i / RATE) for i, v in enumerate(part)),
                              sum(v * math.sin(2 * math.pi * hz * i / RATE) for i, v in enumerate(part))) / n  # fmt: skip

    assert level(10, 1000) > 9500 and level(k, 1000 + 3 * spacing) > 9500 and level(k, 1000) < 600
    late = Wave(mode, tones, lambda: 1000, lambda: 10000, skip=5000)
    assert len(late.read(10**6)) == len(sound) - 5000


def test_a_row_of_the_waterfall():
    def tone(hz, top):
        return array("h", (round(top * math.sin(2 * math.pi * hz * i / 16000)) for i in range(waterfall.SIZE)))

    row = waterfall.row(tone(1500, 32767))
    assert len(row) == waterfall.BINS and row.index(max(row)) == 1500 / waterfall.HZ_PER_BIN
    assert max(row) - max(waterfall.row(tone(1500, 3277))) == 40  # 20 dB in steps of half a dB
    assert max(row) == 243 and row[50] < 60
    assert max(waterfall.row(array("h", bytes(2 * waterfall.SIZE)))) == 0


# ------------------------------------------------------------- on the air


class Ptt:
    keyed = False


class Radio:
    """Stands in for the server: notes when it is keyed and what it plays."""

    def __init__(self):
        self.sessions, self.sessions.ptt = type("S", (), {})(), Ptt()
        self.audio_listeners, self.keys, self.sound, self.user = [], [], b"", ""

    def web_ptt(self, on):
        if on != self.sessions.ptt.keyed:
            self.keys.append((on, time.time()))
        self.sessions.ptt.keyed = on
        return on

    def web_alive(self):
        pass

    def web_tx_audio(self, pcm):
        if self.sessions.ptt.keyed:
            self.sound += pcm


@pytest.fixture
def station(tmp_path, monkeypatch):
    """A Digi with a radio, a logbook, short slots and short messages."""
    monkeypatch.setitem(digi.MODES, "FT8", (2.0, ((1.0, ("-8",)),), 1))
    monkeypatch.setitem(digi.LATE, "FT8", 0.9)
    monkeypatch.setitem(WAVE, "FT8", (160, 2.0, 79, 20))  # 0.79 s
    monkeypatch.setattr(clock, "SYNCHRONIZED", tmp_path)
    radio, rig = Radio(), {"hz": 14_074_000, "mode": "C", "why": ""}
    log = Logbook(tmp_path / "logbook.db")
    log.open()
    log.create({"name": "Home", "station": "PA5DJ", "locator": "JO22TC"})
    d = digi.Digi(lambda: radio, tmp_path, lambda: PI4, hub=AudioHub(lambda: radio, lambda: rig["why"]),
                  rig=lambda: rig, log_=log, kept=tmp_path / "digi.json")  # fmt: skip
    d.jt9.parent.mkdir(parents=True)
    d.jt9.touch()
    d.sent = []

    async def encode(mode, text):
        d.sent.append(text)
        return [0] * 79

    d._encode = encode
    d.radio, d.rig, d.log = radio, rig, log
    yield d
    log.close()


async def until(true, seconds=8.0):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "it does not come"
        await asyncio.sleep(0.02)


def run(d, test):
    async def main():
        page = d.join()

        async def answer():  # what the browser does
            while True:
                page.alive = time.monotonic()
                await asyncio.sleep(0.2)

        answering = asyncio.create_task(answer())
        try:
            await d.command(page, {"mode": "FT8"})
            await test(page, answering)
        finally:
            answering.cancel()
            await d.close()
        assert not d.radio.sessions.ptt.keyed

    asyncio.run(main())


def hear(d, text, snr=-8, hz=700):
    d._heard_message("FT8", 0.0, {"text": text, "snr": snr, "hz": hz, "dt": 0.1})


def test_a_whole_qso(station):
    d = station

    async def test(page, _):
        now = time.time()
        await d.command(page, {"call": {"text": "CQ K1ABC FN42", "at": now // 2 * 2, "hz": 1234, "snr": -12}})
        first = d.kept["first"]
        assert first == (now // 2 % 2 == 1) and (d.kept["rx_hz"], d.kept["tx_hz"]) == (1234, 1234)
        await until(lambda: d.sending and d.radio.sessions.ptt.keyed)
        assert d.sending == "K1ABC PA5DJ JO22" and d.radio.sessions.ptt.keyed
        await until(lambda: not d.sending)
        on, off = d.radio.keys[0][1], d.radio.keys[1][1]
        slot = on // 2
        assert slot % 2 == (0 if first else 1) and on - slot * 2 == pytest.approx(0.28, abs=0.08)
        assert off - on == pytest.approx(0.79 + 0.28, abs=0.12)
        assert max(array("h", d.radio.sound)) == pytest.approx(7536, rel=0.02)  # -12 dB
        hear(d, "PA5DJ K1ABC -03")
        await until(lambda: d.sending == "K1ABC PA5DJ R-08" or d.sending == "K1ABC PA5DJ R-12")
        assert d.pending is None
        hear(d, "PA5DJ K1ABC RR73")
        await until(lambda: d.sending == "K1ABC PA5DJ 73")
        assert d.pending["callsign"] == "K1ABC" and d.pending["received"] == "-03" and d.pending["freq"] == "14075234"
        await until(lambda: not d.sending)
        assert not d.enabled and d.qso.step == CQ and d.qso.next() == "CQ PA5DJ JO22" and d.sent[0] == "K1ABC PA5DJ JO22"
        await d.command(page, {"log": d.pending | {"name": "Bob"}})
        qso = d.log.find()["qsos"][0]
        assert (qso["callsign"], qso["band"], qso["mode"], qso["locator"], qso["name"]) == ("K1ABC", "20m", "FT8", "FN42", "Bob")
        heard = d._heard_message("FT8", 0.0, {"text": "CQ K1ABC FN42", "snr": 1, "hz": 1})
        assert d.pending is None and (heard["de"], heard["new"], heard["country"]) == ("K1ABC", False, "")

    run(d, test)


def test_calling_cq_logs_by_itself(station):
    d = station

    async def test(page, _):
        await d.command(page, {"set": {"auto_log": True, "tx_hz": 1800}})
        await d.command(page, {"tx": 1})
        await until(lambda: d.sending == "CQ PA5DJ JO22")
        hear(d, "PA5DJ K1ABC FN42")
        hear(d, "PA5DJ W9XYZ EN37")
        assert d.kept["rx_hz"] == 700 and d.kept["tx_hz"] == 1800
        await until(lambda: d.sending == "K1ABC PA5DJ -08")
        hear(d, "PA5DJ K1ABC R-11")
        await until(lambda: d.sending == "K1ABC PA5DJ RR73", 9)
        await until(lambda: d.log.find()["count"] == 1)
        await until(lambda: not d.sending)
        assert d.enabled and d.qso.step == CQ and not d.qso.next()  # CQ is ready, but first K1ABC may repeat
        hear(d, "PA5DJ K1ABC 73")
        assert not d.enabled and d.pending is None and d.qso.next() == "CQ PA5DJ JO22"
        await until(lambda: d._keeping is None)
        assert json.loads(d._file.read_text())["auto_log"] is True

    run(d, test)


def test_logging_by_itself_with_and_without_qrz(station):
    d = station
    asked = []

    def look_up(call):
        asked.append(call)
        if call == "W9XYZ":
            raise ValueError("no answer")
        return {"name": "Bob", "locator": "FN42AB", "country": "United States"}

    async def test(page, _):
        d._look_up = look_up
        fields = {"callsign": "K1ABC", "locator": "FN42", "sent": "-08", "received": "-11", "mode": "FT8", "submode": "", "freq": "14075500",
                  "band": "20m", "start": "2026-12-30 12:00:00", "end": "2026-12-30 12:01:00"}  # fmt: skip
        await d._auto_log(dict(fields))
        assert asked == [] and d.log.find()["qsos"][0]["name"] == ""
        await d.command(page, {"set": {"qrz": True}})
        await d._auto_log(fields | {"callsign": "K2ABC"})
        await d._auto_log(fields | {"callsign": "W9XYZ"})  # no answer: logged all the same
        logged = {q["callsign"]: (q["name"], q["locator"], q["sent"]) for q in d.log.find()["qsos"]}
        assert logged == {"K1ABC": ("", "FN42", "-08"), "K2ABC": ("Bob", "FN42AB", "-08"), "W9XYZ": ("", "FN42", "-08")}

    run(d, test)


def test_the_page_that_sends_is_gone(station, monkeypatch):
    monkeypatch.setattr(digi, "DRIVER_GONE", 0.4)
    d = station

    async def test(page, answering):
        await d.command(page, {"tx": 1})
        await until(lambda: d.sending and d.radio.sessions.ptt.keyed)
        answering.cancel()  # the browser does not answer any more
        begin = time.monotonic()
        await until(lambda: not d.radio.sessions.ptt.keyed)
        off = time.monotonic() - begin
        await until(lambda: not d.enabled, 0.5)  # its task ends just after the PTT
        assert off < 1.0 and "does not answer" in d.why
        page.alive = time.monotonic()
        await d.command(page, {"tx": 1})
        d.leave(page)  # its socket closed
        assert not d.enabled and "closed" in d.why

    run(d, test)


def test_halt_and_the_guards_of_the_pi(station):
    d = station

    async def test(page, _):
        await d.command(page, {"tx": 1})
        await until(lambda: d.sending and d.radio.sessions.ptt.keyed)
        await d.command(page, {"halt": 1})
        assert not d.radio.sessions.ptt.keyed and not d.enabled and not d.sending
        d._last_sent = -1
        await d.command(page, {"tx": 1})
        await until(lambda: d.sending and d.radio.sessions.ptt.keyed)
        d.radio.sessions.ptt.keyed = False  # high SWR, or the longest transmission
        await until(lambda: not d.enabled)
        assert "stopped the transmission" in d.why
        for wrong, why in (({"why": "press Start control first"}, "Start control"), ({"mode": "2", "why": ""}, None), ({"mode": "3"}, "DATA-U")):
            d.rig.update(wrong)
            if why:
                with pytest.raises((Refused, ValueError), match=why):
                    await d.command(page, {"tx": 1})
        d.rig["mode"] = "C"
        d.log.remove_book(d.log.current["id"], "Home")
        with pytest.raises(ValueError, match="logbook"):
            await d.command(page, {"tx": 1})

    run(d, test)


def test_tuning_ends_by_itself(station, monkeypatch):
    monkeypatch.setattr(digi, "TUNE_TIME", 0.4)
    d = station

    async def test(page, _):
        await d.command(page, {"tune": 1})
        await until(lambda: d.tuning and d.radio.sessions.ptt.keyed)
        await until(lambda: not d.tuning)
        assert not d.radio.sessions.ptt.keyed
        await d.command(page, {"tune": 1})
        await until(lambda: d.radio.sessions.ptt.keyed)
        await d.command(page, {"tune": 0})
        assert not d.radio.sessions.ptt.keyed and not d.tuning

    run(d, test)


def test_another_message_while_sending(station, monkeypatch):
    d = station
    monkeypatch.setitem(digi.CHANGE, "FT8", 1.0)
    real = Wave.change
    changed = []
    monkeypatch.setattr(Wave, "change", lambda self, tones: (changed.append(self.at), real(self, tones)))

    async def test(page, _):
        await d.command(page, {"set": {"dx": "K1ABC", "sent": "-5"}})
        await d.command(page, {"tx": 1})
        await until(lambda: d.sending == "K1ABC PA5DJ JO22" and d.radio.sound)
        await d.command(page, {"set": {"step": 2}})
        await until(lambda: d.sending == "K1ABC PA5DJ -05")
        assert len(changed) == 1 and len(d.radio.keys) == 1  # in the same transmission
        assert [m["text"] for m in d.messages] == ["K1ABC PA5DJ JO22", "K1ABC PA5DJ -05"]
        monkeypatch.setitem(digi.CHANGE, "FT8", 0.0)
        d.qso.step = 3  # an answer that was decoded too late: the next slot
        await until(lambda: not d.sending)
        assert len(changed) == 1 and d.enabled and d.qso.next() == "K1ABC PA5DJ R-05"
        await until(lambda: d.sending == "K1ABC PA5DJ R-05")
        # What the operator chooses goes out at once, however late, and the whole of it in our next slot.
        await d.command(page, {"set": {"step": 5}})
        await until(lambda: d.sending == "K1ABC PA5DJ 73")
        assert len(changed) == 2 and len(d.radio.keys) == 3 and d.pending is None
        await until(lambda: not d.sending)
        assert d.enabled and d.qso.next() == "K1ABC PA5DJ 73"
        await until(lambda: d.sending == "K1ABC PA5DJ 73")
        await until(lambda: not d.enabled)
        assert len(changed) == 2

    run(d, test)


@pytest.mark.parametrize("same_slot", [True, False])
def test_another_station_while_sending(station, monkeypatch, same_slot):
    d = station
    monkeypatch.setitem(digi.CHANGE, "FT8", 0.0)

    async def test(page, _):
        await d.command(page, {"set": {"dx": "K1ABC", "sent": "-5"}})
        await d.command(page, {"tx": 1})
        await until(lambda: d.sending == "K1ABC PA5DJ JO22" and d.radio.sound)
        start = d.messages[-1]["at"]
        at = start - 2 if same_slot else start  # slots of 2 s in this test
        await d.command(page, {"call": {"text": "CQ W9XYZ EN37", "at": at, "hz": 900, "snr": -10}})
        if same_slot:  # the one on the air changes
            await until(lambda: d.sending == "W9XYZ PA5DJ JO22", 0.6)
            assert len(d.radio.keys) == 1
        else:  # that station sends now: off the air at once, and in the next slot to them
            await until(lambda: not d.sending, 0.6)
            assert len(d.radio.keys) == 2 and d.enabled
        await until(lambda: d.sending == "W9XYZ PA5DJ JO22" and d.messages[-1]["at"] > start)
        assert d.messages[-1]["at"] == start + (4 if same_slot else 2)

    run(d, test)


def test_the_operators_own_messages(station, monkeypatch):
    d = station
    monkeypatch.setitem(digi.CHANGE, "FT8", 1.0)

    async def test(page, _):
        q = d.qso
        await d.command(page, {"set": {"dx": "K1ABC", "sent": "-5"}})
        await d.command(page, {"tx": 1})
        await until(lambda: d.sending == "K1ABC PA5DJ JO22" and d.radio.sound)
        await d.command(page, {"message": {"step": 1, "text": " k1abc  pa5dj jo33 "}})  # on the air: it changes at once
        await until(lambda: d.sending == "K1ABC PA5DJ JO33")
        assert len(d.radio.keys) == 1 and d.state()["own"] == [1]
        await d.command(page, {"message": {"step": 2, "text": "K1ABC PA5DJ -01", "take": 1}})
        # Another report is the report: for R-01 and the log too.
        assert (q.step, q.sent, q.messages()[3], d.state()["own"]) == (2, "-01", "K1ABC PA5DJ R-01", [1])
        await d.command(page, {"message": {"step": 6, "text": "CQ TEST PA5DJ JO22"}})
        await d.command(page, {"message": {"step": 1, "text": ""}})
        assert q.messages()[1] == "K1ABC PA5DJ JO22" and q.messages()[6] == "CQ TEST PA5DJ JO22"
        await d.command(page, {"message": {"step": 4, "text": "K1ABC PA5DJ RRR"}})
        await d.command(page, {"set": {"dx": "W9XYZ"}})  # another QSO: standard again, but the CQ stays
        assert q.messages()[4] == "W9XYZ PA5DJ RR73" and d.state()["own"] == [6]
        await d.command(page, {"set": {"cq": "DX"}})
        assert q.messages()[6] == "CQ DX PA5DJ JO22"
        for wrong in ({"step": 7, "text": "X"}, {"step": 1}, {"step": 1, "text": "X" * 41}, {}):
            with pytest.raises(ValueError):
                await d.command(page, {"message": wrong})

        async def misfit(mode, text):
            raise ValueError("does not fit")

        monkeypatch.setattr(d, "_encode", misfit)
        with pytest.raises(ValueError, match="fit"):
            await d.command(page, {"message": {"step": 1, "text": "THIS IS MUCH TOO LONG"}})
        assert d.state()["own"] == []
        await d.command(page, {"halt": 1})

    run(d, test)


def test_the_sound_of_a_changed_message():
    old, new = [0] * 79, [5] * 79
    wave, whole = Wave("FT8", list(old), lambda: 1000, lambda: 10000), Wave("FT8", new, lambda: 1000, lambda: 10000)
    n, sound = 2560, wave.read(10 * 2560 + 7)
    wave.change(new)
    while part := wave.read(320):
        sound += part
    assert len(sound) == 79 * n and wave._tones[13:] == whole._tones[13:] and wave._tones[:13] == [0] * 13
    assert max(abs(a - b) for a, b in zip(sound[1000:], sound[1001:])) < 10000 * 2 * math.pi * 1040 / RATE  # no click


def spectrum(sound, hz):
    return 2 * math.hypot(sum(v * math.cos(2 * math.pi * hz * i / RATE) for i, v in enumerate(sound)),
                          sum(v * math.sin(2 * math.pi * hz * i / RATE) for i, v in enumerate(sound))) / len(sound)  # fmt: skip


@pytest.mark.parametrize("make", [lambda hz: Wave("FT8", [0] * 79, hz, lambda: 10000), lambda hz: Tone(hz, lambda: 10000, 12.64)])
def test_the_sound_moves_along(make):
    hz = [1000]
    wave = make(lambda: hz[0])
    sound = wave.read(16000)
    hz[0] = 1800
    for _ in range(50):
        sound += wave.read(320)
    assert len(sound) == 32000
    assert spectrum(sound[4000:12000], 1000) > 9500 and spectrum(sound[4000:12000], 1800) < 100
    assert spectrum(sound[20000:28000], 1800) > 9500 and spectrum(sound[20000:28000], 1000) < 100
    assert max(abs(a - b) for a, b in zip(sound[1000:], sound[1001:])) < 10000 * 2 * math.pi * 1840 / RATE  # no click


def test_enabled_in_the_middle_of_the_slot(station, monkeypatch):
    monkeypatch.setitem(digi.MODES, "FT8", (4.0, ((3.0, ("-8",)),), 1))
    monkeypatch.setitem(WAVE, "FT8", (640, 2.0, 79, 20))  # 3.16 s
    d = station

    async def test(page, _):
        await d.command(page, {"set": {"dx": "K1ABC", "step": 5}})  # 73, after which it stops
        await until(lambda: 1.5 < time.time() % 4 < 1.8)
        d._set({"first": int(time.time() // 4) % 2 == 0})
        pressed = time.time()
        await d.command(page, {"tx": 1})
        await until(lambda: d.sending)
        assert time.time() - pressed < 0.3
        await d.command(page, {"halt": 1})
        await d.command(page, {"tx": 1})  # and once more in the same slot
        await until(lambda: d.sending)
        assert time.time() - pressed < 0.8
        await until(lambda: not d.sending)
        assert time.time() % 4 < 3.99 and int(time.time() // 4) == int(pressed // 4)
        assert d.enabled and d.qso.next() == "K1ABC PA5DJ 73"  # half of it does not count
        await until(lambda: d.sending, 10)
        await until(lambda: not d.sending)
        assert not d.enabled and int(time.time() // 4) == int(pressed // 4) + 2

    run(d, test)


def test_the_delay_of_the_sound(station):
    d = station

    async def test(page, _):
        await d.command(page, {"set": {"tx_delay": 9000}})
        assert d.kept["tx_delay"] == 500
        await d.command(page, {"set": {"tx_delay": 400}})
        await until(lambda: 0.95 < time.time() % 2 < 1.2)
        await d.command(page, {"tx": 1})
        await until(lambda: d.sending and len(d.radio.sound) > 2 * 320 * 20)
        sound = array("h", d.radio.sound)
        assert not any(sound[:3200]) and any(sound[3200:3600])  # 0.2 s on top of what the way takes
        assert d.radio.keys[0][1] % 2 == pytest.approx(0.08, abs=0.06)  # so the message itself is on time

    run(d, test)


def test_moving_while_sending(station, monkeypatch):
    monkeypatch.setitem(WAVE, "FT8", (320, 2.0, 79, 20))  # long enough, 1.6 s, also when it begins late
    d = station

    async def test(page, _):
        await d.command(page, {"set": {"tx_hz": 1000, "rx_hz": 700}})
        await d.command(page, {"tx": 1})
        await until(lambda: d.sending and len(d.radio.sound) > 3200)
        await d.command(page, {"set": {"tx_hz": 1800, "rx_hz": 900}})
        assert not d._file.exists() or json.loads(d._file.read_text())["tx_hz"] != 1800  # not with every step of a drag
        at = len(d.radio.sound)
        await until(lambda: len(d.radio.sound) > at + 9600)
        sound = array("h", d.radio.sound[at + 1280 : at + 1280 + 8000])
        assert spectrum(sound, 1800) > 5 * spectrum(sound, 1000)
        assert d.sending and d.enabled and len(d.radio.keys) == 1 and d.kept["rx_hz"] == 900  # in the same transmission

    run(d, test)


@pytest.mark.parametrize(("kept", "db"), [({"level": 4}, -28), ({"level": 100}, 0), ({"level": 1}, -40), ({"level": 0}, -12), ({}, -12),
                                         ({"level": "x"}, -12), ({"level": 4, "tx_db": -20.5}, -20.5)])  # fmt: skip
def test_the_level_of_an_older_version(tmp_path, kept, db):
    (tmp_path / "digi.json").write_text(json.dumps(kept))
    assert digi.Digi(lambda: None, tmp_path, lambda: PI4, kept=tmp_path / "digi.json").kept["tx_db"] == db


def test_the_runaway_timeout(station):
    d = station

    async def test(page, _):
        for minutes, kept in ((0, 1), (99, 30), (2, 2)):
            await d.command(page, {"set": {"runaway": minutes}})
            assert d.kept["runaway"] == kept
        await d.command(page, {"tx": 1})
        await until(lambda: d.sending)
        d._news -= 110
        assert 1 <= d.left <= 10 and d.enabled
        await d.command(page, {"awake": 1})
        assert d.left > 118
        d._news -= 60
        hear(d, "K1ABC W9XYZ EN37")  # others on the band are no reason to go on
        assert d.left <= 60
        hear(d, "PA5DJ K1ABC FN42")  # an answer to our CQ is
        assert d.left > 118 and d.enabled
        d._news -= 121
        await until(lambda: not d.enabled)
        assert "runaway timeout" in d.why and not d.radio.sessions.ptt.keyed
        await d.command(page, {"tx": 1})  # the operator can go on
        assert d.enabled and d.why == ""
        await d.command(page, {"halt": 1})

    run(d, test)


def test_what_the_operator_fills_in(station):
    d = station

    async def test(page, _):
        await d.command(page, {"set": {"dx": "k1abc", "dx_grid": "fn42", "sent": "-3", "cq": "dx", "free": "tnx 73 gl"}})
        q = d.qso
        assert (q.dx, q.dx_grid, q.sent, q.step) == ("K1ABC", "FN42", "-03", 1) and q.messages()[5] == "TNX 73 GL"
        await d.command(page, {"set": {"step": 6}})
        assert q.step == CQ and q.next() == "CQ DX PA5DJ JO22"
        for wrong in ({"cq": "EUROPE"}, {"free": "x" * 14}, {"dx": "HELLO"}, {"step": 9}, {"x": 1}):
            with pytest.raises(ValueError):
                await d.command(page, {"set": wrong})
        await d.command(page, {"set": {"tx_hz": 9999, "tx_db": 3}})
        assert d.kept["tx_hz"] == digi.TX_HIGH and d.kept["tx_db"] == 0 and d._amplitude() == digi.digi_tx.TOP
        for db, kept in ((-28.3, -28.5), (-6, -6), (-99, -50)):
            await d.command(page, {"set": {"tx_db": db}})
            assert d.kept["tx_db"] == kept and type(d.kept["tx_db"]) is float
        assert d._amplitude() == pytest.approx(digi.digi_tx.TOP * 0.00316, rel=0.01)
        await d.command(page, {"set": {"dx": ""}})
        with pytest.raises(ValueError, match="DX call"):
            await d.command(page, {"set": {"step": 2}})

    run(d, test)


def test_a_message_that_does_not_fit_is_not_sent(tmp_path):
    import sys

    fake = tmp_path / "code.py"
    fake.write_text(f"print({FT8CODE!r})")
    d = digi.Digi(lambda: None, tmp_path, lambda: PI4)
    d.encoder = lambda program, text: [sys.executable, str(fake)]
    assert len(asyncio.run(d._encode("FT8", "HELLO WORLD 7"))) == 79
    for text in ("HELLO WORLD 73", "-t", ""):
        with pytest.raises(ValueError):
            asyncio.run(d._encode("FT8", text))


def test_the_waterfall_program(tmp_path):
    async def test():
        rows = []
        w = waterfall.Waterfall(rows.append)
        w.watch(True)
        await until(lambda: w._proc is not None)
        for _ in range(4):
            w.feed(bytes(2 * waterfall.STEP))
        await until(lambda: len(rows) == 4, 15)
        assert rows[0] == bytes(waterfall.BINS)
        await w.stop()
        assert w._proc is None

    asyncio.run(test())
