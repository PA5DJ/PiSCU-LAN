"""The queue that sends logged QSOs on. The services are stood in for; one test has them on 127.0.0.1."""

import asyncio
import json
import logging
import os
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from piscu_lan.web import logbook, services, upload
from piscu_lan.web.logbook import Logbook, LogError
from piscu_lan.web.upload import Uploads

from test_logbook import HOME, QSO
from test_shackassistant import base, book, server  # noqa: F401 (fixtures)
from test_web import with_app

ADDED = {"qrz": "RESULT=OK&LOGID=5", "hrdlog": "<insert>1</insert><id>5</id>", "eqsl": "Result: 1 out of 1 records added",
         "clublog": '{"status": "created", "qsoid": 5}'}  # fmt: skip
KEYS = {"QRZAPI": "Key-1", "HrdLogCode": "Code-1", "EqslPassword": " Pass 1 ", "ClubLogToken": "cl_1"}
ALL_ON = {"more": {flag: True for flag in services.FLAGS.values()} | KEYS}


class Services:
    """Stands in for services.fetch."""

    def __init__(self):
        self.got, self.says = [], {}

    def __call__(self, url, body, headers):
        name = next(n for n, u in services.URLS.items() if u == url)
        self.got.append((name, body.decode(), headers))
        answer = self.says.get(name, ADDED[name])
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, tuple) else (201 if name == "clublog" else 200, "", answer)

    def names(self):
        return [name for name, *_ in self.got]


@pytest.fixture
def clock(monkeypatch):
    """Moves the time."""
    ahead = [0.0]
    now, count = time.time, time.monotonic

    class Clock:
        strftime, gmtime = staticmethod(time.strftime), staticmethod(time.gmtime)
        time = staticmethod(lambda: now() + ahead[0])
        monotonic = staticmethod(lambda: count() + ahead[0])

        @staticmethod
        def forward(seconds):
            ahead[0] += seconds

    monkeypatch.setattr(logbook, "time", Clock)
    monkeypatch.setattr(upload, "time", Clock)
    return Clock


@pytest.fixture
def home(tmp_path):
    log = Logbook(tmp_path / "logbook.db")
    log.open()
    log.create(HOME)
    yield log
    log.close()


@pytest.fixture
def out():
    return Services()


@pytest.fixture
def ups(tmp_path, home, out):
    return Uploads(tmp_path / "uploads.json", home, out, lambda: True)


def marks(log, call="K1ABC"):
    """The services that a QSO still has to go to, or that refused it."""
    return dict(tuple(r) for r in log._run("SELECT upload.service, upload.state FROM upload JOIN qso USING (uid) WHERE callsign = ?", (call,)))


def go(ups, *names):
    return [ups.step(name) for name in names or services.NAMES]


def test_from_the_logbook_to_all_four(ups, home, out, clock):
    home.add(QSO)
    ups.save(1, ALL_ON)
    assert go(ups) == [False] * 4 and marks(home) == {}  # from now on, not what was there already
    home.add(QSO | {"callsign": "K2ABC"})
    assert set(marks(home, "K2ABC").values()) == {"waiting"} and [s["waiting"] for s in ups.state()] == [1] * 4
    assert go(ups) == [True] * 4 and go(ups) == [False] * 4
    assert out.names() == [*services.NAMES] and marks(home, "K2ABC") == {}
    assert [(s["on"], s["waiting"], s["why"]) for s in ups.state()] == [(True, 0, "")] * 4
    uid = home.find("K2ABC")["qsos"][0]["uid"]
    home.edit(uid, {"callsign": "K3ABC"})
    assert marks(home, "K3ABC") == {} and go(ups) == [False] * 4  # not a second time


def test_send_some_by_hand(ups, home, out, clock):
    uids = [home.add(QSO | {"callsign": call}) for call in ("K1ABC", "K2ABC", "K3ABC")]
    with pytest.raises(LogError, match="switch it on"):
        ups.send("qrz", uids)
    ups.save(1, ALL_ON)
    ups.send("qrz", uids[:2])
    assert marks(home) == marks(home, "K2ABC") == {"qrz": "waiting"} and marks(home, "K3ABC") == {}
    home._run("UPDATE upload SET state = 'refused', tries = 4")
    ups.send("qrz", uids[:2])  # again
    assert marks(home) == {"qrz": "waiting"} and go(ups, "qrz", "qrz", "qrz") == [True, True, False] and out.names() == ["qrz", "qrz"]
    with pytest.raises(LogError):
        ups.send("nobody", uids)


def test_an_import_stays_here(ups, home, out, clock):
    home.add(QSO)
    text = home.export()[1]
    home.create(HOME | {"name": "Second"})
    ups.save(2, ALL_ON)
    assert home.load(text)["added"] == 1 and marks(home) == {}
    clock.forward(999)
    assert go(ups) == [False] * 4 and out.got == []


def test_each_logbook_its_own_login(ups, home, out, clock):
    ups.save(1, {"more": {"QRZUpload": True, "QRZAPI": "Key-1"}})
    home.add(QSO)
    home.create(HOME | {"name": "Club", "station": "PI4ABC"})
    home.add(QSO)
    ups.save(2, {"more": {"QRZUpload": True, "QRZAPI": "Key-2"}})
    home.add(QSO)
    assert [ups.step("qrz") for _ in range(3)] == [True, True, False]
    assert sorted(("Key-1" in b, "PA5DJ" in b, "Key-2" in b, "PI4ABC" in b) for _, b, _ in out.got) == [(False, False, True, True), (True, True, False, False)]


def test_a_refused_login_stops_it(ups, home, out, clock, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    ups.save(1, {"more": {"QRZUpload": True, "QRZAPI": "Key-1"}})
    for call in ("K1ABC", "K2ABC"):
        home.add(QSO | {"callsign": call})
    out.says["qrz"] = "RESULT=FAIL&REASON=invalid api key Key-1"
    assert ups.step("qrz") and not ups.step("qrz")
    clock.forward(86400)
    ups = Uploads(tmp_path / "uploads.json", home, out, lambda: True)  # a restart
    assert not ups.step("qrz") and len(out.got) == 1
    (state,) = ups.state()
    assert state["paused"] and state["waiting"] == 2 and "***" in state["why"] and "Key-1" not in caplog.text
    ups.save(1, {"more": {"QRZAPI": "Key-1"}})
    assert not ups.step("qrz")  # the same one
    del out.says["qrz"]
    ups.save(1, {"more": {"QRZAPI": "Key-2"}})
    assert ups.step("qrz") and ups.step("qrz") and not ups.step("qrz") and "Key-2" in out.got[-1][1]
    out.says["qrz"] = "RESULT=AUTH"
    home.add(QSO | {"callsign": "K3ABC"})
    assert ups.step("qrz") and not ups.step("qrz")
    ups.again("qrz")  # the operator says so
    assert ups.step("qrz") and not ups.step("qrz")


def test_nothing_filled_in(ups, home, out, clock):
    ups.save(1, {"more": {"ClubLogUpload": True}})
    home.add(QSO)
    assert not ups.step("clublog") and out.got == [] and "no token" in ups.state()[0]["why"]
    ups.save(1, {"more": {"ClubLogToken": "cl_1"}})
    assert ups.step("clublog") and marks(home) == {}


def test_no_connection_and_back(ups, home, out, clock):
    ups.save(1, {"more": {"QRZUpload": True, "QRZAPI": "Key-1"}})
    for call in ("K1ABC", "K2ABC"):
        home.add(QSO | {"callsign": call})
    out.says["qrz"] = urllib.error.URLError("no route")
    for minutes in (1, 5, 15, 60, 60):
        assert ups.step("qrz") and not ups.step("qrz")
        assert "no route" in ups.state()[0]["why"]
        clock.forward(minutes * 60 - 5)
        assert not ups.step("qrz")
        clock.forward(6)
    out.says["qrz"] = 429, "7200", ""
    assert ups.step("qrz")
    clock.forward(7100)
    assert not ups.step("qrz")
    clock.forward(101)
    out.says["qrz"] = 503, "", ""
    assert ups.step("qrz")
    clock.forward(3601)
    del out.says["qrz"]
    assert ups.step("qrz") and ups.step("qrz") and marks(home) == marks(home, "K2ABC") == {}


def test_given_up_after_a_week(ups, home, out, clock):
    ups.save(1, {"more": {"QRZUpload": True, "QRZAPI": "Key-1"}})
    home.add(QSO)
    clock.forward(8 * 86400)  # the Pi was off
    out.says["qrz"] = TimeoutError()
    for _ in range(4):
        assert ups.step("qrz") and marks(home) == {"qrz": "waiting"}
        clock.forward(3601)
    assert ups.step("qrz") and marks(home) == {"qrz": "refused"}
    assert ups.state()[0]["again"]
    ups.again("qrz")
    del out.says["qrz"]
    assert ups.step("qrz") and marks(home) == {}


def test_a_refused_qso(ups, home, out, clock):
    ups.save(1, {"more": {"EqslUpload": True, "EqslPassword": "x"}})
    home.add(QSO)
    out.says["eqsl"] = "Warning: Bad Mode<BR>Result: 0 out of 1 records added"
    assert ups.step("eqsl") and not ups.step("eqsl")
    qso = home.find()["qsos"][0]
    assert marks(home) == {"eqsl": "refused"} and ups.state()[0]["refused"] == 1
    home.edit(qso["uid"], {"received": "57"})  # corrected: again
    del out.says["eqsl"]
    assert ups.step("eqsl") and marks(home) == {}
    out.says["eqsl"] = "Warning: Bad Mode<BR>Result: 0 out of 1 records added"
    home.add(QSO | {"callsign": "K2ABC"})
    assert ups.step("eqsl")
    ups.skip("eqsl")
    assert ups.state()[0]["refused"] == 0


def test_answers_that_nobody_understands(ups, home, out, clock):
    ups.save(1, {"more": {"QRZUpload": True, "QRZAPI": "Key-1"}})
    for n in range(5):
        home.add(QSO | {"callsign": f"K{n}ABC"})
    out.says["qrz"] = "<html>Welcome to the hotel, Key-1"
    assert [ups.step("qrz") for _ in range(4)] == [True] * 3 + [False]
    assert ups.state()[0]["paused"] and "Key-1" not in json.dumps([ups.state(), home.find()])


def test_skip_off_and_removed(ups, home, out, clock):
    ups.save(1, ALL_ON)
    home.add(QSO)
    uid = home.find()["qsos"][0]["uid"]
    ups.skip("qrz")
    ups.skip("hrdlog")
    assert set(marks(home)) == {"eqsl", "clublog"}
    ups.save(1, {"more": {"EqslUpload": False}})
    assert go(ups) == [False, False, False, True] and out.names() == ["clublog"]
    assert next(s for s in ups.state() if s["service"] == "eqsl")["why"] == "switched off"
    home.remove(uid)
    assert home.upload_counts(1) == {}
    with pytest.raises(LogError):
        ups.again("lotw")


def test_another_callsign(ups, home, out, clock):
    ups.save(1, {"more": {"QRZUpload": True, "QRZAPI": "Key-1"}})
    home.add(QSO | {"station": "PA5DJ/P"})
    assert ups.step("qrz") and out.got == [] and marks(home) == {"qrz": "refused"}


def test_not_without_the_time(home, tmp_path, out, clock):
    right = [False]
    ups = Uploads(tmp_path / "uploads.json", home, out, lambda: right[0])
    ups.save(1, ALL_ON)
    home.add(QSO)
    assert go(ups) == [False] * 4 and "clock" in ups.state()[0]["why"]
    right[0] = True
    assert go(ups) == [True] * 4


def test_the_setup(ups, home, tmp_path):
    ups.save(1, ALL_ON | {"more": ALL_ON["more"] | {"EqslUser": "pa5dj"}})
    shown = ups.setup(1)["more"]
    assert shown["QRZAPI"] is True and shown["QRZUpload"] is True and shown["EqslUser"] == "PA5DJ" and "HrdLogOnAir" not in shown
    assert not any(value in json.dumps([shown, ups.state(), home.books()]) for value in KEYS.values())
    if os.name == "posix":
        assert (tmp_path / "uploads.json").stat().st_mode & 0o777 == 0o600
    ups.save(1, {"more": {"QRZAPI": "", "HrdLogCode": None}})
    shown = ups.setup(1)["more"]
    assert shown["QRZAPI"] is True and shown["HrdLogCode"] is False
    for wrong in ({"ClubLogPassword": "x"}, {"ClubLogToken": "a b"}, {"ClubLogToken": "é"}, {"QRZAPI": "a\nb"}, {"What": "x"}):
        with pytest.raises(LogError):
            ups.save(1, {"more": wrong})
    # Another logbook with the same number does not get them.
    home.remove_book(1, "Home")
    ups.tidy()
    home.create(HOME)
    assert home.current["id"] == 1 and ups.setup(1)["more"]["QRZAPI"] is False and home.current["uploads"] == ""
    ups.save(1, ALL_ON)
    ups.forget()
    assert not (tmp_path / "uploads.json").exists() and home.current["uploads"] == "" and ups.setup(1)["more"]["QRZAPI"] is False


def test_a_logbook_of_shackassistant(book, base, server, tmp_path, out, clock):  # noqa: F811
    ups = Uploads(tmp_path / "uploads.json", book, out, lambda: True)
    assert ups.setup(1)["more"]["ClubLogPassword"] is True
    server.uploads = True
    ups.save(1, {"locator": "JO22", "more": {"QRZUpload": True, "QRZAPI": "Key-1", "ClubLogUpload": True, "ClubLogToken": "cl_1"}})
    station = dict(base.db.execute("SELECT key, value FROM station"))
    assert station["QRZAPI"] == "Key-1" and station["Locator"] == "JO22" and "ClubLogToken" not in station
    assert ups.setup(1)["more"]["ClubLogToken"] is True and book.current["uploads"] == "qrz clublog"
    base.shack("c" * 32, callsign="G9XYZ")  # logged there: not for us
    book.add(QSO)
    book.sync()
    assert len(base.rows()) == 4 and book.upload_counts(1) == {("qrz", "waiting"): 1, ("clublog", "waiting"): 1}
    server.away = True
    assert go(ups) == [False] * 4 and "on the server" in ups.state()[0]["why"]
    server.away = False
    clock.forward(61)
    assert go(ups) == [True, False, False, True] and marks(book) == {}
    book.sync()  # comes back from the server as it went
    base.shack(book.find("K1ABC")["qsos"][0]["uid"].partition(":")[2], name="Changed", time="18:45:30")
    book.sync()
    # Switched on in ShackAssistant itself.
    base.db.execute("INSERT INTO station VALUES ('EqslUpload', 'True'), ('EqslPassword', ' x ')")
    base.db.execute("UPDATE meta SET value = 'new' WHERE key = 'head_rev'")
    book.sync()
    assert book.current["uploads"] == "qrz eqsl clublog"
    book.add(QSO | {"callsign": "K9ABC"})
    assert ups.step("eqsl") and "\r\n\r\n x \r\n" in out.got[-1][1]
    # Deleted there: not sent.
    uid = book.add(QSO | {"callsign": "K8ABC"})
    book.sync()
    base.shack(uid.partition(":")[2], deleted=1)
    book.sync()
    assert {n for (_, state), n in book.upload_counts(1).items() if state == "waiting"} == {1}  # K9ABC, for the two others


def test_eqsl_is_marked_in_shackassistant(book, base, server, tmp_path, out, clock):  # noqa: F811
    server.uploads = True
    base.db.execute("INSERT INTO station VALUES ('EqslUpload', 'True'), ('EqslPassword', 'x'), ('QRZUpload', 'True'), ('QRZAPI', 'k')")
    base.db.execute("UPDATE meta SET value = 'new' WHERE key = 'head_rev'")
    book.sync()
    ups = Uploads(tmp_path / "uploads.json", book, out, lambda: True)
    today = time.strftime("%Y-%m-%d", time.gmtime())

    def there(call):
        return next((r["eqsl_sent"], r["eqsl_sent_date"], r["sent"]) for r in base.rows() if r["callsign"] == call)

    book.add(QSO)
    book.sync()
    told = []
    book.changed = lambda what, uid: told.append(what)
    assert ups.step("qrz") and there("K1ABC")[:2] == ("", "") and told == []  # nothing there for QRZ
    assert ups.step("eqsl") and told == ["flag"]  # goes to the server at once
    book.sync()
    assert there("K1ABC") == ("Y", today, QSO["sent"]) and marks(book) == {}
    # Sent before the server heard of the QSO, and it was there already.
    book.add(QSO | {"callsign": "K9ABC"})
    out.says["eqsl"] = "Warning: Bad record: Duplicate"
    clock.forward(10)
    assert ups.step("eqsl")
    book.sync()
    assert there("K9ABC")[:2] == ("Y", today)
    # Refused: not marked.
    book.add(QSO | {"callsign": "K8ABC"})
    out.says["eqsl"] = "Error: Bad record: something else"
    clock.forward(10)
    ups.step("eqsl")
    book.sync()
    assert there("K8ABC")[:2] == ("", "")


def test_what_an_older_version_uploaded_is_marked_once(book, base, server, tmp_path, caplog):  # noqa: F811
    caplog.set_level(logging.INFO)
    uid = book.add(QSO)
    book._run("ALTER TABLE upload ADD COLUMN remote_id TEXT NOT NULL DEFAULT ''")
    book._run("ALTER TABLE upload ADD COLUMN sent TEXT NOT NULL DEFAULT ''")
    book._run("INSERT INTO upload (uid, service, logbook, state, made, next_try) VALUES (?, 'eqsl', 1, 'done', 0, 86400)", (uid,))
    book._run("INSERT INTO upload (uid, service, logbook, made, next_try) VALUES (?, 'qrz', 1, 0, 0)", (uid,))
    book._run("DELETE FROM meta WHERE key = 'eqsl_flagged'")
    book.sync()
    for _ in range(2):
        book.close()
        book.open()
        assert book._run("SELECT COUNT(*) FROM waiting").fetchone()[0] == (_ == 0)
        book.sync()
    assert [(r["eqsl_sent"], r["eqsl_sent_date"]) for r in base.rows() if r["callsign"] == "K1ABC"] == [("Y", "1970-01-02")]
    # What went is in the log, once; only what still has to go is in the database.
    assert [m for m in caplog.messages if "1970-01-02" in m] == [f"eQSL.cc: K1ABC 20m FT8 {QSO['start'][:16]} UTC: added on 1970-01-02 00:00 UTC"]
    assert marks(book) == {"qrz": "waiting"}
    assert not {"remote_id", "sent"} & {r[1] for r in book._run("PRAGMA table_info(upload)")}


def test_over_the_web(tmp_path, monkeypatch, caplog):
    """The whole way, to services on 127.0.0.1; one of them sends on to another address."""
    caplog.set_level(logging.DEBUG)
    got = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            got.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
            name = self.path[1:]
            self.send_response({"clublog": 201, "eqsl": 302}.get(name, 200))
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/elsewhere")
            self.end_headers()
            self.wfile.write(ADDED.get(name, "").encode())

        def log_message(self, *args):
            pass

    there = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=there.serve_forever, daemon=True).start()
    monkeypatch.setattr(services, "URLS", {n: f"http://127.0.0.1:{there.server_port}/{n}" for n in services.NAMES})

    async def test(app, browser, path):
        app.uploads._clock_set = lambda: True
        await browser("/api/login", {"code": app.code})
        await browser("/api/logbook", {"do": "create", "fields": HOME})
        said = [await browser("/api/logbook", {"do": "setup", "book": 1, "fields": ALL_ON}), await browser("/api/logbook", {"do": "station-setup", "book": 1})]
        assert [status for status, _ in said] == [200, 200] and said[1][1]["more"]["QRZAPI"] is True
        said.append(await browser("/api/logbook", {"do": "add", "fields": QSO}))
        for _ in range(100):
            await asyncio.sleep(0.05)
            if "waiting" not in marks(app.logbook).values():
                break
        assert marks(app.logbook) == {"eqsl": "refused"}
        said += [await browser("/api/logbook", {"do": "find"}), await browser("/api/logs", {"log": "uploads"})]
        lines = said[-1][1]["lines"]
        assert len(lines) == 4 and [e["text"].split(":")[0] for e in lines if e["level"] == "WARNING"] == ["eQSL.cc"]
        assert sorted(p for p, _ in got) == ["/clublog", "/eqsl", "/hrdlog", "/qrz"]  # nothing went elsewhere
        assert (await browser("/api/logbook", {"do": "upload-again", "service": "x"}))[0] == 400
        for value in KEYS.values():
            assert value.strip() not in json.dumps(said) and value.strip() not in caplog.text

    try:
        with_app(tmp_path, test, '[web]\nsetup_code = "123456"\n')
    finally:
        there.shutdown()
        there.server_close()
