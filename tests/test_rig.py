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
    (FT710, {"set": "proc_level", "value": 0}),  # PL000 is only an answer there
    (FTDX101, {"set": "width", "value": 22}),  # its SH table stops at 21
    (FTDX101, {"set": "ant", "value": 4}),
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
    (FTDX10, {"set": "menu", "key": "proc_type", "value": 0}),  # only on the FTDX101
    (FT710, {"set": "menu", "key": "mod_rear", "value": 0}),  # one MOD SOURCE menu
    (FTDX101, {"set": "mod_input", "value": 3}),  # AUTO is the FT-710's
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
    assert "RF0;" not in control.reads(FT710) and "CF000;" in control.reads(FT710) and "CF000;" not in control.reads(FTDX101)
    assert {"SS15;", "SS16;", "AN1;", "CT1;"} <= set(control.reads(FTDX101)) and "SS15;" not in control.reads(FTDX10)
    # The same setting is another menu on each model.
    menus = {m.name: m.tx_menus["amc_release"][0] for m in (FTDX10, FTDX101, FT710)}
    assert menus == {"FTDX10": "030301", "FTDX101MP": "030302", "FT-710": "030301"}
    assert "EX030302;" in control.reads(FTDX101) and "EX010113;" in control.reads(FTDX101)
    assert "AG1;" in control.reads(FTDX101) and "FR;" in control.reads(FTDX101) and "AN0;" in control.reads(FTDX101)
    assert "AG1;" not in control.reads(FTDX10) and "MD1;" in control.reads(FTDX10)
    assert set(MODELS) == {"FTDX10", "FTDX101D", "FTDX101MP", "FT-710"}


@pytest.mark.parametrize("name", list(MODELS))
def test_the_simulated_radio_answers_every_question(name):
    radio = SimulatedRadio(name)
    for q in control.reads(model(name)) + control.meters(model(name), True):
        assert radio.execute(q) not in (None, "?;"), q
    s = RigState()
    s.use(model(name).tx_menus)
    for q in control.reads(model(name)):
        s.feed(radio.execute(q))
    assert s.values["af0"] == 128 and s.values["freq_a"] == 14074000
    assert set(model(name).tx_menus) <= set(s.values)  # every menu understood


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
            # Start control: the Bluetooth program is let go.
            await c.send(0x1, json.dumps({"set": "control", "value": 1}).encode())
            message = await until(lambda m: m.get("control"))
            assert message["user"] == "" and app.server.sessions.serial == "" and app.server.sessions.web
            await until(lambda m: "af0" in values and "s0" in values and "freq_a" in values)
            assert values["af0"] == 128 and values["freq_a"] == 14074000 and values["power_on"] == 1
            await c.send(0x1, json.dumps({"set": "af", "value": 33}).encode())
            await until(lambda m: m.get("values", {}).get("af0") == 33)
            await c.send(0x1, json.dumps({"set": "tuner", "value": 2}).encode())
            assert "within" in (await until(lambda m: m["type"] == "error"))["text"]
            # It connects again: the panel is asked, and declines; then once more, and accepts.

            class Writer:
                transport = None

                def is_closing(self):
                    return False

            for yes in (0, 1):
                reader = asyncio.StreamReader()
                program = asyncio.create_task(app.server.serve_serial(f"WSJT-X {yes}", reader, Writer()))
                asking = (await until(lambda m: m.get("asking")))["asking"]
                assert asking["who"] == f"WSJT-X {yes} on Bluetooth" and 28 <= asking["left"] <= 30
                reader.feed_data(b"TX1;")  # too early: dropped
                await asyncio.sleep(0.3)
                await c.send(0x1, json.dumps({"set": "connection", "who": asking["who"], "value": yes}).encode())
                if not yes:
                    await asyncio.wait_for(program, 5)
                    await until(lambda m: m.get("asking", 1) is None and m["control"])
            assert (await until(lambda m: m.get("user")))["control"] == "" and not app.rig.in_control
            assert not app.server.sessions.ptt.keyed and app.server.user == "WSJT-X 1"
            reader.feed_eof()
            await asyncio.wait_for(program, 5)
            await until(lambda m: m.get("user") == "" and m["control"] == "")
            await c.send(0x1, json.dumps({"set": "control", "value": 1}).encode())
            await until(lambda m: m.get("control"))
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


def test_widths_per_model():
    # CAT manuals, table 3. RTTY and PSK have the CW column, which DATA-L/DATA-U use too.
    for name, ssb, cw in (("FTDX10", 4000, 4000), ("FTDX101D", 3200, 3000), ("FT-710", 4000, 4000)):
        m = MODELS[name]
        assert (m.widths("USB", False)[-1], m.widths("CW", False)[-1]) == (ssb, cw), name
        assert m.widths("RTTY", False) == m.widths("USB", True) == m.widths("CW", False)
        assert m.widths("AM", False) == m.widths("FM", True) == ()
        assert m.info()["widths"]["data"] == list(m.widths("LSB", True))
    assert MODELS["FTDX10"].widths("USB", False)[12:15] == (2250, 2400, 2450)
    assert MODELS["FTDX101D"].widths("USB", False)[12:15] == (2200, 2300, 2400)
    assert MODELS["FTDX10"].widths("USB", True)[16] == 2000


def test_the_ftdx101s_sub_receiver_has_settings_of_its_own():
    def cmd(**req):
        return control.command(FTDX101, {"scope_raw": 4, "scope_raw1": 0}, req)

    assert cmd(set="span", value=7, rx=1) == (["SS1570000;"], ["SS15;"])
    assert cmd(set="scope_mode", value=2, rx=0)[0] == ["SS06A0000;"]
    assert cmd(set="scope_mode", value=2, rx=1)[0] == ["SS1620000;"]  # SUB shows 3DSS: kept
    assert cmd(set="ant", value=2, rx=1) == (["AN12;"], ["AN1;"])
    assert cmd(set="tone", value=8, rx=1) == (["CN10008;"], ["CN10;"])
    v = fed("SS0540000;", "SS1570000;", "SS1670000;", "AN010;", "AN130;", "CN10008;", "CT12;", "OS11;")
    assert v == {"span": 4, "span1": 7, "scope_raw1": 7, "scope_mode1": 1, "ant": 1, "ant1": 3, "tone1": 8,
                 "tone_mode1": 2, "duplex1": 1}


def test_the_ft710s_clarifier_is_one_command():
    def cmd(values, **req):
        return control.command(FT710, values, req)

    assert cmd({}, set="rit", value=1) == (["CF00010000;"], ["CF000;"])
    assert cmd({"rit": 1}, set="xit", value=1)[0] == ["CF00011000;"]  # RIT stays on
    assert cmd({}, set="clar", value=-120) == (["CF001-0120;"], ["CF001;"])
    assert cmd({}, set="clar", value=0)[0] == ["CF001+0000;"]
    # CF is the VFO in use; IF always VFO A, so it does not count any more once CF was answered.
    v = fed("CF00001000;", "CF001-0120;", "IF001014074000+005010200000;")
    assert (v["rit"], v["xit"], v["clar"]) == (0, 1, -120)


def test_the_ft710s_tune_and_inputs():
    tuning = fed("AC003;")
    assert tuning["tuner"] == 2  # as the others say it
    assert control.command(FT710, tuning, {"set": "tune"})[0] == ["AC000;"]  # AC003 only starts
    assert control.command(FTDX10, tuning, {"set": "tune"})[0] == ["AC002;"]
    # MIC, REAR, USB, AUTO in its single MOD SOURCE menu.
    got = [control.command(FT710, {}, {"set": "mod_input", "value": v})[0] for v in range(4)]
    assert got == [["EX0101140;"], ["EX0101142;"], ["EX0101141;"], ["EX0101143;"]]


def test_the_menus_of_another_model_are_not_understood():
    s = RigState()
    s.use(FTDX101.tx_menus)
    s.feed("EX0101111;")  # MOD SOURCE of the FTDX101
    s.feed("EX0101130;")  # RPORT GAIN there, with too few digits: MOD SOURCE of the FTDX10
    s.feed("EX030304-05;")
    assert s.values == {"mod_src": 1, "eq1_l": -5}


@pytest.mark.parametrize("name", list(MODELS))
def test_the_simulated_radio_takes_every_setting(name):
    radio, m = SimulatedRadio(name), MODELS[name]
    requests = [{"set": "menu", "key": k, "value": high} for k, (_menu, _low, high, _digits) in m.tx_menus.items()]
    requests += [{"set": "rit", "value": 1}, {"set": "clar", "value": -50}, {"set": "proc", "value": 1},
                 {"set": "proc_level", "value": 30}, {"set": "mod_input", "value": 2}, {"set": "tuner", "value": 1}]
    for rx in range(1 + m.two_rx):
        requests += [{"set": "span", "value": 5, "rx": rx}, {"set": "scope_mode", "value": 2, "rx": rx},
                     {"set": "tone", "value": 3, "rx": rx}, {"set": "width", "value": 9, "rx": rx}]
    s = RigState()
    s.use(m.tx_menus)
    for req in requests:
        commands, again = control.command(m, s.values, req)
        for c in commands:
            assert radio.execute(c) is None, c
        for q in again:
            s.feed(radio.execute(q))
    assert (s.values["rit"], s.values["clar"], s.values["proc"], s.values["peq3_f"]) == (1, -50, 1, 18)
    assert (s.values["span"], s.values["scope_mode"], s.values.get("span1")) == (5, 2, 5 if m.two_rx else None)


def test_what_the_ftdx10_refuses_per_mode():
    m = MODELS["FTDX10"]
    assert "vox" in m.dead("CW", False) and "vox" in m.dead("RTTY", False) and "vox" not in m.dead("USB", False)
    assert set(m.dead("PSK", False)) == {"eq", "proc"} and m.dead("USB", False) == ()
    # Not measured on the others: only what cannot work in the mode, or what Hamlib knows them to refuse.
    for other in (MODELS["FT-710"], MODELS["FTDX101D"]):
        assert set(other.dead("CW", False)) == {"mic", "eq", "proc", "proc_level", "amc"}
        assert other.dead("AM", False) == other.dead("FM", False) == ("proc",) and other.dead("PSK", False) == ()


def test_tuning_does_not_wait_for_the_read_back(monkeypatch):
    """A swipe or the wheel tunes many times a second: no queue, and the last frequency is read back afterwards."""
    class Server:
        user = ""

    async def run():
        link = web_rig.RigLink(lambda: server, lambda: "FTDX10")
        sent, server = [], Server()
        monkeypatch.setattr(web_rig, "READ_BACK", 0.1)
        monkeypatch.setattr(web_rig.RigLink, "in_control", True)
        monkeypatch.setattr(link, "_send", lambda commands: sent.extend(commands) or True)
        loop = asyncio.get_running_loop()
        begin = loop.time()
        for i in range(10):
            await link.apply({"set": "freq", "value": 14_000_000 + i * 1000})
        assert loop.time() - begin < 0.1
        assert sent == [f"FA{14_000_000 + i * 1000:09d};" for i in range(10)]
        await asyncio.sleep(0.5)
        assert set(sent[10:]) == {"FA;"} and len(sent) <= 12
        assert link._tuned_read is None and not link._tuned

    asyncio.run(run())
