"""The radio panel: parsing the radio's answers, the commands it may send, and its web socket."""

import asyncio
import json

import pytest

from piscu_lan.cat import SimulatedRadio
from piscu_lan.config import parse
from piscu_lan.rig import control
from piscu_lan.rig.models import MODELS, model
from piscu_lan.rig.state import RigState
from piscu_lan.web import rig as web_rig

from test_web import ACCOUNT, build, free_udp_base, with_app
from test_websocket import Client

FTDX10, FTDX101, FT710 = model("FTDX10"), model("FTDX101MP"), model("FT-710")


def fed(*frames):
    s = RigState()
    for f in frames:
        s.feed(f)
    return s.values


def test_answers_become_named_values():
    v = fed("FA014074000;", "FB007074000;", "VS1;", "MD0C;", "MD12;", "AG0128;", "RG1200;", "SQ0010;", "GT04;",
            "NB01;", "RA02;", "PA01;", "SH0016;", "IS00-0240;", "RF07;", "BP00001;", "BP01150;", "PC050;", "PR01;",
            "PR10;", "ML0001;", "ML1072;", "AC001;", "RM4028000;", "RM5100000;", "SM0090;", "TX0;",
            "OS02;", "CT01;", "CN00008;", "SS0540000;", "SS0670000;", "FR00;", "AN020;", "KP10;")
    assert v | {} == v and {k: v[k] for k in ("freq_a", "freq_b", "vfo", "mode0", "mode1")} == {
        "freq_a": 14074000, "freq_b": 7074000, "vfo": 1, "mode0": "C", "mode1": "2"}
    assert (v["af0"], v["rf1"], v["sql0"], v["agc0"], v["nb0"], v["att0"], v["preamp0"]) == (128, 200, 10, 4, 1, 2, 1)
    assert (v["width0"], v["shift0"], v["roofing0"], v["notch0"], v["notch_hz0"]) == (16, -240, 2, 1, 150)
    assert (v["power"], v["proc"], v["eq"], v["moni"], v["moni_level"], v["tuner"]) == (50, 1, 0, 1, 72, 1)
    assert (v["alc"], v["po"], v["s0"], v["tx"]) == (28, 100, 90, 0)
    assert (v["duplex"], v["tone_mode"], v["tone"], v["span"], v["scope_raw"], v["scope_mode"]) == (2, 1, 8, 4, 7, 1)
    assert (v["dual"], v["ant"], v["pitch"]) == (1, 2, 400)


def test_the_radios_id_does_not_move_the_id_meter():
    v = fed("RM7040000;", "ID0761;")
    assert (v["id"], v["radio_id"]) == (40, "0761")


def test_if_and_oi_carry_both_vfos_and_the_clarifier():
    v = fed("IF001014074000-012010C00000;", "OI001007074000+000000300000;")
    assert (v["freq_a"], v["mode_a"], v["clar"], v["rit"], v["xit"]) == (14074000, "C", -120, 1, 0)
    assert (v["freq_b"], v["mode_b"]) == (7074000, "3")


@pytest.mark.parametrize("frame", ["?;", "FA;", "AGx128;", "MD0Z;", "SH0;", "RMx;", "garbage", "IS00*0100;"])
def test_what_is_not_understood_changes_nothing(frame):
    assert fed(frame) == {}


def test_only_changes_count():
    s = RigState()
    s.feed("AG0128;")
    s.feed("AG0128;")
    assert s.version == 1 and s.take_changes() == {"af0": 128} and s.take_changes() == {}


def test_commands_are_built_from_checked_values():
    c = lambda req, m=FTDX10, values=None: control.command(m, values or {}, req)  # noqa: E731
    assert c({"set": "freq", "value": 14074000}) == (["FA014074000;"], ["FA;"])
    assert c({"set": "freq", "value": 7074000}, values={"vfo": 1})[0] == ["FB007074000;"]
    assert c({"set": "freq", "value": 7074000, "rx": 1}, FTDX101)[0] == ["FB007074000;"]
    assert c({"set": "freq", "value": 7074000, "vfo": "b"})[0] == ["FB007074000;"]
    assert c({"set": "freq", "value": 7074000, "vfo": "a"}, values={"vfo": 1})[0] == ["FA007074000;"]
    assert c({"set": "band", "value": "40m"})[0] == ["FA007074000;"]
    assert c({"set": "mode", "value": "CW"})[0] == ["MD03;"]
    assert c({"set": "pitch", "value": 700}) == (["KP40;"], ["KP;"])
    assert c({"set": "pitch", "value": 300})[0] == ["KP00;"] and c({"set": "pitch", "value": 1050})[0] == ["KP75;"]
    # Every key of the radio's MODE menu.
    assert [c({"set": "mode", "value": m})[0][0] for m in ("CW-L", "RTTY-U", "AM-N", "FM-N", "DATA-U", "D-FM-N")] == \
        ["MD07;", "MD09;", "MD0D;", "MD0B;", "MD0C;", "MD0F;"]
    assert c({"set": "data", "value": 1}, values={"mode0": "2"})[0] == ["MD0C;"]
    assert c({"set": "data", "value": 0}, values={"mode0": "8"})[0] == ["MD01;"]
    assert c({"set": "af", "value": 200, "rx": 1}, FTDX101)[0] == ["AG1200;"]
    assert c({"set": "shift", "value": -250})[0] == ["IS00-0260;"]  # 20 Hz steps
    assert c({"set": "width", "value": 7})[0] == ["SH0007;"]
    assert c({"set": "roofing", "value": 4})[0] == ["RF04;"]
    assert c({"set": "power", "value": 200}, FTDX101)[0] == ["PC200;"]
    assert c({"set": "tuner", "value": 1})[0] == ["AC001;"]
    assert c({"set": "tune"}) == (["AC002;"], ["AC;"])  # starts (or stops) a tune: only on its own key
    from piscu_lan.rig.models import MODELS
    assert control.command(MODELS["FT-710"], {}, {"set": "tune"}) == (["AC003;"], ["AC;"])
    assert c({"set": "clar", "value": -120})[0] == ["RC;", "RD0120;"]
    assert c({"set": "moni", "value": 1}, values={"moni_level": 72})[0] == ["ML0001;", "ML1072;"]
    assert c({"set": "scope_mode", "value": 1}, values={"scope_raw": 4})[0] == ["SS0670000;"]  # waterfall kept
    assert c({"set": "dual", "value": 2}, FTDX101)[0] == ["FR00;"]
    assert c({"set": "ant", "value": 3}, FTDX101)[0] == ["AN03;"]


def test_swap_by_hand_where_sv_only_selects():
    values = {"freq_a": 14074000, "freq_b": 7074000, "mode_a": "2", "mode_b": "1", "vfo": 0}
    commands, _ = control.command(FTDX10, values, {"set": "swap"})
    assert commands == ["MD01;", "MD12;", "FA007074000;", "FB014074000;"]
    assert control.command(FTDX101, values, {"set": "swap"})[0] == ["SV;"]
    with pytest.raises(control.Refused):
        control.command(FTDX10, {}, {"set": "swap"})  # not read yet


@pytest.mark.parametrize("m, req", [
    (FTDX10, {"set": "tx", "value": 1}),  # no transmitting from the panel yet
    (FTDX10, {"set": "tuner", "value": 2}),  # a tune is its own request, never a tuner value
    (FTDX10, {"set": "af", "value": 256}),
    (FTDX10, {"set": "af", "value": "128"}),
    (FTDX10, {"set": "af", "value": True}),
    (FTDX10, {"set": "power", "value": 200}),
    (FTDX10, {"set": "af", "value": 1, "rx": 1}),  # one receiver
    (FTDX10, {"set": "roofing", "value": 3}),  # no 1.2 kHz filter
    (FT710, {"set": "roofing", "value": 1}),
    (FT710, {"set": "rit", "value": 1}),
    (FT710, {"set": "proc", "value": 1}),  # the FTDX10's EX menus mean something else elsewhere
    (FT710, {"set": "band", "value": "4m"}),
    (FTDX10, {"set": "mode", "value": "MD0;TX1"}),
    (FTDX10, {"set": "data", "value": 1}),  # CW, AM ... have no DATA: mode not read means USB -> fine, so use AM
    (FTDX10, {"set": "moni_level", "value": 50}),
])
def test_refused_requests(m, req):
    values = {"mode0": "5", "moni": 0}
    with pytest.raises(control.Refused):
        control.command(m, values, req)


def test_the_ftdx10s_tx_audio_menus():
    def cmd(**req):
        return control.command(FTDX10, {}, req)

    assert cmd(set="menu", key="eq1_l", value=-5) == (["EX030303-05;"], ["EX030303;"])
    assert cmd(set="menu", key="eq2_l", value=3) == (["EX030306+03;"], ["EX030306;"])
    assert cmd(set="menu", key="peq3_f", value=18) == (["EX03031718;"], ["EX030317;"])
    assert cmd(set="menu", key="bpf_ssb", value=4) == (["EX0101124;"], ["EX010112;"])
    assert cmd(set="menu", key="mod_gain", value=75) == (["EX010115075;"], ["EX010115;"])
    assert cmd(set="mod_input", value=0)[0] == ["EX0101130;"]
    assert cmd(set="mod_input", value=2, data=True)[0] == ["EX0104151;", "EX0104161;"]
    assert cmd(set="vox_gain", value=70)[0] == ["VG070;"]
    assert control.command(FT710, {}, {"set": "anti_vox", "value": 20})[0] == ["AV020;"]


@pytest.mark.parametrize("m, req", [
    (FTDX10, {"set": "menu", "key": "nope", "value": 1}),
    (FTDX10, {"set": "menu", "key": "010113", "value": 1}),  # a menu number is never taken from the page
    (FTDX10, {"set": "menu", "key": "eq1_f", "value": 8}),  # band 1 stops at 800 Hz
    (FTDX10, {"set": "menu", "key": "eq1_l", "value": 11}),
    (FTDX10, {"set": "mod_input", "value": 3}),
    (FTDX10, {"set": "anti_vox", "value": 0}),
    (FT710, {"set": "menu", "key": "eq1_l", "value": 0}),
    (FTDX101, {"set": "mod_input", "value": 1}),
])
def test_refused_tx_audio(m, req):
    with pytest.raises(control.Refused):
        control.command(m, {}, req)


@pytest.mark.parametrize("frame, values", [
    ("EX030303-05;", {"eq1_l": -5}), ("EX030303+10;", {"eq1_l": 10}), ("EX0101131;", {"mod_src": 1}),
    ("EX010115075;", {"mod_gain": 75}), ("EX03031718;", {"peq3_f": 18}),
    ("EX01011302;", {}), ("EX03030305;", {}), ("EX030303+11;", {}), ("EX0303037;", {}), ("EX999999;", {}),
])
def test_menu_answers(frame, values):
    state = RigState()
    state.feed(frame)
    assert state.values == values


def test_reads_ask_only_what_the_model_has():
    assert "RF0;" not in control.reads(FT710) and "PR0;" not in control.reads(FT710)
    assert "AG1;" in control.reads(FTDX101) and "FR;" in control.reads(FTDX101) and "AN0;" in control.reads(FTDX101)
    assert "AG1;" not in control.reads(FTDX10) and "MD1;" in control.reads(FTDX10)
    assert set(MODELS) == {"FTDX10", "FTDX101D", "FTDX101MP", "FT-710"}


@pytest.mark.parametrize("name", list(MODELS))
def test_the_simulated_radio_answers_every_question(name):
    radio = SimulatedRadio(name)
    for q in control.reads(model(name)) + control.meters(model(name), True):
        assert radio.execute(q) not in (None, "?;"), q
    s = RigState()
    for q in control.reads(model(name)):
        s.feed(radio.execute(q))
    assert s.values["af0"] == 128 and s.values["freq_a"] == 14074000


def test_the_simulated_radio_takes_what_the_panel_sets():
    radio = SimulatedRadio("FTDX10")
    m = model("FTDX10")
    for req in ({"set": "af", "value": 40}, {"set": "roofing", "value": 4}, {"set": "shift", "value": 100},
                {"set": "clar", "value": 50}, {"set": "rit", "value": 1}):
        commands, again = control.command(m, {}, req)
        for c in commands:
            assert radio.execute(c) is None, c
    v = fed(*(radio.execute(q) for q in ("AG0;", "RF0;", "IS0;", "IF;")))
    assert (v["af0"], v["roofing0"], v["shift0"], v["clar"], v["rit"]) == (40, 4, 100, 50, 1)


def test_panel_over_the_web_socket(tmp_path, monkeypatch):
    monkeypatch.setattr(web_rig, "METER_INTERVAL", 0.05)
    monkeypatch.setattr(web_rig, "WAKE_PAUSE", 0.05)

    async def test(app, browser, path):
        _, head = await Client.open(app.port, "/api/ws/rig")
        assert head.startswith("HTTP/1.1 401 ")
        await browser("/api/login", {"code": app.code})
        app.server = build(parse(ACCOUNT | {"radio": {"port": "simulate", "model": "FTDX10"}, "network": {"base_port": free_udp_base()}}))
        await app.server.start()
        try:
            # Another program has the radio when the panel opens: the panel only shows.
            assert app.server.sessions.serial_open("WSJT-X")
            c, head = await Client.open(app.port, "/api/ws/rig", browser.cookie)
            assert head.startswith("HTTP/1.1 101 ")
            hello = json.loads((await c.receive())[1])
            assert hello["type"] == "hello" and hello["model"]["name"] == "FTDX10"
            assert hello["user"] == "WSJT-X" and hello["control"] == "" and not app.server.sessions.web

            values = {}

            async def until(test):
                for _ in range(60):
                    message = json.loads((await c.receive())[1])
                    values.update(message.get("values", {}))
                    if test(message):
                        return message
                raise AssertionError("not seen")

            await c.send(0x1, json.dumps({"set": "af", "value": 99}).encode())
            assert "Start control" in (await until(lambda m: m["type"] == "error"))["text"]
            # Start control: the Bluetooth program is let go, others are refused.
            await c.send(0x1, json.dumps({"set": "control", "value": 1}).encode())
            message = await until(lambda m: m.get("control"))
            assert message["user"] == "" and app.server.sessions.serial == "" and app.server.sessions.web
            await until(lambda m: "af0" in values and "s0" in values and "freq_a" in values)
            assert values["af0"] == 128 and values["freq_a"] == 14074000 and values["power_on"] == 1
            await c.send(0x1, json.dumps({"set": "af", "value": 33}).encode())
            await until(lambda m: m.get("values", {}).get("af0") == 33)
            await c.send(0x1, json.dumps({"set": "tuner", "value": 2}).encode())
            assert "within" in (await until(lambda m: m["type"] == "error"))["text"]
            assert not app.server.sessions.serial_open("WSJT-X", app.server.clock())
            assert (await until(lambda m: m.get("refused")))["refused"] == "WSJT-X (Bluetooth)"
            # Power off and on again through CAT.
            await c.send(0x1, json.dumps({"set": "radio_power", "value": 0}).encode())
            await until(lambda m: m.get("values", {}).get("power_on") == 0)
            await c.send(0x1, json.dumps({"set": "radio_power", "value": 1}).encode())
            await until(lambda m: m.get("values", {}).get("power_on") == 1)
            # Stop control: the radio is free again.
            await c.send(0x1, json.dumps({"set": "control", "value": 0}).encode())
            await until(lambda m: "control" in m and m["control"] == "")
            assert app.server.sessions.web == ""
            await c.send(0x1, json.dumps({"set": "control", "value": 1}).encode())
            await until(lambda m: m.get("control"))
            c.close()
            for _ in range(40):  # the last panel closed: control ends
                await asyncio.sleep(0.05)
                if not app.server.sessions.web:
                    break
            assert app.server.sessions.web == ""
        finally:
            await app.server.stop()
            app.server = None

    with_app(tmp_path, test, "")


def test_data_uses_the_psk_widths_on_the_ftdx10_only():
    # CAT manual, table 3: the PSK column (50 Hz .. 3000 Hz), which DATA-L/DATA-U use.
    from piscu_lan.rig.models import MODELS
    data = MODELS["FTDX10"].widths("USB", True)
    assert data[1] == 50 and data[16] == 2000 and data[-1] == 3000 and len(data) == 19
    assert MODELS["FTDX10"].widths("USB", False)[16] == 2600
    assert MODELS["FTDX101D"].widths("USB", True) == ()  # not checked: no table
    assert MODELS["FTDX10"].widths("RTTY", False) == MODELS["FTDX10"].widths("CW", False)  # the same SH column

    assert MODELS["FTDX10"].info()["widths"]["data"] == list(data)


def test_what_the_ftdx10_refuses_per_mode():
    m = MODELS["FTDX10"]
    assert "vox" in m.dead("CW", False) and "vox" in m.dead("RTTY", False) and "vox" not in m.dead("USB", False)
    assert set(m.dead("PSK", False)) == {"eq", "proc"} and m.dead("USB", False) == ()
    assert MODELS["FT-710"].dead("CW", False) == ()
