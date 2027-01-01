"""A logbook of ShackAssistant's on a database server, used as ours."""

import json
import os

import pytest

from piscu_lan.web import shackassistant
from piscu_lan.web.logbook import Logbook, LogError
from piscu_lan.web.servers import Servers

from sql_server import FIELDS, Database, Server
from test_logbook import HOME, QSO
from test_web import with_app

LOGIN = ("NAS.local", "", "shack", "right")


@pytest.fixture
def base():
    base = Database()
    base.shack("a" * 32, callsign="DL1ABC", name="Hans", qsl_sent="Yes", comment="first", locator="JO62", country="Fed. Rep. of Germany")
    base.shack("b" * 32, callsign="G4XYZ", mode="FT4", submode="", time="18:46", frequency="14,08")
    return base


@pytest.fixture
def server(base):
    return Server(sa_pa5dj=base, sa_contest=Database(contest=True), sa_old=Database(fields=FIELDS[:20]), sa_new=Database(station=""))


@pytest.fixture
def book(tmp_path, server):
    servers = Servers(tmp_path / "sql.json", server)
    servers.save("", "nas.local", *LOGIN)
    log = Logbook(tmp_path / "logbook.db")
    log.open()
    log.remote = lambda *where: shackassistant.Remote(servers._login(where[0]), where[1], server, "piscu-lan")
    log.make = servers.make
    log.about = lambda call: {"country": "United States", "dxcc": "291", "cqz": "5", "ituz": "8"} if call.startswith("K") else {}
    log.connect("nas.local:3306", "sa_pa5dj")
    yield log
    log.close()


def calls(log):
    return [q["callsign"] for q in log.find()["qsos"]]


def test_the_logins(tmp_path, server):
    servers = Servers(tmp_path / "sql.json", server)
    for wrong, why in [(("", "nas", "", "a", "right"), "a name"), (("NAS", "nas/x", "", "a", "right"), "name or address"),
                       (("NAS", "nas", "x", "a", "right"), "port"), (("NAS", "nas", "", "", ""), "user name")]:  # fmt: skip
        with pytest.raises(LogError, match=why):
            servers.save("", *wrong)
    assert not servers.known() and not (tmp_path / "sql.json").exists()
    assert servers.save("", "Home", *LOGIN) == "nas.local:3306"
    if os.name == "posix":
        assert (tmp_path / "sql.json").stat().st_mode & 0o777 == 0o600
    # A second account on the same server, and another server.
    club = servers.save("", "Club", "nas.local", "", "club", "wrong")
    assert club == "nas.local:3306#2" and servers.save("", "Remote", "10.0.0.2", 3307, "me", "right") == "10.0.0.2:3307"
    with pytest.raises(LogError, match="did not accept"):
        servers.find(club)
    for double in (("home", "other", "", "a", "right"), ("Fourth", *LOGIN)):
        with pytest.raises(LogError, match="already"):
            servers.save("", *double)
    again = Servers(tmp_path / "sql.json", server)
    assert again.known() == servers.known() and [s["name"] for s in again.known()] == ["Home", "Club", "Remote"]
    assert again.known()[0] == {"server": "nas.local:3306", "name": "Home", "host": "nas.local", "port": 3306, "user": "shack", "kind": "shackassistant"}
    # The password stays with the same account, and does not go to another address.
    again.save("nas.local:3306", "Shack", "nas.local", 3306, "shack", "")
    with pytest.raises(LogError, match="password again"):
        again.save("nas.local:3306", "Shack", "elsewhere", 3306, "shack", "")
    # Trying keeps nothing; the saved password goes to its own account only.
    kept = (tmp_path / "sql.json").read_text()
    assert again.test("", *LOGIN) == again.test("nas.local:3306", "nas.local", "3306", "shack", "") == 4
    for wrong, why in ((("", "nas.local", "", "shack", "wrong"), "did not accept"), (("nas.local:3306", "elsewhere", "", "shack", ""), "password again"),
                       (("", *LOGIN, "log4om"), "choose the program")):  # fmt: skip
        with pytest.raises(LogError, match=why):
            again.test(*wrong)
    assert (tmp_path / "sql.json").read_text() == kept
    found = {b["database"]: b for b in again.find("nas.local:3306")}
    assert found["sa_pa5dj"] == {"database": "sa_pa5dj", "name": "pa5dj", "station": "PA5DJ", "qsos": 2, "contest": False}
    assert found["sa_contest"]["contest"]
    again.forget("nas.local:3306")
    assert [s["name"] for s in again.known()] == ["Club", "Remote"]
    with pytest.raises(LogError, match="no login"):
        again.find("nas.local:3306")
    again.forget()
    assert not (tmp_path / "sql.json").exists()


def test_a_login_from_before_they_had_names(tmp_path, server):
    (tmp_path / "sql.json").write_text(json.dumps({"nas:3306": {"host": "nas", "port": 3306, "user": "shack", "password": "right"}}))
    servers = Servers(tmp_path / "sql.json", server)
    assert servers.known()[0]["name"] == "nas" and servers.find("nas:3306")


def test_a_server_changes_and_goes(book, base):
    there = book.current["id"]
    book.create(HOME)
    book.create(HOME | {"name": "pa5dj on Shack"})
    book.choose(there)
    book.server_changed("nas.local:3306", "Shack")
    assert book.current["name"] == "pa5dj on Shack (2)" and book.sync() == 5
    book.server_gone("nas.local")  # another one
    assert len(book.books()["books"]) == 3
    book.server_gone("nas.local:3306")
    assert [b["name"] for b in book.books()["books"]] == ["Home", "pa5dj on Shack"] and book.current["name"] == "Home"
    assert len(base.rows()) == 2 and book.sync() == 3600


def test_open_it(book):
    assert book.current["name"] == "pa5dj on nas.local" and book.link == {"state": "ok", "text": ""}
    assert (book.current["station"], book.current["locator"]) == ("PA5DJ", "JO22TC")
    ft4, ssb = book.find()["qsos"]
    assert (ssb["callsign"], ssb["start"], ssb["freq"], ssb["name"]) == ("DL1ABC", "2026-12-30 18:45:00", "14272500", "Hans")
    assert (ft4["mode"], ft4["submode"], ft4["start"], ft4["freq"]) == ("MFSK", "FT4", "2026-12-30 18:46:00", "14080000")
    assert book.worked == {("DL1ABC", "20m"), ("G4XYZ", "20m")} and "<CALL:6>DL1ABC" in book.export()[1]


@pytest.mark.parametrize("database, why", [("sa_contest", "contest"), ("sa_old", "newest ShackAssistant"), ("sa_new", "station callsign"), ("sa_gone", "not on the server")])
def test_not_every_logbook(book, database, why):
    with pytest.raises(LogError, match=why):
        book.connect("nas.local:3306", database)
    assert len(book.books()["books"]) == 1 and book.current["name"] == "pa5dj on nas.local"


def test_log_a_qso(book, base):
    book.add(QSO | {"power": "50", "qth": "Boston"})
    assert calls(book)[0] in ("K1ABC", "G4XYZ") and book.books()["books"][0]["waiting"] == 1  # here at once
    book.sync()
    row = base.rows()[-1]
    assert (row["callsign"], row["date"], row["time"], row["qso_utc"], row["frequency"]) == (
        "K1ABC", "2026-12-30", "18:45:00", "2026-12-30 18:45:00", "14.0765")  # fmt: skip
    assert (row["my_callsign"], row["my_locator"], row["country"], row["dxcc"], row["origin"], row["origin_seq"], row["change_seq"]) == (
        "PA5DJ", "JO22TC", "United States", "291", "piscu-lan", 1, 3)  # fmt: skip
    assert row["my_location"] == "Home"
    assert len(row["uid"]) == 32 and book.books()["books"][0]["waiting"] == 0 and book.find()["count"] == 3
    assert book.sync() == 5 and len(base.rows()) == 3


def test_what_others_do_comes_in(book, base):
    base.shack("c" * 32, callsign="W9XYZ")
    base.shack("a" * 32, callsign="DL1ABD", name="Hans")
    base.db.execute("UPDATE seq SET n = n + 1")
    base.db.execute("UPDATE qso SET deleted = 1, change_seq = (SELECT n FROM seq) WHERE uid = ?", ("b" * 32,))
    news = book.news
    book.sync()
    assert sorted(calls(book)) == ["DL1ABD", "W9XYZ"] and book.news == news + 1
    assert book.worked == {("DL1ABD", "20m"), ("W9XYZ", "20m")}
    base.db.execute("UPDATE station SET value = 'PA5DJ/P' WHERE key = 'Callsign'")
    base.db.execute("UPDATE meta SET value = 'b' WHERE key = 'head_rev'")
    book.sync()
    assert book.current["station"] == "PA5DJ/P" and book.news == news + 1


def test_the_station_of_the_logbook(book, base, server):
    there, station = book.current["id"], {"station": "pa5dj/p", "locator": "jo33", "operator": "PD5DJ", "location": "On the  dyke"}
    for wrong in ({"station": "nobody"}, {"locator": ""}, {"locator": "ZZ"}, {"location": ""}, {"location": "x" * 81}, {"operator": "me"},
                  {"more": {"CQ Zone": "41"}}, {"more": {"EqslUser": "nobody"}}, {"more": {"CosPassword": "x"}}, {"more": {"Name": "a\nb"}}):  # fmt: skip
        with pytest.raises(LogError):
            book.change(there, station | wrong)
    assert dict(base.db.execute("SELECT * FROM station"))["Callsign"] == "PA5DJ"
    book.change(there, station)
    assert dict(base.db.execute("SELECT * FROM station")) == {
        "Callsign": "PA5DJ/P", "Locator": "JO33", "Operator": "PD5DJ", "Location": "On the dyke", "ClubLogPassword": "secret"}  # fmt: skip
    assert dict(base.db.execute("SELECT * FROM meta"))["head_rev"] != "a"  # the others see that it changed
    assert (book.current["station"], book.current["locator"]) == ("PA5DJ/P", "JO33")  # who we are from now on
    book.add(QSO)
    book.sync()
    row = base.rows()[-1]
    assert (row["my_callsign"], row["my_locator"], row["my_operator"], row["my_location"]) == ("PA5DJ/P", "JO33", "PD5DJ", "On the dyke")
    assert base.rows()[0]["my_callsign"] == ""  # what was logged before stays
    server.away = True
    with pytest.raises(LogError, match="does not answer"):
        book.change(there, station | {"station": "PA5DJ"})
    assert book.current["station"] == "PA5DJ/P"
    assert "secret" not in str([dict(r) for r in book._run("SELECT * FROM logbook")])


def test_the_whole_setup(book, base):
    there = book.current["id"]
    before = book.station_setup(there)
    assert (before["station"], before["location"]) == ("PA5DJ", "Home") and before["more"]["ClubLogPassword"] is True
    assert before["more"]["QRZAPI"] is False and before["more"]["QRZUpload"] is False and before["more"]["Name"] == ""
    assert "secret" not in json.dumps(before)
    book.change(there, {"more": {"Name": " Jan ", "Postalcode": "1234 ab", "CQ Zone": "14", "QRZUpload": True, "QRZAPI": "ab-cd", "ClubLogPassword": "",
                                 "EqslPassword": " p ", "EqslUser": "pa5dj/p"}})  # fmt: skip
    station = dict(base.db.execute("SELECT * FROM station"))
    assert station == {"Callsign": "PA5DJ", "Locator": "JO22tc", "Operator": "PA5DJ", "Location": "Home", "ClubLogPassword": "secret", "Name": "Jan",
                       "Postalcode": "1234 AB", "CQ Zone": "14", "QRZUpload": "True", "QRZAPI": "ab-cd", "EqslPassword": " p ", "EqslUser": "PA5DJ/P"}  # fmt: skip
    after = book.station_setup(there)["more"]
    assert after["QRZAPI"] is after["QRZUpload"] is True and after["Name"] == "Jan"
    book.change(there, {"more": {"ClubLogPassword": None, "QRZUpload": False}})
    station = dict(base.db.execute("SELECT * FROM station"))
    assert (station["ClubLogPassword"], station["QRZUpload"], station["QRZAPI"]) == ("", "False", "ab-cd")
    book.create(HOME)
    with pytest.raises(LogError, match="not on a server"):
        book.station_setup(book.current["id"])


def test_change_only_what_was_changed(book, base):
    uid = next(q["uid"] for q in book.find("DL1ABC")["qsos"])
    base.shack("a" * 32, callsign="DL1ABC", name="Hans", comment="from the shack", origin_seq=40)  # not fetched yet
    book.edit(uid, {"name": "Hansi", "power": "50"})
    book.sync()
    row = base.rows("uid LIKE 'aaa%'")[0]
    assert (row["name"], row["comment"], row["qsl_sent"]) == ("Hansi", "from the shack", "Yes")
    # ShackAssistant takes the version with the highest number.
    assert (row["origin"], row["origin_seq"]) == ("piscu-lan", 41)
    assert book.find("DL1ABC")["qsos"][0]["comment"] == "from the shack"
    book.edit(uid, {"start": "2026-12-29 10:00:00"})
    book.sync()
    row = base.rows("uid LIKE 'aaa%'")[0]
    assert (row["date"], row["time"], row["qso_utc"], row["origin_seq"]) == ("2026-12-29", "10:00:00", "2026-12-29 10:00:00", 42)


def test_the_other_fields(book, base):
    base.shack("a" * 32, callsign="DL1ABC", qsl_sent="Yes", qsl_sent_date="2026-12-31", qsl_sent_via="Bureau", lotw_received="R", eqsl_ag="Y",
               swl_received="1", swl_callsign="NL1", received_exchange="NH", sent_exchange="007", my_location="Shed", transmitter="FTDX10")  # fmt: skip
    book.sync()
    uid = book.uids("DL1ABC")[0]
    there = {"QSL_SENT": "Y", "QSLSDATE": "2026-12-31", "QSL_SENT_VIA": "B", "LOTW_QSL_RCVD": "R", "EQSL_AG": "Y", "swl_received": "Y",
             "swl_callsign": "NL1", "SRX": "NH", "STX": "007", "my_location": "Shed", "transmitter": "FTDX10"}  # fmt: skip
    assert book.find("DL1ABC")["qsos"][0]["more"] == there
    assert "NL1" not in book.export()[1] and "FTDX10" not in book.export()[1]
    base.shack("a" * 32, callsign="DL1ABC", wwff_ref="DLFF-0001")  # not fetched yet
    book.edit(uid, {"more": {"QSL_SENT": "N", "QSLSDATE": "", "QSL_RCVD": "Y", "QSLRDATE": "2027-01-01", "QSL_RCVD_VIA": "D", "swl_received": "", "SRX": "12"}})
    now = {k: v for k, v in there.items() if k not in ("QSLSDATE", "swl_received")} | {
        "QSL_SENT": "N", "QSL_RCVD": "Y", "QSLRDATE": "2027-01-01", "QSL_RCVD_VIA": "D", "SRX": "12"}  # fmt: skip
    assert book.find("DL1ABC")["qsos"][0]["more"] == now  # at once
    book.sync()
    row = base.rows("uid LIKE 'aaa%'")[0]
    assert (row["qsl_sent"], row["qsl_sent_date"] or "", row["qsl_sent_via"], row["qsl_received"], row["qsl_received_date"], row["qsl_received_via"]) == (
        "No", "", "Bureau", "Yes", "2027-01-01", "Direct")  # fmt: skip
    assert (str(row["swl_received"]), row["received_exchange"], row["sent_exchange"], row["wwff_ref"]) == ("0", "12", "007", "DLFF-0001")
    assert book.find("DL1ABC")["qsos"][0]["more"] == now | {"WWFF_REF": "DLFF-0001"}


def test_several_at_once(book, base, server):
    server.away = True
    book.edit(book.uids(), {"comment": "both", "more": {"CONTEST_ID": "FD"}})
    assert [(q["comment"], q["more"]["CONTEST_ID"]) for q in book.find()["qsos"]] == [("both", "FD")] * 2
    server.away = False
    book.sync()
    assert [(r["comment"], r["contest"]) for r in base.rows()] == [("both", "FD")] * 2
    assert base.rows("uid LIKE 'aaa%'")[0]["qsl_sent"] == "Yes"
    book.remove(book.uids())
    book.sync()
    assert base.rows() == [] and len(base.rows("deleted = 1")) == 2


def test_reports_of_listeners_are_not_uploaded(book, base):
    base.shack("c" * 32, callsign="NL123", swl="1")
    base.db.execute("INSERT INTO station VALUES ('QRZUpload', 'True')")
    base.db.execute("UPDATE meta SET value = 'b' WHERE key = 'head_rev'")
    book.sync()
    book.upload(book.uids(), "qrz")
    assert book.upload_counts(book.current["id"]) == {("qrz", "waiting"): 2}


def test_an_older_copy_is_read_again(book, base):
    book._run("DELETE FROM meta WHERE key = 'copied_swl'")
    book._run("UPDATE qso SET extra = ''")
    book.close()
    book.open()
    book.sync()
    assert book.find("DL1ABC")["qsos"][0]["more"] == {"QSL_SENT": "Y"}


def test_delete(book, base):
    uid = next(q["uid"] for q in book.find("DL1ABC")["qsos"])
    base.shack("a" * 32, callsign="DL1ABC", origin_seq=7)
    book.remove(uid)
    book.sync()
    row = base.rows("uid LIKE 'aaa%'")[0]
    assert (row["deleted"], row["origin"], row["origin_seq"]) == (1, "piscu-lan", 8) and calls(book) == ["G4XYZ"]


def test_deleted_there_stays_deleted(book, base):
    uid = next(q["uid"] for q in book.find("DL1ABC")["qsos"])
    base.db.execute("UPDATE seq SET n = 3")
    base.db.execute("UPDATE qso SET deleted = 1, change_seq = 3 WHERE uid LIKE 'aaa%'")
    book.edit(uid, {"name": "Hansi"})
    book.sync()
    assert base.rows("uid LIKE 'aaa%'")[0]["name"] == "Hans" and calls(book) == ["G4XYZ"]


def test_the_server_is_away(book, base, server, tmp_path):
    server.away = True
    uid = book.add(QSO)
    book.edit(uid, {"name": "Al"})
    book.remove(next(q["uid"] for q in book.find("G4XYZ")["qsos"]))
    assert book.sync() == 30 and book.link["state"] == "away" and "nas.local" in book.link["text"]
    assert sorted(calls(book)) == ["DL1ABC", "K1ABC"] and book.books()["books"][0]["waiting"] == 3
    book.close()
    book.open()  # also after a restart
    assert book.link["state"] == "reading" and sorted(calls(book)) == ["DL1ABC", "K1ABC"]
    base.shack("c" * 32, callsign="W9XYZ")
    server.away = False
    assert book.sync() == 5 and book.link["state"] == "ok"
    assert [(r["callsign"], r["name"], r["deleted"]) for r in base.rows("1")][1:] == [("G4XYZ", "", 1), ("W9XYZ", "", 0), ("K1ABC", "Al", 0)]
    assert sorted(calls(book)) == ["DL1ABC", "K1ABC", "W9XYZ"]


def test_an_answer_that_got_lost(book, base):
    book.add(QSO)
    waiting = book._run("SELECT * FROM waiting").fetchone()
    book.sync()
    book._run("INSERT INTO waiting VALUES (?, ?, ?, ?, ?)", tuple(waiting))  # as if we never heard that it was done
    base.db.execute("UPDATE qso SET name = 'better' WHERE callsign = 'K1ABC'")
    book.sync()
    assert [r["name"] for r in base.rows() if r["callsign"] == "K1ABC"] == ["better"]


def test_no_rights(book, base, server):
    server.read_only = True
    book.add(QSO)
    assert book.sync() == 60 and book.link["state"] == "refused" and "may not change" in book.link["text"]
    assert len(base.rows()) == 2 and book.books()["books"][0]["waiting"] == 1
    server.read_only = False
    book.sync()
    assert len(base.rows()) == 3


def test_another_logbook_under_the_same_name(book, server):
    server.databases["sa_pa5dj"] = new = Database()
    new.db.execute("UPDATE meta SET value = 'two' WHERE key = 'logbook_id'")
    for n in range(5):
        new.shack(f"{n:032d}", callsign=f"M{n}ABC")
    book.add(QSO)
    book.sync()
    assert sorted(calls(book)) == ["K1ABC", *(f"M{n}ABC" for n in range(5))]


def test_many_at_once(book, base, monkeypatch):
    monkeypatch.setattr(shackassistant, "PAGE", 50)
    text = "<EOH>" + "".join(f"<CALL:6>K{n % 10}A{n:03d}"[:17] + f"<QSO_DATE:8>20260102<TIME_ON:6>{n // 60:02d}{n % 60:02d}00<BAND:3>20m<MODE:2>CW<POTA_REF:7>US-0001<EOR>" for n in range(230))
    text = text.replace("<CALL:6>", "<CALL:6>")
    done = book.load(text)
    assert done["added"] == 230, done
    book.sync()
    assert len(base.rows()) == 232 and base.rows()[-1]["pota_ref"] == "US-0001" and book.find()["count"] == 232
    assert "<POTA_REF:7>US-0001" in book.export()[1] and book.load(text)["double"] == 230


def test_next_to_a_logbook_on_the_pi(book, base):
    there = book.current["id"]
    book.create(HOME)
    book.add(QSO)
    assert book.link["state"] == "" and book.sync() == 3600 and len(base.rows()) == 2
    book.choose(there)
    assert book.link["state"] == "reading" and book.sync() == 5
    book.connect("nas.local:3306", "sa_pa5dj")  # the same one again
    assert len(book.books()["books"]) == 2
    book.remove_book(there, "pa5dj on nas.local")
    assert len(base.rows()) == 2 and [b["name"] for b in book.books()["books"]] == ["Home"]


def test_nothing_makes_or_alters_a_table(book, server):
    book.add(QSO)
    book.sync()
    assert not [s for s in server.said if any(w in s.upper().split() for w in ("CREATE", "ALTER", "DROP", "DELETE", "REPLACE"))]


NEW = {"name": "Field Day 2027!", "station": "pa5dj/p", "locator": "jo33aa", "operator": "", "location": " On  the dyke "}


def test_make_one_on_the_server(book, server):
    book.create(NEW, "nas.local:3306")
    made = server.databases["sa_field_day_2027"]
    assert book.current["name"] == "field_day_2027 on nas.local" and book.link["state"] == "ok"
    assert dict(made.db.execute("SELECT key, value FROM station")) == {
        "Callsign": "PA5DJ/P", "Locator": "JO33AA", "Operator": "PA5DJ/P", "Location": "On the dyke"}  # fmt: skip
    meta = dict(made.db.execute("SELECT key, value FROM meta"))
    assert (meta["schema"], meta["book_version"], meta["logbook_id"], len(meta["head_rev"])) == ("1", "3.8", "", 32)
    assert {t for (t,) in made.db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")} >= shackassistant.TABLES.keys()
    book.add(QSO)
    book.sync()
    (row,) = made.rows()
    assert (row["callsign"], row["my_callsign"], row["change_seq"], row["swl"], row["comment"]) == ("K1ABC", "PA5DJ/P", 1, 0, QSO.get("comment", row["comment"]))
    # The same name once more, also when only its signs differ: the one that is there stays as it is.
    server.said.clear()
    with pytest.raises(LogError, match="already a logbook called field_day_2027"):
        book.create(NEW | {"name": "field day 2027"}, "nas.local:3306")
    assert len(made.rows()) == 1 and not [s for s in server.said if s.startswith(("CREATE", "INSERT", "UPDATE"))]


def test_take_the_qsos_along(book, server):
    book.create({"name": "Pi", "station": "PA5DJ", "locator": "JO22TC"})
    here = book.current["id"]
    book.add(QSO | {"name": "Zoë", "station": "PA5DJ/P"})
    book.add(QSO | {"callsign": "K2ABC"})
    book.set_uploads(here, ["qrz"])
    book.create(NEW | {"name": "Zoë's log"}, "nas.local:3306", take=True)
    book.sync()
    rows = server.databases["sa_zoë_s_log"].rows()
    assert sorted((r["callsign"], r["name"], r["my_callsign"]) for r in rows) == [("K1ABC", "Zoë", "PA5DJ/P"), ("K2ABC", "Zoë", "PA5DJ")]
    assert book.upload_counts(book.current["id"]) == {} and book.books()["books"][-1]["waiting"] == 0
    assert next(b for b in book.books()["books"] if b["id"] == here)["qsos"] == 2  # still there


def test_making_one_that_fails(book, server):
    current = book.current["id"]
    for wrong, why in (({"location": ""}, "location"), ({"locator": ""}, "locator"), ({"name": "!!"}, "letters"), ({"station": ""}, "")):
        with pytest.raises(LogError, match=why):
            book.create(NEW | wrong, "nas.local:3306")
    server.no_rights = True
    with pytest.raises(LogError, match="no rights"):
        book.create(NEW, "nas.local:3306")
    assert len(server.databases) == 4
    # Broken off halfway: it can be made again.
    server.no_rights, server.breaks_at = False, "EXISTS qso"
    with pytest.raises(LogError, match="does not answer"):
        book.create(NEW, "nas.local:3306")
    assert book.current["id"] == current
    server.breaks_at = ""
    book.create(NEW, "nas.local:3306")
    assert book.current["station"] == "PA5DJ/P"
    # Something else under that name is left alone.
    server.databases["sa_else"] = other = Database(empty=True)
    other.db.execute("CREATE TABLE wordpress (id)")
    with pytest.raises(LogError, match="already"):
        book.create(NEW | {"name": "else"}, "nas.local:3306")
    assert len(other.db.execute("SELECT name FROM sqlite_master").fetchall()) == 1


def test_over_the_web(tmp_path, base, server):
    async def test(app, browser, path):
        app.servers._connect = server
        await browser("/api/login", {"code": app.code})
        login = {"do": "sql-save", "name": "NAS", "host": "nas", "port": "3306", "user": "shack", "password": "wrong"}
        assert (await browser("/api/logbook", login))[0] == 200
        assert (await browser("/api/logbook", {"do": "sql-find", "server": "nas:3306"}))[0] == 400
        status, state = await browser("/api/logbook", login | {"server": "nas:3306", "password": "right"})
        assert status == 200 and state["servers"][0]["user"] == "shack" and "right" not in json.dumps(state)
        assert len((await browser("/api/logbook", {"do": "sql-find", "server": "nas:3306"}))[1]["books"]) == 4
        status, state = await browser("/api/logbook", {"do": "sql-open", "server": "nas:3306", "database": "sa_pa5dj"})
        assert status == 200 and state["books"][0]["qsos"] == 2 and state["link"]["state"] == "ok"
        assert (await browser("/api/logbook", {"do": "add", "fields": QSO}))[0] == 200
        for _ in range(100):
            if len(base.rows()) == 3:
                break
            await __import__("asyncio").sleep(0.05)
        assert len(base.rows()) == 3  # at once, not at the next round
        assert app.digi.state()["station"]["call"] == "PA5DJ"
        status, state = await browser("/api/logbook", {"do": "create", "server": "nas:3306", "fields": NEW})
        assert status == 200 and "sa_field_day_2027" in server.databases and app.digi.state()["station"]["call"] == "PA5DJ/P"
        assert (await browser("/api/logbook", login | {"do": "sql-test"}))[0] == 400
        assert (await browser("/api/logbook", login | {"do": "sql-test", "password": "right"}))[1] == {"books": 5}
        assert state["kinds"] == {"shackassistant": "ShackAssistant"}
        state = (await browser("/api/logbook", {"do": "sql-forget", "server": "nas:3306"}))[1]
        assert state["servers"] == state["books"] == [] and len(base.rows()) == 3

    with_app(tmp_path, test, '[web]\nsetup_code = "123456"\n')
