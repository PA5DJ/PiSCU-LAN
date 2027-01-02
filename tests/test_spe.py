"""The protocol of the SPE Expert amplifiers, and the tool that records a real one."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fake_spe import FakeSpe

from piscu_lan.plugins import spe

GUIDE = ",20K,S,R,x,1,00,1a,0r,L,0000, 0.00, 0.00, 0.0, 0.0, 33,  0,  0,N,N,"  # the example of SPE's guide


def framed(text):
    total = sum(text.encode())
    return b"\xaa\xaa\xaa" + bytes((len(text),)) + text.encode() + bytes((total % 256, total // 256)) + b"\r\n"


def test_the_codes_of_the_guide():
    assert spe.packet(spe.KEYS["operate"]) == bytes.fromhex("5555 5501 0D0D")
    assert spe.packet(spe.STATUS) == bytes.fromhex("5555 5501 9090")
    assert (spe.KEYS["input"], spe.KEYS["tune"], spe.KEYS["off"], spe.KEYS["set"]) == (0x01, 0x09, 0x0A, 0x11)


def test_the_example_of_the_guide():
    assert len(GUIDE) == spe.STATUS_LENGTH
    s = spe.status(GUIDE)
    assert s.model.name == "Expert 2K-FA" and not s.operate and not s.transmitting
    assert (s.bank, s.input, s.band, s.antenna, s.tuner, s.rx_antenna, s.level) == ("", 1, "160m", 1, "a", 0, "L")
    assert s.heats == (33, 0, 0) and s.warning == s.alarm == ""


@pytest.mark.parametrize("kind, heats", [("13K", (33,)), ("15K", (33,)), ("20K", (33, 30, 31))])
def test_while_it_transmits(kind, heats):
    amp, reader = FakeSpe(kind), spe.Reader()
    amp.operate, amp.sending, amp.watts, amp.warning, amp.alarm = True, True, 950, "S", "D"
    assert len(amp.text()) == spe.STATUS_LENGTH
    amp.write(spe.packet(spe.STATUS))
    [s] = reader.take(amp.read(500))
    assert s.operate and s.transmitting and (s.watts, s.swr, s.swr_antenna, s.volts, s.amps) == (950, 1.2, 1.35, 48.0, 21.5)
    assert s.heats == heats and s.band == "20m" and spe.WARNINGS[s.warning] == "SWR of the antenna" and spe.ALARMS[s.alarm] == "Input overdriven"


def test_in_any_pieces_and_with_noise():
    data = b"\x00\xaa\x13" + framed(GUIDE) + b"\xaa\xaa\xaa\x01\x0d\x0d" + b"\xaa" + framed(GUIDE)
    for size in (1, 2, 7, 1000):
        reader, found = spe.Reader(), []
        for i in range(0, len(data), size):
            found += reader.take(data[i:i + size])
        assert [f if isinstance(f, int) else f.id for f in found] == ["20K", 0x0D, "20K"], size


def test_damaged_is_no_status():
    bad = bytearray(framed(GUIDE))
    bad[10] ^= 1
    found = spe.Reader().take(bytes(bad) + framed(GUIDE))
    assert len(found) == 1
    for text in ("", GUIDE.replace("S", "Q", 1), GUIDE.replace("0000", "00x0"), GUIDE + "1,", GUIDE.replace("1a", "")):
        assert spe.status(text) is None


def test_an_unknown_type_still_has_a_status():
    s = spe.status(GUIDE.replace("20K", "30K"))
    assert s.model is None and s.band == "160m"


def real():
    """What a 1.3K-FA said, in STANDBY."""
    lines = (Path(__file__).parent / "data" / "spe-13k-standby.jsonl").read_text().splitlines()
    return b"".join(bytes.fromhex(one["in"]) for one in map(json.loads, lines) if "in" in one)


def test_a_real_one():
    for size in (1, 5, 10000):
        reader, found = spe.Reader(), []
        for i in range(0, len(real()), size):
            found += reader.take(real()[i:i + size])
        states, [display] = [x for x in found if isinstance(x, spe.Status)], [x for x in found if isinstance(x, spe.Display)]
        assert len(states) == 8 and {(s.model.name, s.operate, s.transmitting, s.band, s.level, s.heats) for s in states} == {("Expert 1.3K-FA", False, False, "160m", "L", (22,))}
    lines = [" ".join(display.line(n).split()) for n in range(spe.LINES)]
    assert lines[:5] == ["", "EXPERT 1.3K-FA", "Solid State", "Fully Automatic", "Standby"]
    assert lines[6:] == ["IN BAND ANT BNK CAT OUT SWR TEMP", "1 160m 1 A ICOM LOW --.-- 22 C"]


def test_a_damaged_display():
    data = bytearray(real())
    data[data.index(b"\xaa\xaa\xaa\x6a") + 100] ^= 1
    found = spe.Reader().take(bytes(data))
    assert len(found) == 8 and all(isinstance(x, spe.Status) for x in found)


# ---------------------------------------------------------------- the recorder


def recorder():
    path = Path(__file__).resolve().parents[1] / "tools" / "spe-record" / "record.py"
    spec = importlib.util.spec_from_file_location("spe_record", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Port(FakeSpe):
    cts = dsr = ri = cd = False
    asked = ()

    def write(self, data):
        self.asked += (bytes(data),)
        return super().write(data)


def record(port, tmp_path, answers, monkeypatch):
    tool = recorder()
    monkeypatch.setattr(tool, "LISTEN", 0.02)
    monkeypatch.setattr(tool, "SCREEN", 0.02)
    left = iter(answers)
    path = tmp_path / "amp.jsonl"
    with path.open("w") as file:
        done = tool.record(port, file, lambda _: next(left))
    return done, [json.loads(line) for line in path.read_text().splitlines()]


def test_the_recorder_only_asks(tmp_path, monkeypatch):
    port = Port()
    done, lines = record(port, tmp_path, ["main screen", "menu", ""], monkeypatch)
    assert done and set(port.asked) == {spe.packet(0x90), spe.packet(0x80)}
    assert [one["screen"] for one in lines if "screen" in one] == ["main screen", "menu"]
    heard = b"".join(bytes.fromhex(one["in"]) for one in lines if "in" in one)
    assert any(isinstance(x, spe.Status) and x.id == "13K" for x in spe.Reader().take(heard))


def test_the_recorder_watches_and_only_asks(tmp_path, monkeypatch):
    tool, port = recorder(), Port()
    for name in ("LISTEN", "WATCH"):
        monkeypatch.setattr(tool, name, 0.01)
    with (tmp_path / "amp.jsonl").open("w") as file:
        assert tool.record(port, file, None, 0.2)
    assert set(port.asked) == {spe.packet(0x90), spe.packet(0x80)}


@pytest.mark.parametrize("state", ["operate", "sending"])
def test_the_recorder_stops_when_it_is_not_in_standby(tmp_path, monkeypatch, state):
    port = Port()
    setattr(port, state, True)
    done, _ = record(port, tmp_path, [], monkeypatch)
    assert not done and set(port.asked) == {spe.packet(0x90)}


def test_the_recorder_stops_without_an_answer(tmp_path, monkeypatch):
    port = Port()
    port.on = False
    assert not record(port, tmp_path, [], monkeypatch)[0]


def test_the_recorder_opens_the_right_port():
    def port(device, vid=None, pid=None, serial=None):
        return SimpleNamespace(device=device, vid=vid, pid=pid, serial_number=serial)

    choose = recorder().choose
    amp, other, radio = port("COM6", 0x0403, 0x6001, "AQ1A"), port("COM6"), port("COM9", 0x10C4, 0xEA70, "01")
    assert choose("com6", [amp], True) == ("COM6", "")
    assert "Two ports" in choose("COM6", [amp, other], True)[1]
    where, problem = choose("AQ1A", [amp, other], True)
    assert not problem and where == r"\\?\FTDIBUS#VID_0403+PID_6001+AQ1A#0000#{86e0d1e0-8089-11d0-9ce4-08003e301f73}"
    assert choose("AQ1A", [amp], False) == ("COM6", "")
    assert choose("COM9", [amp, radio], True)[0] is None and choose("COM7", [amp], True)[0] is None


def test_the_menus_of_a_real_one():
    lines = (Path(__file__).parent / "data" / "spe-13k-menus.jsonl").read_text().splitlines()
    shown = [spe.Reader().take(bytes.fromhex(one["in"]))[0] for one in map(json.loads, lines)]
    assert not shown[0].setting  # the main display
    menu = next(d for d in shown if "SETUP OPTIONS" in d.line(0))
    chosen = "".join(menu.line(1)[c] for c in range(spe.COLUMNS) if menu.inverted(1, c))
    assert menu.setting and chosen.strip() == "CONFIG" and not any(menu.inverted(2, c) for c in range(spe.COLUMNS))
    tune = next(d for d in shown if "MANUAL TUNE ON" in d.line(0))
    assert "1.840 MHz" in tune.line(1) and {c for c in tune.cells[:200] if c >= 0x5F} <= set(spe.GLYPHS)
    assert all(len(bytes.fromhex(g)) == 8 and max(bytes.fromhex(g)) < 64 for g in spe.GLYPHS.values())
