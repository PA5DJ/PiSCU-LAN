"""The logbooks on the Pi."""

import json

import pytest

from piscu_lan.web.logbook import PAGE, Logbook, LogError, from_adif, mode_of, to_adif

from test_web import with_app

QSO = {"callsign": "k1abc", "start": "2026-12-30 18:45:00", "freq": "14076500", "mode": "FT8", "sent": "-05",
       "received": "+02", "locator": "fn42", "name": "Zoë"}  # fmt: skip
HOME = {"name": "Home", "station": "pa5dj", "locator": "jo22tc", "operator": ""}


@pytest.fixture
def book(tmp_path):
    log = Logbook(tmp_path / "logbook.db")
    log.open()
    log.create(HOME)
    yield log
    log.close()


def test_a_qso_of_any_mode(book):
    book.add(QSO)
    book.add({"callsign": "ON4XYZ/P", "start": "2026-12-30T19:00:00Z", "end": "2026-12-30 19:05:00", "band": "40M", "mode": "ssb",
              "submode": "lsb", "sent": "59", "received": "57", "comment": "nice  chat"})  # fmt: skip
    found = book.find()
    assert found["count"] == 2
    ssb, ft8 = found["qsos"]  # newest first
    assert (ssb["callsign"], ssb["band"], ssb["mode"], ssb["submode"], ssb["comment"]) == ("ON4XYZ/P", "40m", "SSB", "LSB", "nice chat")
    assert (ft8["callsign"], ft8["band"], ft8["locator"], ft8["end"]) == ("K1ABC", "20m", "FN42", "2026-12-30 18:45:00")
    assert (ft8["station"], ft8["my_locator"]) == ("PA5DJ", "JO22TC") and len(ft8["uid"]) == 32
    assert book.worked == {("K1ABC", "20m"), ("ON4XYZ/P", "40m")}
    assert [q["callsign"] for q in book.find("abc")["qsos"]] == ["K1ABC"] and book.find("%")["count"] == 0


@pytest.mark.parametrize("wrong", [
    {"callsign": ""}, {"callsign": "HELLO"}, {"callsign": "K1ABC'; DROP"}, {"mode": ""}, {"start": "yesterday"},
    {"freq": "14.074"}, {"freq": ""}, {"locator": "ZZ99"}, {"comment": "x" * 501},
])  # fmt: skip
def test_a_qso_that_is_not_right(book, wrong):
    with pytest.raises(LogError):
        book.add(QSO | wrong)
    assert book.find()["count"] == 0


def test_edit_and_remove(book):
    uid = book.add(QSO)
    book.edit(uid, {"callsign": "K1ABD", "name": "Al", "uid": "x", "logbook": 7})
    qso = book.find()["qsos"][0]
    assert (qso["uid"], qso["callsign"], qso["name"], qso["sent"]) == (uid, "K1ABD", "Al", "-05")
    assert book.worked == {("K1ABD", "20m")}
    book.remove(uid)
    assert book.find()["count"] == 0 and not book.worked
    for change in (lambda: book.edit(uid, {}), lambda: book.remove(uid)):
        with pytest.raises(LogError):
            change()


def test_the_other_fields(book):
    uid = book.add(QSO)
    book.edit(uid, {"more": {"QSL_SENT": "y", "QSLSDATE": "2026-12-31", "POTA_REF": "nl-0001; nl-0002", "STX": "007", "SRX": "nh", "swl_callsign": "NL1"}})
    assert book.find()["qsos"][0]["more"] == {"QSL_SENT": "Y", "QSLSDATE": "2026-12-31", "POTA_REF": "NL-0001,NL-0002", "STX": "007", "SRX": "NH"}
    extra = json.loads(book._run("SELECT extra FROM qso").fetchone()[0])
    assert (extra["QSLSDATE"], extra["STX"], extra["SRX_STRING"]) == ("20261231", "007", "NH") and "swl_callsign" not in extra
    assert "<QSLSDATE:8>20261231" in book.export()[1]
    book.edit(uid, {"more": {"SRX": "12", "POTA_REF": "", "QSL_SENT": "N"}})
    more = book.find()["qsos"][0]["more"]
    assert more["SRX"] == "12" and more["QSL_SENT"] == "N" and "POTA_REF" not in more
    for wrong in ({"QSL_SENT": "X"}, {"QSLSDATE": "2026-02-30"}, {"FREQ_RX": "abc"}, {"BAND_RX": "20"}, {"APP_X": "1"}, {"SAT_NAME": "x" * 201}):
        with pytest.raises(LogError):
            book.edit(uid, {"more": wrong})
    for wrong in ({"cqz": "41"}, {"ituz": "x"}, {"dxcc": "1000"}):
        with pytest.raises(LogError):
            book.edit(uid, wrong)
    assert book.find()["qsos"][0]["more"] == more


def test_several_at_once(book):
    uids = [book.add(QSO | {"callsign": call}) for call in ("K1ABC", "K2ABC", "K3ABC")]
    assert set(book.uids()) == set(uids) and book.uids("k2") == [uids[1]]
    book.edit(uids[:2], {"callsign": "X1X", "start": "2020-01-01 00:00:00", "comment": "Field day", "band": "40m", "more": {"CONTEST_ID": "FD"}})
    found = {q["uid"]: q for q in book.find()["qsos"]}
    for uid, call in zip(uids[:2], ("K1ABC", "K2ABC"), strict=True):
        qso = found[uid]
        assert (qso["callsign"], qso["start"], qso["comment"], qso["band"], qso["freq"]) == (call, QSO["start"], "Field day", "40m", "")
        assert qso["more"] == {"CONTEST_ID": "FD"}
    assert (found[uids[2]]["comment"], found[uids[2]]["band"]) == ("", "20m")
    with pytest.raises(LogError):  # all or none
        book.edit([uids[2], "gone"], {"comment": "no"})
    with pytest.raises(LogError):
        book.remove([uids[2], "gone"])
    with pytest.raises(LogError):
        book.remove([])
    assert book.find()["count"] == 3 and not book.find("no")["count"]
    book.remove(uids[:2])
    assert book.uids() == [uids[2]] and book.worked == {("K3ABC", "20m")}


def test_what_the_callsigns_tell(book):
    uids = [book.add(QSO | {"callsign": call}) for call in ("K1ABC", "K2ABC", "K3ABC")]
    about = {"K1ABC": {"country": "United States", "cqz": "5", "name": ""}, "K3ABC": {"country": "Nowhere", "cqz": "99"}}
    assert book.fill(uids, lambda call: about.get(call, {})) == 1  # of K2ABC nothing is known, and there is no zone 99
    found = {q["callsign"]: (q["country"], q["cqz"], q["name"]) for q in book.find()["qsos"]}
    assert found == {"K1ABC": ("United States", "5", "Zoë"), "K2ABC": ("", "", "Zoë"), "K3ABC": ("", "", "Zoë")}
    assert book.calls([*uids, book.add(QSO)]) == ["K1ABC", "K2ABC", "K3ABC"]


def test_some_of_it_as_a_file(book):
    uids = [book.add(QSO | {"callsign": call, "start": start}) for call, start in (("K1ABC", "2026-12-30 18:45:00"), ("K2ABC", "2026-12-30 12:00:00"), ("K3ABC", "2026-12-30 13:00:00"))]
    assert [q["CALL"] for q in from_adif(book.export("adif", uids[:2])[1])] == ["K2ABC", "K1ABC"]
    with pytest.raises(LogError):
        book.export("adif", [])


def test_several_logbooks(book, tmp_path):
    book.add(QSO)
    book.create({"name": "Portable", "station": "PA5DJ/P", "locator": "JO33", "operator": "PA5DJ"})
    assert book.current["name"] == "Portable" and book.find()["count"] == 0  # the new one is in use
    with pytest.raises(LogError, match="already"):
        book.create(HOME | {"name": "home"})
    home, portable = book.books()["books"]
    assert (home["qsos"], portable["qsos"]) == (1, 0)
    with pytest.raises(LogError, match="nothing was removed"):
        book.remove_book(home["id"], "Portable")
    again = Logbook(tmp_path / "logbook.db")
    again.open()
    assert again.current["name"] == "Portable"  # also after a restart
    again.close()
    book.choose(home["id"])
    assert book.worked == {("K1ABC", "20m")}
    book.remove_book(home["id"], "Home")
    assert [b["name"] for b in book.books()["books"]] == ["Portable"] and not book.worked


def test_no_logbook_yet(tmp_path):
    log = Logbook(tmp_path / "logbook.db")
    log.open()
    assert log.current is None and log.books() == {"books": [], "current": None}
    for use in (lambda: log.add(QSO), log.find, log.export, lambda: log.load("")):
        with pytest.raises(LogError, match="make a logbook"):
            use()
    log.close()


def test_adif_there_and_back(book):
    book.add(QSO)
    book.add(QSO | {"mode": "MFSK", "submode": "FT4", "start": "2026-12-30 23:59:30", "end": "2026-12-31 00:00:30"})
    text = book.export()[1]
    assert text.isascii() and "<FREQ:9>14.076500" in text and "<NAME:3>Zoe" in text and "<SUBMODE:3>FT4" in text
    assert "<QSO_DATE:8>20261230 <TIME_ON:6>235930 <QSO_DATE_OFF:8>20261231 <TIME_OFF:6>000030" in text
    assert book.load(text) == {"added": 0, "double": 2, "refused": 0, "why": []}
    before = [{k: v for k, v in q.items() if k != "uid"} for q in book.find()["qsos"]]
    book.create({"name": "Copy", "station": "PA5DJ"})
    assert book.load(text)["added"] == 2
    after = [{k: v for k, v in q.items() if k != "uid"} for q in book.find()["qsos"]]
    assert after == [q | {"name": "Zoe"} for q in before]


def test_adif_of_other_programs(book):
    text = ("Made by <something> else <EOH><call:5>K1ABC<qso_date:8:D>20260102<time_on:4>1234<band:3>20m<mode:3>SSB<gridsquare:3>???<eor>"
            "<CALL:4>????<QSO_DATE:8>20260102<BAND:3>20m<MODE:2>CW<EOR><CALL:5>K1ABD<EOR>")  # fmt: skip
    assert len(from_adif(text)) == 3
    assert from_adif("<NAME:4>Zoë<BAND:3>20m<NAME:4>Zoë<EOR>") == [{"NAME": "Zoë", "BAND": "20m"}]  # counted in bytes
    done = book.load(text)
    assert (done["added"], done["refused"]) == (1, 2) and done["why"][1] == "K1ABD: a QSO without a date"
    assert book.find()["qsos"][0]["start"] == "2026-01-02 12:34:00"


def test_pages(book):
    book.load("<EOH>" + "".join(
        f"<CALL:6>K1A{n:03d}<QSO_DATE:8>20260102<TIME_ON:6>{n // 60:02d}{n % 60:02d}00<BAND:3>20m<MODE:2>CW<EOR>".replace("K1A", "K1A")
        for n in range(PAGE + 5)))  # fmt: skip
    assert book.find()["count"] == PAGE + 5 and len(book.find()["qsos"]) == PAGE and len(book.find("", PAGE)["qsos"]) == 5


def test_over_the_web(tmp_path):
    async def test(app, browser, path):
        assert (await browser("/api/logbook", {"do": "books"}))[0] == 401
        await browser("/api/login", {"code": app.code})
        status, state = await browser("/api/logbook", {"do": "books"})
        assert [f["format"] for f in state.pop("formats")] == ["adif", "shackassistant"]
        assert (status, state) == (200, {
            "books": [], "current": None, "qrz": "", "servers": [], "kinds": {"shackassistant": "ShackAssistant"}, "link": {"state": "", "text": ""}, "news": 0, "uploads": []})  # fmt: skip
        assert (await browser("/api/logbook", {"do": "add", "fields": QSO}))[0] == 400
        status, state = await browser("/api/logbook", {"do": "create", "fields": HOME})
        assert status == 200 and state["books"][0]["station"] == "PA5DJ"
        assert (await browser("/api/logbook", {"do": "add", "fields": QSO}))[1]["books"][0]["qsos"] == 1
        assert (await browser("/api/logbook", {"do": "find", "text": "K1"}))[1]["qsos"][0]["name"] == "Zoë"
        status, out = await browser("/api/logbook", {"do": "export", "format": "adif"})
        text = out["text"]
        assert status == 200 and "<CALL:5>K1ABC" in text and out["file"] == "piscu-lan.adi"
        assert (await browser("/api/logbook", {"do": "export", "format": "shackassistant"}))[1]["file"] == "piscu-lan-shackassistant.adi"
        for wrong in ("log4om", None, []):
            assert (await browser("/api/logbook", {"do": "export", "format": wrong}))[0] == 400
        assert (await browser("/api/logbook", {"do": "import", "text": text}))[1]["double"] == 1
        assert (await browser("/api/logbook", {"do": "drop"}))[0] == 400
        assert json.dumps(app.digi.state())  # the station comes from the logbook
        assert app.digi.state()["station"] == {"call": "PA5DJ", "locator": "JO22TC", "logbook": "Home"}

    with_app(tmp_path, test, '[web]\nsetup_code = "123456"\n')


def test_sorted_and_worked_before(book):
    book.add(QSO)
    book.add(QSO | {"callsign": "A71ABC", "start": "2026-01-01 00:00:00", "freq": "7074000", "country": "Qatar"})
    assert [q["callsign"] for q in book.find("", 0, "callsign", False)["qsos"]] == ["A71ABC", "K1ABC"]
    assert [q["callsign"] for q in book.find("", 0, "freq", True)["qsos"]] == ["K1ABC", "A71ABC"]
    assert book.find("", 0, "uid; DROP", False)["count"] == 2 and book.find("qat")["count"] == 1
    book.add(QSO | {"start": "2026-12-31 18:45:00"})
    assert [q["start"][:10] for q in book.before("k1abc")] == ["2026-12-31", "2026-12-30"]
    # While it is typed: all that begin like this, the very station first.
    for call, day in (("K1ABCD", "2027-01-05"), ("F/K1ABC/P", "2027-01-02"), ("DL1XX/K1", "2027-01-03")):
        book.add(QSO | {"callsign": call, "start": f"{day} 10:00:00"})
    assert [q["callsign"] for q in book.before(" k1a")] == ["K1ABCD", "F/K1ABC/P", "K1ABC", "K1ABC"]
    assert [(q["callsign"], q["same"]) for q in book.before("K1ABC")] == [
        ("F/K1ABC/P", True), ("K1ABC", True), ("K1ABC", True), ("K1ABCD", False)]  # fmt: skip
    assert [q["callsign"] for q in book.before("K1ABC/M")] == ["F/K1ABC/P", "K1ABC", "K1ABC"]
    assert book.before("K") == book.before("K1%") == book.before("") == []


def test_a_logbook_of_an_older_version(tmp_path):
    import sqlite3

    log = Logbook(tmp_path / "logbook.db")
    log.open()
    log.create(HOME)
    log.add(QSO)
    log.close()
    db = sqlite3.connect(tmp_path / "logbook.db")
    db.execute("ALTER TABLE qso DROP COLUMN country")
    db.commit()
    db.close()
    log.open()
    assert log.find()["qsos"][0]["country"] == ""
    log.close()


def test_tells_what_changed(book):
    told = []
    book.changed = lambda what, uid: told.append((what, uid))
    uid = book.add(QSO)
    book.load("<EOH><CALL:5>W9XYZ<QSO_DATE:8>20260102<TIME_ON:4>1234<BAND:3>20m<MODE:2>CW<EOR>" + book.export()[1])
    imported = next(q["uid"] for q in book.find("W9XYZ")["qsos"])
    book.edit(uid, {"name": "Al"})
    book.remove(uid)
    with pytest.raises(LogError):
        book.remove(uid)
    assert told == [("add", uid), ("import", imported), ("change", uid), ("remove", uid)]


def test_adif_without_the_end(book):
    book.add(QSO)
    text = to_adif(book.find()["qsos"][0], end=False)
    assert "TIME_ON" in text and "_OFF" not in text


@pytest.mark.parametrize("written, adif", [
    (("USB", ""), ("SSB", "USB")), (("SSB", "LSB"), ("SSB", "LSB")), (("FT4", ""), ("MFSK", "FT4")), (("MFSK", "FT4"), ("MFSK", "FT4")),
    (("ft8", "FT8"), ("FT8", "")), (("PSK31", ""), ("PSK", "PSK31")), (("BPSK", ""), ("BPSK", "")), (("PSK31", "PSK31"), ("PSK", "PSK31")),
    (("CWR", ""), ("CW", "")), (("RTTYR", ""), ("RTTY", "")), (("DMR", ""), ("DIGITALVOICE", "DMR")), (("D-STAR", ""), ("DIGITALVOICE", "DSTAR")),
    (("OLIVIA 8/500", ""), ("OLIVIA", "OLIVIA 8/500")), (("JT65B", ""), ("JT65", "JT65B")), (("SSTV", ""), ("SSTV", "")), (("CW", ""), ("CW", "")),
])  # fmt: skip
def test_modes_as_other_programs_write_them(written, adif):
    assert mode_of(*written) == adif


# As ShackAssistant writes a QSO (Helpers/AdifHelper.cs).
SHACK = ("ShackAssistant ADIF Export\r\n<ADIF_VER:5>3.1.6\r\n<EOH>\r\n\r\n"
         "<CALL:6>DL1ABC <QSO_DATE:8>20261226 <TIME_ON:6>214217 <BAND:3>20m <MODE:3>SSB <SUBMODE:3>USB <FREQ:7>14.2725 <RST_SENT:5>59+30 "
         "<RST_RCVD:2>57 <NAME:4>Hans <GRIDSQUARE:4>JO62 <COUNTRY:7>Germany <DXCC:3>230 <CQZ:2>14 <ITUZ:2>28 <STATION_CALLSIGN:5>PA5DJ "
         "<APP_SHACKASSISTANT_MY_LOCATION:4>Home <QSL_SENT:1>Y <QSL_VIA:5>DL5XY <QSL_RCVD:1>N <LOTW_QSL_SENT:1>Y <LOTW_QSLSDATE:8>20261227 "
         "<POTA_REF:7>DE-0001 <SIG:4>POTA <SIG_INFO:7>DE-0001 <STX:3>001 <CONTEST_ID:9>CQ-WW-SSB <EOR>\r\n")  # fmt: skip


def test_shackassistant_there_and_back(book):
    assert book.load(SHACK)["added"] == 1
    qso = book.find()["qsos"][0]
    assert (qso["submode"], qso["freq"], qso["country"], qso["dxcc"], qso["qsl_via"]) == ("USB", "14272500", "Germany", "230", "DL5XY")
    assert "extra" not in qso
    book.edit(qso["uid"], {"comment": "QSL came"})
    before, after = from_adif(SHACK)[0], from_adif(book.export("shackassistant")[1])[0]
    before["FREQ"] = "14.272500"
    assert before | {"COMMENT": "QSL came"} == {k: v for k, v in after.items() if k != "MY_GRIDSQUARE"} and "TIME_OFF" not in after
    assert book.load(book.export()[1])["double"] == 1


def test_the_end_as_the_time_is_the_same_qso(book):
    book.add(QSO | {"end": "2026-12-30 18:49:00"})
    text = book.export()[1]
    assert "<TIME_OFF:6>184900" in text and "_OFF" not in book.export("shackassistant")[1]
    moved = text.replace("<TIME_ON:6>184500", "<TIME_ON:6>184900")
    assert book.load(moved) == {"added": 0, "double": 1, "refused": 0, "why": []}


def test_adif_with_odd_things(book):
    book.load("<EOH><CALL:5>K1ABC<QSO_DATE:8:D>20260102<TIME_ON:6:T>123456<BAND:3>20M<MODE:3>USB<NAME:4>Jose<NAME_INTL:4>José<NOTES:5>a < b"
              "<MY_RIG:7>FTDX10 <DXCC:3>291<EMPTY:0><EOR>")  # fmt: skip
    qso = book.find()["qsos"][0]
    assert (qso["name"], qso["comment"], qso["band"], qso["mode"], qso["submode"]) == ("José", "a < b", "20m", "SSB", "USB")
    text = book.export()[1]
    assert "<MY_RIG:6>FTDX10" in text and "<NAME:4>Jose" in text and "EMPTY" not in text and "INTL" not in text
    assert from_adif(text)[0]["COMMENT"] == "a < b"
    book.load("<EOH><CALL:5>K1ABD<QSO_DATE:8>20260102<BAND:3>20m<MODE:2>CW<APP_X:9000>" + "x" * 9000 + "<EOR>")
    assert "APP_X" not in book.export()[1]


def test_sorted_by_a_field_of_more(book):
    uids = [book.add(QSO | {"start": f"2026-12-0{i} 10:00:00"}) for i in (1, 2, 3)]
    found = {q["start"][9]: q["uid"] for q in book.find()["qsos"]}
    book.edit([found["1"]], {"more": {"QSLSDATE": "2026-12-20", "STX": "B7"}})
    book.edit([found["3"]], {"more": {"QSLSDATE": "2026-12-10", "STX": "A9"}})
    assert len(uids) == 3
    for field, order in (("QSLSDATE", "231"), ("STX", "231")):
        assert "".join(q["start"][9] for q in book.find("", 0, field, False)["qsos"]) == order
        assert "".join(q["start"][9] for q in book.find("", 0, field, True)["qsos"]) == order[::-1]
