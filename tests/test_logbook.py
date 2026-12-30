"""The logbooks on the Pi."""

import json

import pytest

from piscu_lan.web.logbook import PAGE, Logbook, LogError, from_adif, to_adif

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
    text = book.export()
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
        assert await browser("/api/logbook", {"do": "books"}) == (200, {"books": [], "current": None, "qrz": ""})
        assert (await browser("/api/logbook", {"do": "add", "fields": QSO}))[0] == 400
        status, state = await browser("/api/logbook", {"do": "create", "fields": HOME})
        assert status == 200 and state["books"][0]["station"] == "PA5DJ"
        assert (await browser("/api/logbook", {"do": "add", "fields": QSO}))[1]["books"][0]["qsos"] == 1
        assert (await browser("/api/logbook", {"do": "find", "text": "K1"}))[1]["qsos"][0]["name"] == "Zoë"
        status, text = await browser("/api/logbook.adi")
        assert status == 200 and b"<CALL:5>K1ABC" in text
        assert (await browser("/api/logbook", {"do": "import", "text": text.decode()}))[1]["double"] == 1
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
    book.load("<EOH><CALL:5>W9XYZ<QSO_DATE:8>20260102<TIME_ON:4>1234<BAND:3>20m<MODE:2>CW<EOR>" + book.export())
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
