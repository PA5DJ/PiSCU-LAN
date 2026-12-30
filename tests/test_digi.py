"""FT8 and FT4: cutting the sound into slots, reading jt9's lines, and the web socket. jt9 itself is replaced."""

import asyncio
import json
import math
import sys
import time
from array import array

import pytest

from piscu_lan.web import digi
from piscu_lan.web.digi import MODES, RATE, Digi, Recorder, To12k, fast_enough, parse_line

from test_web import with_app
from test_websocket import Client

PI4 = "Raspberry Pi 4 Model B Rev 1.1"
FAKE_JT9 = """
import sys, wave
with wave.open(sys.argv[-1]) as w:
    assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (12000, 1, 2)
    seconds = w.getnframes() / 12000
low = int(sys.argv[sys.argv.index("-L") + 1])
print("000000 -10  0.3  700 ~  CQ K1ABC FN42                       ? a2")
print(f"000000   5 -0.1 {low + 100} ~  K1ABC W9XYZ {low}")
print(f"000000   5 -0.1 1000 ~  LENGTH {seconds:.1f}")
print("<DecodeFinished>   0   3        0")
"""


@pytest.mark.parametrize("model, fast", [
    (PI4, True), ("Raspberry Pi 400 Rev 1.0", True), ("Raspberry Pi 5 Model B Rev 1.0", True),
    ("Raspberry Pi 500 Rev 1.0", True), ("Raspberry Pi Compute Module 4 Rev 1.0", True),
    ("Raspberry Pi Compute Module 5 Rev 1.0", True), ("Raspberry Pi 3 Model B Plus Rev 1.3", False),
    ("Raspberry Pi Compute Module 3 Rev 1.0", False), ("Raspberry Pi Zero 2 W Rev 1.0", False), ("", False),
])  # fmt: skip
def test_only_a_pi_4_or_later(model, fast, tmp_path):
    assert fast_enough(model) is fast
    d = Digi(lambda: None, tmp_path, lambda: model)
    assert ("Raspberry Pi 4 or later" in d.problem()) is not fast


def test_lines_of_jt9():
    assert parse_line("000000 -24  2.0  339 ~  JO1COV YO7IUN KN24") == {
        "snr": -24, "dt": 2.0, "hz": 339, "text": "JO1COV YO7IUN KN24"}  # fmt: skip
    assert parse_line("0000   3 -0.4 1500 +  <K1ABC> W9XYZ R-05                 a1")["text"] == "<K1ABC> W9XYZ R-05"
    assert parse_line("000000 -21  0.1  900 ~  CQ K1ABC FN42                       ? a2")["text"] == "CQ K1ABC FN42"
    assert parse_line("<DecodeFinished>   0   3        0") is None


def tone(hz, seconds=1.0):
    return array("h", (round(10000 * math.sin(2 * math.pi * hz * i / 16000)) for i in range(round(16000 * seconds))))


def level(samples, hz):
    """The amplitude of one frequency at 12 kHz."""
    c = sum(v * math.cos(2 * math.pi * hz * i / RATE) for i, v in enumerate(samples))
    s = sum(v * math.sin(2 * math.pi * hz * i / RATE) for i, v in enumerate(samples))
    return 2 * math.hypot(c, s) / len(samples)


def test_conversion_to_12_khz():
    def convert(hz):
        convert, sound, out = To12k(), tone(hz), array("h")
        for i in range(0, len(sound), 160):  # in the server's pieces of 10 ms
            out += convert(sound[i : i + 160])
        assert len(out) == RATE
        return out[1200:]  # whole periods, after the start

    for hz in (200, 1500, 3000):
        out = convert(hz)
        assert level(out, hz) == pytest.approx(10000, rel=0.12)
        rest = [v - w for v, w in zip(out, out[RATE // 100 :])]  # each tone repeats every 10 ms
        assert max(map(abs, rest)) < 20
    # 6000 to 8000 Hz folds back, but not into the band searched.
    assert level(convert(7900), 12000 - 7900) < 10000 and level(convert(7900), 1500) < 10


def slots(mode, start, seconds, lost=()):
    """Feeds sound from ``start`` on in pieces of 10 ms; returns what the recorder gave, and when."""
    recorder, found = Recorder(mode), []
    for n in range(round(seconds * 100)):
        if n in lost:
            continue
        now = start + (n + 1) / 100
        if full := recorder.feed(array("h", [n % 1000] * 160), now):
            found.append((now, *full))
    return found


@pytest.mark.parametrize("mode", ["FT8", "FT4"])
def test_slots_on_the_clock(mode):
    slot, length, *_ = MODES[mode]
    found = slots(mode, 1_800_000_000 - 4, 4 + 2 * slot)  # joined halfway a slot: that one is left out
    assert [start for _, start, _ in found] == [1_800_000_000, 1_800_000_000 + slot]
    for now, start, sound in found:
        assert len(sound) == round(length * RATE) and now - start == pytest.approx(length, abs=0.02)


def test_lost_sound_keeps_its_place():
    (now, _, sound), = slots("FT4", 1_800_000_000, 7.5, lost=range(200, 300))  # one second missing
    assert now - 1_800_000_000 == pytest.approx(6.1, abs=0.15) and len(sound) == round(6.1 * RATE)
    assert max(sound[2 * RATE + 500 : 3 * RATE - 500]) == 0
    assert sound[round(3.5 * RATE)] == pytest.approx(350, abs=12)


def ready(d, tmp_path, script=FAKE_JT9):
    """Makes ``d`` run a Python script for jt9, on any computer."""
    fake = tmp_path / "jt9.py"
    fake.write_text(script)
    d._model, d._folder = lambda: PI4, tmp_path / "ft8"
    d.jt9.parent.mkdir(parents=True)
    d.jt9.touch()
    d.command = lambda options, folder, path: [sys.executable, str(fake), *options, str(path)]


def test_decoding_a_slot(tmp_path):
    async def test():
        d = Digi(lambda: None)
        ready(d, tmp_path)
        page = d.join()
        await d._decode("FT8", 1_800_000_000.0, array("h", bytes(2 * round(14.4 * RATE))))
        texts = [m["text"] for m in d.messages]
        # Three parts of the band; what two of them find counts once.
        assert sorted(texts) == ["CQ K1ABC FN42", "K1ABC W9XYZ 1083", "K1ABC W9XYZ 200", "K1ABC W9XYZ 2017", "LENGTH 14.4"]
        told = [page.get_nowait() for _ in range(page.qsize())]
        assert told[-1]["type"] == "slot" and told[-1]["found"] == 5 and not told[-1]["skipped"]

    asyncio.run(test())


def test_a_decoder_that_hangs_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setitem(MODES, "FT4", (2.0, 1.0, ("-5",), 1))

    async def test():
        d = Digi(lambda: None)
        ready(d, tmp_path, "import time\ntime.sleep(30)\n")
        page = d.join()
        begin = time.monotonic()
        await d._decode("FT4", 0.0, array("h", [0] * RATE))
        assert time.monotonic() - begin < 5
        assert page.get_nowait()["skipped"]

    asyncio.run(test())


def test_over_the_web_socket(tmp_path, monkeypatch):
    monkeypatch.setitem(MODES, "FT4", (3.0, 0.5, ("-5",), 1))

    async def test(app, browser, path):
        _, head = await Client.open(app.port, "/api/ws/digi")
        assert head.startswith("HTTP/1.1 401 ")
        await browser("/api/login", {"code": app.code})

        class Server:
            audio_listeners = []

        server = Server()
        app.digi._server = lambda: server
        c, head = await Client.open(app.port, "/api/ws/digi", browser.cookie)
        assert head.startswith("HTTP/1.1 101 ")

        async def until(test):
            for _ in range(100):
                message = json.loads((await asyncio.wait_for(c.receive(), 10))[1])
                if test(message):
                    return message
            raise AssertionError("not seen")

        assert (await until(lambda m: m["type"] == "state"))["problem"]  # this computer is no Pi 4
        await c.send(0x1, b'{"mode": "FT4"}')
        assert "Raspberry Pi 4" in (await until(lambda m: m["type"] == "error"))["text"]
        ready(app.digi, tmp_path)
        await c.send(0x1, b'{"mode": "JT65"}')
        assert (await until(lambda m: m["type"] == "error"))["text"] == "no such mode"
        await c.send(0x1, b'{"mode": "FT4"}')
        await until(lambda m: m["type"] == "state" and m["mode"] == "FT4")

        async def sound():
            while True:
                for listener in list(server.audio_listeners):
                    listener(bytes(640))
                await asyncio.sleep(0.01)

        playing = asyncio.create_task(sound())
        try:
            assert (await until(lambda m: m["type"] == "message"))["text"] == "CQ K1ABC FN42"
            await until(lambda m: m["type"] == "slot")
        finally:
            playing.cancel()
        await c.send(0x1, b'{"mode": ""}')
        await until(lambda m: m["type"] == "state" and m["mode"] == "")
        assert server.audio_listeners == [] and app.digi._decoding is None

    with_app(tmp_path, test, '[web]\nsetup_code = "123456"\n')


def test_the_installer_uses_the_same_folder():
    from pathlib import Path

    script = (Path(__file__).parents[1] / "deploy/install.sh").read_text("utf-8")
    assert "APP=/opt/piscu-lan\n" in script and '"$APP/ft8"' in script and digi.FOLDER == Path("/opt/piscu-lan/ft8")
