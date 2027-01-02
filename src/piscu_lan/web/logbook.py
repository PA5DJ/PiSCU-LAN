"""The logbooks on the Pi: QSOs of every mode, in SQLite (/var/lib/piscu-lan/logbook.db).

There can be several logbooks, each with the station's callsign, locator and operator; one is in use.
Every QSO keeps the station data it was made with, and a ``uid`` of its own, so that other logbooks
(ShackAssistant's, or one on the internet) can be brought up to date from here later on.

Modes are ADIF's: SSB with submode USB or LSB, FT8, and FT4 as MFSK with submode FT4. An import takes the names
that other programs write for them too, and keeps every field that the logbook itself has no place for (QSL, LoTW,
POTA, contests...): the export gives those back as they came.

A logbook can also be one of ShackAssistant's on a database server (web/shackassistant.py). Then the QSOs here are a copy
of it: sync() fetches what changed there and does there what was changed here. That waits in the table ``waiting``
until the server has it, so logging works without the server too.
What is logged here goes on to QRZ.com and others when the logbook says so (web/upload.py); that waits in ``upload``.
The methods wait for the SD card: call them through asyncio.to_thread.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import __version__
from ..rig.models import BANDS
from . import services

log = logging.getLogger(__name__)

#: What a QSO has, besides its uid and logbook, with ADIF's name (start and end are two fields each there).
ADIF = {
    "callsign": "CALL", "band": "BAND", "mode": "MODE", "submode": "SUBMODE", "freq": "FREQ",
    "sent": "RST_SENT", "received": "RST_RCVD", "locator": "GRIDSQUARE", "name": "NAME", "qth": "QTH",
    "country": "COUNTRY", "dxcc": "DXCC", "cqz": "CQZ", "ituz": "ITUZ", "state": "STATE", "qsl_via": "QSL_VIA",
    "comment": "COMMENT", "power": "TX_PWR",
    "station": "STATION_CALLSIGN", "my_locator": "MY_GRIDSQUARE", "operator": "OPERATOR",
}  # fmt: skip
FIELDS = ("start", "end", *ADIF)
#: The longest text of a field.
LONGEST = {"comment": 500, "name": 100, "qth": 100, "country": 100, "qsl_via": 100}
CALL = re.compile(r"[A-Z0-9]{1,8}(/[A-Z0-9]{1,8}){0,2}")
LOCATOR = re.compile(r"[A-R]{2}[0-9]{2}([A-X]{2}([0-9]{2})?)?")
TIME = "%Y-%m-%d %H:%M:%S"
#: What a program may write in MODE for a submode, by the mode ADIF has it under.
SUBMODES = {
    "SSB": "USB|LSB",
    "MFSK": "FT4|JS8|FST4|FST4W|Q65|JTTY|JTMS|FSQCALL|MFSK[0-9]+L?",
    "PSK": "Q?PSK[0-9]+(R|F|R?C[0-9]+)?|8PSK[0-9]+(FL?)?|PSKAM[0-9]+",
    "HELL": "FMHELL|FSKHELL|HELL80|HELLX[59]|HFSK|PSKHELL|SLOWHELL|FSKH(105|245)",
    "OLIVIA": "OLIVIA [0-9]+/[0-9]+",
    "DOMINO": "DOMINO(EX|F)|DOM-M|DOM[0-9]+",
    "THOR": "THOR-M|THOR[0-9]+(X[0-9])?",
    "THRB": "THROB[124]|THRBX[124]?",
    "JT65": "JT65[ABC]2?",
    "JT9": "JT9-.+|JT9[A-H]( FAST)?",
    "RTTY": "ASCI",
    "DIGITALVOICE": "C4FM|DMR|DSTAR|M17|FREEDV",
    "DYNAMIC": "VARA .+|FREEDATA",
}
#: Names that are not ADIF's at all.
ALIASES = {"CWR": "CW", "CW-R": "CW", "CW-U": "CW", "CW-L": "CW", "CWU": "CW", "CWL": "CW", "RTTYR": "RTTY", "RTTY-R": "RTTY", "RTTY-U": "RTTY",
           "RTTY-L": "RTTY", "D-STAR": "DSTAR", "FUSION": "C4FM", "YSF": "C4FM", "THROB": "THRB", "PHONE": "SSB", "FMN": "FM", "FM-N": "FM", "AM-N": "AM"}  # fmt: skip
#: Fields that say the same as ours, or that belong to one program's own file.
NOT_KEPT = {"QSO_DATE", "TIME_ON", "QSO_DATE_OFF", "TIME_OFF", "NAME_INTL", "QTH_INTL", "COMMENT_INTL", "COUNTRY_INTL"}
#: The fields in ``extra`` that can be edited, by ADIF's name, and what they are. Those in small letters are ShackAssistant's
#: alone: they have no name in ADIF, so they are never exported. STX and SRX stand for STX_STRING and SRX_STRING too.
MORE = {
    "PROP_MODE": "upper", "SAT_NAME": "text", "FREQ_RX": "mhz", "BAND_RX": "band", "CONTEST_ID": "text", "STX": "exchange", "SRX": "exchange",
    "ARRL_SECT": "upper", "MY_ARRL_SECT": "upper", "my_location": "text",
    "POTA_REF": "refs", "WWFF_REF": "refs", "SOTA_REF": "refs", "IOTA": "refs",
    "MY_POTA_REF": "refs", "MY_WWFF_REF": "refs", "MY_SOTA_REF": "refs", "MY_IOTA": "refs",
    "QSL_SENT": "flag", "QSLSDATE": "date", "QSL_SENT_VIA": "via", "QSL_RCVD": "flag", "QSLRDATE": "date", "QSL_RCVD_VIA": "via",
    "LOTW_QSL_SENT": "flag", "LOTW_QSLSDATE": "date", "LOTW_QSL_RCVD": "flag", "LOTW_QSLRDATE": "date",
    "EQSL_QSL_SENT": "flag", "EQSL_QSLSDATE": "date", "EQSL_QSL_RCVD": "flag", "EQSL_QSLRDATE": "date", "EQSL_AG": "ag",
    "swl_received": "flag", "swl_received_date": "date", "swl_callsign": "upper", "transmitter": "text", "station_name": "text", "radio_nr": "text",
}  # fmt: skip
#: What the fields that are a letter can be.
LETTERS = {"flag": "YNRQIV", "via": "BDEM", "ag": "YNU"}
#: The most that is kept of them for one QSO (characters).
EXTRA = 6000
#: Rows per page of the list at most.
PAGE = 200
#: What ShackAssistant's logbooks have no column for.
LACKS = ("end", "qth", "power")
#: Seconds until the server is asked again: all is well, it does not answer, it refused something.
AGAIN = {"ok": 5, "away": 30, "refused": 60}
#: Changes that go to the server in one go.
TOGETHER = 100

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS logbook (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    station TEXT NOT NULL, locator TEXT NOT NULL DEFAULT '', operator TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS qso (
    uid TEXT PRIMARY KEY, logbook INTEGER NOT NULL REFERENCES logbook(id) ON DELETE CASCADE,
    changed TEXT NOT NULL, extra TEXT NOT NULL DEFAULT '', {", ".join(f'"{f}" TEXT NOT NULL DEFAULT ""'.replace('DEFAULT ""', "DEFAULT ''") for f in FIELDS)});
CREATE TABLE IF NOT EXISTS waiting (
    n INTEGER PRIMARY KEY AUTOINCREMENT, logbook INTEGER NOT NULL REFERENCES logbook(id) ON DELETE CASCADE,
    uid TEXT NOT NULL, what TEXT NOT NULL, fields TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS upload (
    uid TEXT NOT NULL, service TEXT NOT NULL, logbook INTEGER NOT NULL REFERENCES logbook(id) ON DELETE CASCADE,
    state TEXT NOT NULL DEFAULT 'waiting', tries INTEGER NOT NULL DEFAULT 0, made INTEGER NOT NULL, next_try INTEGER NOT NULL,
    message TEXT NOT NULL DEFAULT '', PRIMARY KEY (uid, service));
CREATE INDEX IF NOT EXISTS qso_start ON qso (logbook, start);
CREATE INDEX IF NOT EXISTS qso_call ON qso (logbook, callsign);
"""


class LogError(ValueError):
    """A request that cannot be done; the text says why."""


class Away(LogError):
    """The server does not answer; later it may."""


def now() -> str:
    return datetime.now(timezone.utc).strftime(TIME)


def band_of(hz: int) -> str:
    return next((name for name, _, low, high in BANDS if low <= hz <= high), "")


def _text(value: object, field: str) -> str:
    text = " ".join(str(value if value is not None else "").split())
    if len(text) > LONGEST.get(field, 40):
        raise LogError(f"{field} is too long")
    return text


def call_of(value: object) -> str:
    call = _text(value, "callsign").upper()
    if not CALL.fullmatch(call) or not re.search(r"[0-9]", call) or not re.search(r"[A-Z]", call):
        raise LogError(f"{call or 'nothing'} is not a callsign")
    return call


def _shared_station(fields: dict) -> dict[str, str]:
    """The station of a logbook on a server, checked."""
    wanted = {"station": call_of(fields.get("station")), "locator": _locator(fields.get("locator")),
              "operator": call_of(fields.get("operator") or fields.get("station")), "location": " ".join(str(fields.get("location") or "").split())}  # fmt: skip
    if not wanted["locator"] or not wanted["location"]:
        raise LogError("ShackAssistant needs a locator and a location too")
    if len(wanted["location"]) > 80:
        raise LogError("location is too long")
    return wanted


def _said(qso: dict | sqlite3.Row) -> str:
    """A QSO in a line of the log."""
    qso = {"band": "", "mode": "", "submode": ""} | dict(qso)
    return f"{qso['callsign']} {qso['band']} {qso['submode'] or qso['mode']} {qso['start'][:16]} UTC"


def _base(call: str) -> str:
    """The callsign without what stands before or behind it: PA5DJ of F/PA5DJ/P."""
    return max(call.split("/"), key=len)


def _locator(value: object) -> str:
    text = _text(value, "locator").upper()
    if text and not LOCATOR.fullmatch(text):
        raise LogError(f"{text} is not a locator")
    return text


def check(fields: dict) -> dict[str, str]:
    """The fields of a QSO, checked and in one form; raises LogError. Unknown fields are left out."""
    qso = {f: _text(fields[f], f) for f in FIELDS if f in fields}
    qso["callsign"] = call_of(fields.get("callsign"))
    for f in ("locator", "my_locator"):
        if f in qso:
            qso[f] = _locator(qso[f])
    for f in ("mode", "submode", "station", "operator", "sent", "received"):
        if f in qso:
            qso[f] = qso[f].upper()
    if not qso.get("mode"):
        raise LogError("a mode is needed")
    for f in ("start", "end"):
        text = qso.get(f) or (qso.get("start") if f == "end" else "") or now()
        try:
            qso[f] = datetime.strptime(text.replace("T", " ").removesuffix("Z"), TIME).strftime(TIME)
        except ValueError:
            raise LogError(f"{text} is not a date and time") from None
    if qso.get("freq"):
        if not qso["freq"].isdigit() or not 100_000 <= int(qso["freq"]) <= 300_000_000_000:
            raise LogError("the frequency is not right")
        qso["band"] = band_of(int(qso["freq"])) or qso.get("band", "")
    qso["band"] = qso.get("band", "").lower()
    if not qso["band"]:
        raise LogError("a band or a frequency is needed")
    return qso


def more_of(extra: str) -> dict[str, str]:
    """What there is of MORE in the ``extra`` of a QSO, dates with dashes."""
    kept, found = json.loads(extra or "{}"), {}
    for tag, kind in MORE.items():
        text = kept.get(f"{tag}_STRING") or kept.get(tag) if kind == "exchange" else kept.get(tag)
        if kind == "date" and text and re.fullmatch(r"\d{8}", text):
            text = f"{text[:4]}-{text[4:6]}-{text[6:]}"
        if text:
            found[tag] = text
    return found


def _checked_more(fields: dict) -> dict[str, str]:
    """Fields of MORE as they were typed, as they go in ``extra``; "" takes one away."""
    out = {}
    for tag, value in fields.items():
        kind = MORE.get(tag)
        if kind is None:
            raise LogError(f"unknown field {str(tag)[:40]}")
        text = " ".join(str(value if value is not None else "").split())
        if len(text) > 200:
            raise LogError(f"{tag} is too long")
        wrong = LogError(f"{tag}: {text[:60]} is not right")
        if kind != "text":
            text = text.upper()
        if kind in LETTERS and text and (len(text) != 1 or text not in LETTERS[kind]):
            raise wrong
        if kind == "date" and text:
            try:
                text = datetime.strptime(text, "%Y-%m-%d").strftime("%Y%m%d")
            except ValueError:
                raise wrong from None
        elif kind == "mhz" and text:
            text = text.replace(",", ".")
            if not re.fullmatch(r"\d{1,6}(\.\d{1,6})?", text) or not float(text):
                raise wrong
        elif kind == "band":
            text = text.lower()
            if text and not re.fullmatch(r"[0-9.]{1,5}(m|cm|mm)|submm", text):
                raise wrong
        elif kind == "refs":
            text = ",".join(dict.fromkeys(re.split(r"[,; ]+", text.strip(",; "))))
        if kind == "exchange":
            out[tag], out[f"{tag}_STRING"] = (text, "") if text.isdigit() else ("", text)
        else:
            out[tag] = text
    return out


def _with(extra: str, tags: dict[str, str]) -> str:
    """``extra`` with these fields changed; an empty one goes."""
    kept = {tag: text for tag, text in (json.loads(extra or "{}") | tags).items() if text}
    return json.dumps(kept, ensure_ascii=False) if kept else ""


# ------------------------------------------------------------------- ADIF


def _ascii(text: str) -> str:
    """ADIF files are ASCII: é becomes e."""
    text = text.replace("ß", "ss").replace("ø", "o").replace("Ø", "O").replace("æ", "ae").replace("Æ", "AE")
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def mode_of(mode: str, submode: str) -> tuple[str, str]:
    """A mode as any program writes it, as ADIF's mode and submode."""
    mode, submode = (ALIASES.get(m, m) for m in (mode.strip().upper(), submode.strip().upper()))
    for main, names in SUBMODES.items():
        if re.fullmatch(names, mode):
            return main, submode or mode
    return mode, submode if submode != mode else ""


def to_adif(qso: dict, end: bool = True) -> str:
    """One record. Without ``end`` for ShackAssistant, which takes TIME_OFF for the time of the QSO."""
    on, off = (qso[f].replace("-", "").replace(":", "").split(" ") for f in ("start", "end"))
    out = {"QSO_DATE": on[0], "TIME_ON": on[1], "QSO_DATE_OFF": off[0], "TIME_OFF": off[1]}
    if not end or on == off:
        del out["QSO_DATE_OFF"], out["TIME_OFF"]
    for field, tag in ADIF.items():
        value = _ascii(qso.get(field, ""))
        if field == "freq" and value:
            value = f"{int(value) / 1e6:.6f}"
        out[tag] = value
    for tag, value in json.loads(qso.get("extra") or "{}").items():
        if tag.isupper():
            out.setdefault(tag, _ascii(value))
    return " ".join(f"<{tag}:{len(value)}>{value}" for tag, value in out.items() if value) + " <EOR>\n"


@dataclass(frozen=True)
class Format:
    """What an export can be made for. Another program that wants its ADIF different gets an entry in FORMATS."""

    title: str
    about: str
    file: str
    #: A QSO as one record.
    record: Callable[[dict], str]


FORMATS = {
    "adif": Format("Standard ADIF", "For most logbook programs and websites.", "piscu-lan.adi", to_adif),
    "shackassistant": Format("ShackAssistant", "Without the end times, because ShackAssistant takes the end for the time of the QSO.",
                             "piscu-lan-shackassistant.adi", lambda qso: to_adif(qso, end=False)),
}  # fmt: skip


def from_adif(text: str) -> list[dict[str, str]]:
    """The records of an ADIF text as {TAG: value}; the header is skipped."""
    records: list[dict[str, str]] = []
    record: dict[str, str] = {}
    at = 0
    while match := re.compile(r"<([A-Za-z0-9_]+)(?::(\d+)(?::[^>]*)?)?>").search(text, at):
        tag, at = match[1].upper(), match.end()
        if tag == "EOH":
            record = {}
        elif tag == "EOR":
            if record:
                records.append(record)
            record = {}
        elif match[2]:
            value = text[at : at + int(match[2])]
            # Some programs count bytes, so with an é the length runs into the next field.
            counted = value.encode()[: int(match[2])].decode(errors="ignore")
            if counted != value and not re.match(r"\s*(<|$)", text[at + len(value) :]):
                value = counted
            record[tag] = value.strip()
            at += len(value)
    return records


def _from_record(record: dict[str, str]) -> dict[str, str]:
    def moment(date: str, clock: str) -> str:
        clock = (clock + "0000")[:6] if len(clock) >= 4 else "000000"
        return f"{date[:4]}-{date[4:6]}-{date[6:8]} {clock[:2]}:{clock[2:4]}:{clock[4:6]}"

    # What another alphabet needs is in the _INTL field; the plain one is then a transcription.
    qso = {field: record.get(tag + "_INTL") or record[tag] for field, tag in ADIF.items() if tag in record or tag + "_INTL" in record}
    if not qso.get("comment") and record.get("NOTES"):
        qso["comment"] = record["NOTES"]
    qso["mode"], qso["submode"] = mode_of(qso.get("mode", ""), qso.get("submode", ""))
    if qso.get("freq"):
        try:
            qso["freq"] = str(round(float(qso["freq"].replace(",", ".")) * 1e6))
        except ValueError:
            del qso["freq"]
    date = record.get("QSO_DATE", "")
    if not re.fullmatch(r"\d{8}", date):
        raise LogError("a QSO without a date")
    qso["start"] = moment(date, record.get("TIME_ON", ""))
    off = record.get("QSO_DATE_OFF") or date
    qso["end"] = moment(off, record["TIME_OFF"]) if record.get("TIME_OFF") and off.isdigit() else qso["start"]
    for field in ("locator", "my_locator"):
        if not LOCATOR.fullmatch(qso.get(field, "").upper()[:8]):
            qso.pop(field, None)  # other programs write anything here
    for field in qso:
        qso[field] = qso[field][: LONGEST.get(field, 40)]
    return qso


def _extra(record: dict[str, str]) -> str:
    """The fields the logbook has no place for, as JSON."""
    known, kept, size = NOT_KEPT | set(ADIF.values()), {}, 0
    for tag, value in record.items():
        size += len(tag) + len(value)
        if tag not in known and value and size <= EXTRA:
            kept[tag] = value
    return json.dumps(kept, ensure_ascii=False) if kept else ""


# --------------------------------------------------------------- the logbooks


class Logbook:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._db: sqlite3.Connection | None = None
        #: The logbook in use: {"id", "name", "station", "locator", "operator"}, None before the first.
        self.current: dict | None = None
        #: (callsign, band) of the QSOs in the logbook in use.
        self.worked: set[tuple[str, str]] = set()
        #: Goes up with every change of what was worked.
        self.version = 0
        #: Called with what happened ("add", "import", "change" or "remove") and the QSO's uid, once it is in the
        #: file; from the thread that did it. For sending QSOs on to other logbooks (docs/PLAN-LOG-UPLOAD.md).
        self.changed: Callable[[str, str], None] = lambda what, uid: None
        #: Opens a logbook on a server: "host:port" and the database (servers.Servers.open).
        self.remote: Callable[[str, str], object] | None = None
        #: Makes a logbook on a server and gives its database (servers.Servers.make).
        self.make: Callable[[str, str, dict[str, str]], str] | None = None
        #: Country, DXCC number and zones of a callsign (dxcc.Countries.about).
        self.about: Callable[[str], dict[str, str]] = lambda call: {}
        #: How it goes with the server of the logbook in use: "" (none), "reading", "ok", "away" or "refused", and why.
        self.link = {"state": "", "text": ""}
        #: Goes up when something came from the server, so a page knows that it has to look again.
        self.news = 0
        #: Goes up when the station setup of a logbook may be another one.
        self.setups = 0
        self._net = threading.Lock()  # one conversation with the server at a time; never taken inside _lock
        self._open: tuple[str, object] | None = None  # the logbook on a server that is open now
        self._head = ""

    def open(self) -> None:
        with self._lock:
            db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.executescript(SCHEMA)
            there = {row[1] for row in db.execute("PRAGMA table_info(qso)")}
            for field in (*FIELDS, "extra"):  # one that a newer version brought
                if field not in there:
                    db.execute(f"ALTER TABLE qso ADD COLUMN \"{field}\" TEXT NOT NULL DEFAULT ''")
            there = {row[1] for row in db.execute("PRAGMA table_info(logbook)")}
            # "uploads": the services that its QSOs go to, by name with a space between. On a server: "host:port/database", the number of the last change that is here, and which logbook it was.
            for field, kind in (("server", "TEXT NOT NULL DEFAULT ''"), ("seq", "INTEGER NOT NULL DEFAULT 0"), ("mark", "TEXT NOT NULL DEFAULT ''"),
                                ("location", "TEXT NOT NULL DEFAULT ''"), ("uploads", "TEXT NOT NULL DEFAULT ''")):  # fmt: skip
                if field not in there:
                    db.execute(f"ALTER TABLE logbook ADD COLUMN {field} {kind}")
            self._db = db
            if not self._meta("eqsl_flagged"):  # uploaded by a version that did not tell the server
                for row in db.execute("SELECT * FROM upload WHERE service = 'eqsl' AND state IN ('done', 'duplicate')").fetchall():
                    self._flag(row["uid"], row["service"], row["next_try"])
                self._run("INSERT INTO meta VALUES ('eqsl_flagged', '1')")
            if not self._meta("copied_swl"):  # the copies were made without MORE, or without what is an SWL report: read them again
                self._run("UPDATE logbook SET seq = 0 WHERE server <> ''")
                self._run("INSERT INTO meta VALUES ('copied_swl', '1')")
            self._only_waiting()
            self._use(self._meta("current"))

    def _only_waiting(self) -> None:
        """An older version also kept what was uploaded already: that goes to the log of the uploads, once."""
        rows = self._run("SELECT q.*, u.service AS went_to, u.state AS went, u.next_try FROM upload u JOIN qso q ON q.uid = u.uid "
                         "WHERE u.state IN ('done', 'duplicate') ORDER BY u.next_try").fetchall()  # fmt: skip
        for row in rows:
            at, kind = time.strftime("%Y-%m-%d %H:%M", time.gmtime(row["next_try"])), "added" if row["went"] == "done" else "duplicate"
            logging.getLogger("piscu_lan.web.upload").info("%s: %s: %s on %s UTC", services.NAMES[row["went_to"]], _said(row), kind, at)
        self._run("DELETE FROM upload WHERE state IN ('done', 'duplicate')")
        there = {row[1] for row in self._run("PRAGMA table_info(upload)")}
        for field in ("remote_id", "sent"):
            if field in there:
                self._run(f"ALTER TABLE upload DROP COLUMN {field}")

    def close(self) -> None:
        with self._net:
            self._hang_up()
            self.current = None
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    def _run(self, sql: str, values: tuple | list = ()) -> sqlite3.Cursor:
        if self._db is None:
            raise LogError("the logbook cannot be opened")
        try:
            return self._db.execute(sql, values)
        except sqlite3.IntegrityError:
            raise LogError("there is a logbook with that name already") from None
        except sqlite3.Error as exc:
            raise LogError(f"the logbook cannot be used: {exc}") from None

    def _meta(self, key: str) -> str:
        row = self._run("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else ""

    def _use(self, book: object) -> None:
        row = self._run("SELECT * FROM logbook WHERE id = ?", (book,)).fetchone()
        if row is None:
            row = self._run("SELECT * FROM logbook ORDER BY id LIMIT 1").fetchone()
        if (row["id"] if row else None) != (self.current or {}).get("id"):
            self.link = {"state": "reading" if row and row["server"] else "", "text": ""}
        self.current = dict(row) if row else None
        if self.current:
            self._run("INSERT OR REPLACE INTO meta VALUES ('current', ?)", (str(self.current["id"]),))
        self._read_worked()

    def _read_worked(self) -> None:
        book = self.current["id"] if self.current else None
        self.version += 1
        self.worked = {(r[0], r[1]) for r in self._run("SELECT callsign, band FROM qso WHERE logbook = ?", (book,))}

    def _need(self) -> dict:
        if self.current is None:
            raise LogError("make a logbook first")
        return self.current

    # books

    def books(self) -> dict:
        with self._lock:
            rows = self._run(
                "SELECT b.*, (SELECT COUNT(*) FROM qso WHERE logbook = b.id) AS qsos, "
                "(SELECT COUNT(*) FROM waiting WHERE logbook = b.id) AS waiting FROM logbook b ORDER BY name COLLATE NOCASE"
            )
            return {"books": [dict(r) for r in rows], "current": self.current["id"] if self.current else None}

    @staticmethod
    def _book(fields: dict) -> tuple[str, str, str, str]:
        name = _text(fields.get("name"), "name")
        if not name:
            raise LogError("give the logbook a name")
        operator = fields.get("operator")
        return name, call_of(fields.get("station")), _locator(fields.get("locator")), call_of(operator) if operator else ""

    def create(self, fields: dict, server: str = "", take: bool = False) -> None:
        """A new logbook, that comes into use: here, or on a server; there with the QSOs of the one in use when ``take``."""
        if server:
            if self.make is None:
                raise LogError("no servers here")
            name = self._book(fields)[0]
            station = _shared_station(fields)
            taken = self.current["id"] if take and self.current and not self.current["server"] else None
            database = self.make(server, name, station)
            log.info("made the logbook %s on %s", name, server)
            self.connect(server, database)
            if taken is not None:
                self._copy(taken, f"{server}/{database}")
            return
        with self._lock:
            made = self._run("INSERT INTO logbook (name, station, locator, operator) VALUES (?, ?, ?, ?)", self._book(fields))
            self._use(made.lastrowid)

    def _copy(self, book: int, server: str) -> None:
        """Puts the QSOs of a logbook here in the one in use too, from where they go to its server. No uploads: they
        were made before."""
        added = []
        with self._lock:
            if self._need()["server"] != server:
                raise LogError("another logbook came into use meanwhile: no QSOs were copied")
            rows = self._run("SELECT * FROM qso WHERE logbook = ? AND start <> '' ORDER BY start, uid", (book,)).fetchall()
            self._run("BEGIN")
            try:
                for row in rows:
                    added.append(self._insert({f: row[f] for f in FIELDS}, row["extra"]))
                self._run("COMMIT")
            except BaseException:
                self._run("ROLLBACK")
                self._read_worked()
                raise
        log.info("copied: %d QSOs", len(added))
        for uid in added:
            self.changed("import", uid)

    def change(self, book: object, fields: dict) -> None:
        with self._lock:
            server = self._on_server(book)
        if server:
            return self._change_station(book, server, fields)
        with self._lock:
            done = self._run("UPDATE logbook SET name = ?, station = ?, locator = ?, operator = ? WHERE id = ?",
                             (*self._book(fields), book))  # fmt: skip
            if not done.rowcount:
                raise LogError("no such logbook")
            self._use(self.current["id"] if self.current else book)

    def choose(self, book: object) -> None:
        with self._lock:
            self._use(book)

    def remove_book(self, book: object, name: object) -> None:
        """Removes a logbook with its QSOs; ``name`` has to be its name, as a safeguard. Of one on a server only
        the copy here goes, and what still waits to go there."""
        with self._lock:
            if not self._run("DELETE FROM logbook WHERE id = ? AND name = ?", (book, name)).rowcount:
                raise LogError("the name is not right: nothing was removed")
            self._use(self.current["id"] if self.current else None)

    # a logbook on a server

    def _on_server(self, book: object) -> str:
        row = self._run("SELECT server FROM logbook WHERE id = ?", (book,)).fetchone()
        return row[0] if row else ""

    # sending QSOs on (web/upload.py)

    def book(self, book: object) -> dict:
        with self._lock:
            row = self._run("SELECT * FROM logbook WHERE id = ?", (book,)).fetchone()
        if row is None:
            raise LogError("no such logbook")
        return dict(row)

    def set_uploads(self, book: int, names: list[str]) -> None:
        with self._lock:
            self._run("UPDATE logbook SET uploads = ? WHERE id = ?", (" ".join(names), book))
            if self.current and self.current["id"] == book:
                self.current = self.current | {"uploads": " ".join(names)}
            self.setups += 1

    def upload_setup(self, server: str) -> dict[str, str]:
        """What the uploads of a logbook on a server log in with, over a connection of its own."""
        if self.remote is None:
            raise LogError("no servers here")
        remote = self.remote(*server.split("/", 1))
        try:
            return remote.upload_setup()
        finally:
            remote.close()

    def uploading(self, service: str, at: float) -> list[dict]:
        """The logbooks that send to a service and have something for it now."""
        with self._lock:
            rows = self._run("SELECT * FROM logbook WHERE id IN (SELECT logbook FROM upload WHERE service = ? AND state = 'waiting' "
                             "AND next_try <= ?)", (service, int(at)))  # fmt: skip
            return [dict(r) for r in rows if service in r["uploads"].split()]

    def next_upload(self, book: int, service: str, at: float) -> dict | None:
        with self._lock:
            row = self._run("SELECT q.*, u.tries, u.made FROM upload u JOIN qso q ON q.uid = u.uid WHERE u.logbook = ? AND u.service = ? "
                            "AND u.state = 'waiting' AND u.next_try <= ? ORDER BY u.next_try, u.made, q.start LIMIT 1", (book, service, int(at))).fetchone()  # fmt: skip
            return dict(row) if row else None

    def uploaded(self, uid: str, service: str, state: str, text: str = "", wait: float = 0) -> None:
        """How it went: "done", "waiting" or "refused". Nothing when it was skipped or removed meanwhile."""
        flagged = False
        with self._lock:
            if state != "done":
                self._run("UPDATE upload SET state = ?, message = ?, tries = tries + 1, next_try = ? WHERE uid = ? AND service = ? "
                          "AND state = 'waiting'", (state, text, int(time.time() + wait), uid, service))  # fmt: skip
            elif self._run("DELETE FROM upload WHERE uid = ? AND service = ? AND state = 'waiting'", (uid, service)).rowcount:
                flagged = self._flag(uid, service, time.time())
        if flagged:
            self.changed("flag", uid)  # to the server at once

    def _flag(self, uid: str, service: str, at: float) -> bool:
        """Marks a QSO in ShackAssistant's logbook as sent, as ShackAssistant does itself: it has that for eQSL only."""
        row = self._run("SELECT logbook FROM qso WHERE uid = ?", (uid,)).fetchone()
        if service == "eqsl" and row and self._on_server(row[0]):
            self._wait(row[0], uid, "change", {"eqsl_sent": "Y", "eqsl_sent_date": time.strftime("%Y-%m-%d", time.gmtime(at))})
            return True
        return False

    def upload_counts(self, book: int) -> dict[tuple[str, str], int]:
        with self._lock:
            return {(r[0], r[1]): r[2] for r in self._run("SELECT service, state, COUNT(*) FROM upload WHERE logbook = ? GROUP BY service, state", (book,))}

    def upload_again(self, book: int, service: str) -> None:
        with self._lock:
            self._run("UPDATE upload SET state = 'waiting', tries = 0, made = ?, next_try = ? WHERE logbook = ? AND service = ?",
                      (int(time.time()), int(time.time()), book, service))  # fmt: skip

    def upload_skip(self, book: int, service: str) -> None:
        with self._lock:
            self._run("DELETE FROM upload WHERE logbook = ? AND service = ?", (book, service))

    # changes for the server

    def _wait(self, book: int, uid: str, what: str, fields: dict[str, str]) -> None:
        self._run("INSERT INTO waiting (logbook, uid, what, fields) VALUES (?, ?, ?, ?)", (book, uid, what, json.dumps(fields, ensure_ascii=False)))

    def _free_name(self, name: str, book: int = 0) -> str:
        """The name, with a number when another logbook has it already."""
        taken = {r[0].casefold() for r in self._run("SELECT name FROM logbook WHERE id <> ?", (book,))}
        return next(n for n in (name, *(f"{name} ({i})" for i in range(2, len(taken) + 3))) if n.casefold() not in taken)

    def server_changed(self, server: str, name: str) -> None:
        """The login of a server is another one; ``name`` is what the operator calls it."""
        with self._net:
            self._hang_up()
            with self._lock:
                for book, where in self._run("SELECT id, server FROM logbook WHERE server <> ''").fetchall():
                    if where.partition("/")[0] == server:
                        there = re.sub("^sa_", "", where.partition("/")[2], flags=re.I)
                        self._run("UPDATE logbook SET name = ? WHERE id = ?", (self._free_name(f"{there} on {name}", book), book))
                self._use(self.current["id"] if self.current else None)

    def server_gone(self, server: str) -> None:
        """Takes the logbooks of a server off the Pi. On the server nothing changes."""
        with self._net:
            self._hang_up()
            with self._lock:
                for book, where in self._run("SELECT id, server FROM logbook WHERE server <> ''").fetchall():
                    if where.partition("/")[0] == server:
                        self._run("DELETE FROM logbook WHERE id = ?", (book,))
                self._use(self.current["id"] if self.current else None)

    def connect(self, server: str, database: str) -> None:
        """Takes a logbook on a server into use, and fetches its QSOs."""
        with self._net:
            self._hang_up()
            remote = self._dial(f"{server}/{database}")
            head = remote.head()
            with self._lock:
                row = self._run("SELECT id FROM logbook WHERE server = ?", (f"{server}/{database}",)).fetchone()
                if row is None:
                    row = (self._run("INSERT INTO logbook (name, station, locator, operator, server) VALUES (?, ?, ?, ?, ?)", (
                        self._free_name(remote.title), head["station"], head["locator"], head["operator"], f"{server}/{database}")).lastrowid,)  # fmt: skip
                self._use(row[0])
            self._take_head(row[0], head)
            self.set_uploads(row[0], remote.uploads())
        self.sync()

    def station_setup(self, book: object) -> dict:
        """The station of a logbook on a server with all that ShackAssistant keeps of it; of passwords only whether
        they are there."""
        with self._lock:
            server = self._on_server(book)
        if not server:
            raise LogError("this logbook is not on a server")
        with self._net:
            remote = self._dial(server)
            try:
                return remote.head() | {"more": remote.setup()}
            except LogError:
                self._hang_up()
                raise

    def _change_station(self, book: int, server: str, fields: dict) -> None:
        """Changes the station in a logbook on a server, so for the other computers as well. Not for later: it needs
        the server now. What is not in ``fields`` stays; "more" has the rest of the setup."""
        with self._net:
            remote = self._dial(server)
            try:
                before = remote.head()
                all_ = before | {k: fields[k] for k in before if k in fields}
                wanted = _shared_station(all_)
                other = {k: v for k, v in wanted.items() if v != before[k]}
                more = remote.checked(fields["more"]) if isinstance(fields.get("more"), dict) else {}
                if other or more:
                    remote.set_station(other, more)
                self._take_head(book, wanted)
                self.set_uploads(book, remote.uploads())
            except LogError:
                self._hang_up()
                raise

    def _take_head(self, book: int, head: dict[str, str]) -> None:
        with self._lock:
            self._run("UPDATE logbook SET station = ?, locator = ?, operator = ?, location = ? WHERE id = ?",
                      (head["station"], head["locator"], head["operator"], head["location"], book))  # fmt: skip
            if self.current and self.current["id"] == book:
                self.current = self.current | head

    def _dial(self, server: str):
        """The open connection with a logbook; ``_net`` is taken."""
        if self._open is not None and self._open[0] != server:
            self._hang_up()
        if self._open is None:
            if self.remote is None:
                raise LogError("no servers here")
            self._open, self._head = (server, self.remote(*server.split("/", 1))), ""
        return self._open[1]

    def _hang_up(self) -> None:
        if self._open is not None:
            self._open[1].close()
            self._open = None

    def sync(self) -> float:
        """Brings the logbook in use and the one on its server up to date with each other. Gives the seconds after
        which to do it again. Raises nothing: ``link`` tells how it went."""
        with self._net:
            book = self.current
            if not book or not book["server"]:
                self._hang_up()
                return 3600
            state, text, had = "ok", "", self._open is not None
            try:
                try:
                    self._sync(book)
                except Away:
                    if not had:
                        raise
                    self._hang_up()  # a connection that broke meanwhile: once more, on a new one
                    self._sync(book)
            except LogError as exc:
                self._hang_up()
                state, text = "away" if isinstance(exc, Away) else "refused", str(exc)
            except Exception as exc:  # an answer that nobody expected must not stop it for good
                self._hang_up()
                log.exception("the logbook on the server")
                state, text = "refused", f"something went wrong ({type(exc).__name__}): see the log"
            if self.current and self.current["id"] == book["id"]:
                if state != self.link["state"]:
                    log.info("logbook %s: %s", book["name"], text or "up to date")
                self.link = {"state": state, "text": text}
            return AGAIN[state]

    def _sync(self, book: dict) -> None:
        remote, key = self._dial(book["server"]), book["id"]
        meta = remote.meta()
        if meta.get("head_rev", "") != self._head or not self._head:
            head = remote.head()  # also whether it is still one to work in
            self._take_head(key, head)
            self.set_uploads(key, remote.uploads())
            self._head = meta.get("head_rev", "") or "-"
        with self._lock:
            seq, mark = self._run("SELECT seq, mark FROM logbook WHERE id = ?", (key,)).fetchone() or (0, "")
        # Another logbook under the same name, or an older one that was put back: all over again.
        if int(meta["n"]) < seq or (mark and meta.get("logbook_id") and mark != meta["logbook_id"]):
            log.warning("%s was replaced on the server: reading it again", book["name"])
            with self._lock:
                self._run("DELETE FROM qso WHERE logbook = ? AND uid NOT IN (SELECT uid FROM waiting WHERE what = 'add')", (key,))
                self._run("UPDATE logbook SET seq = 0, mark = '' WHERE id = ?", (key,))
            seq = 0
        while True:
            with self._lock:
                jobs = self._run("SELECT n, what, uid, fields FROM waiting WHERE logbook = ? ORDER BY n LIMIT ?", (key, TOGETHER)).fetchall()
            if not jobs:
                break
            remote.write([(j["what"], j["uid"].partition(":")[2], json.loads(j["fields"])) for j in jobs])
            with self._lock:
                self._run("DELETE FROM waiting WHERE logbook = ? AND n <= ?", (key, jobs[-1]["n"]))
        fetched = False
        while changes := remote.changes(seq):
            seq = changes[-1][0]
            self._take(key, changes, seq)
            fetched = True
        with self._lock:
            if meta.get("logbook_id"):
                self._run("UPDATE logbook SET mark = ? WHERE id = ?", (meta["logbook_id"], key))
            if fetched and self.current and self.current["id"] == key:
                self._read_worked()
        if fetched:
            self.news += 1

    def _take(self, book: int, changes: list, seq: int) -> None:
        """Puts what changed on the server in the copy; what was changed here since then stays on top of it."""
        with self._lock:
            if not self._on_server(book):
                raise LogError("the logbook was removed")
            self._run("BEGIN")
            try:
                later: dict[str, list] = {}
                for uid, what, fields in self._run("SELECT uid, what, fields FROM waiting WHERE logbook = ? ORDER BY n", (book,)):
                    later.setdefault(uid, []).append((what, json.loads(fields)))
                for _, uid, qso in changes:
                    uid = f"{book}:{uid}"
                    mine = later.get(uid, [])
                    if qso is None or any(what == "remove" for what, _ in mine):
                        self._run("DELETE FROM qso WHERE uid = ?", (uid,))
                        self._run("DELETE FROM upload WHERE uid = ?", (uid,))
                        continue
                    for _, fields in mine:
                        qso |= {k: v if k != "extra" else _with(qso["extra"], json.loads(v or "{}")) for k, v in fields.items() if k in qso}
                    names = ", ".join(f'"{f}"' for f in qso)
                    self._run(f"INSERT OR REPLACE INTO qso (uid, logbook, changed, {names}) VALUES (?, ?, ?{', ?' * len(qso)})",
                              (uid, book, now(), *qso.values()))  # fmt: skip
                self._run("UPDATE logbook SET seq = ? WHERE id = ?", (seq, book))
                self._run("COMMIT")
            except BaseException:
                self._run("ROLLBACK")
                raise

    # QSOs

    def _insert(self, qso: dict[str, str], extra: str = "", upload: bool = False) -> str:
        book = self._need()
        qso = {"station": book["station"], "my_locator": book["locator"], "operator": book["operator"]} | {
            k: v for k, v in qso.items() if v} | {"extra": extra}  # fmt: skip
        uid = uuid.uuid4().hex
        if book["server"]:
            uid = f"{book['id']}:{uid}"  # the same QSO may be in two logbooks there
            qso = self.about(qso["callsign"]) | {k: v for k, v in qso.items() if v and k not in LACKS} | {"end": qso["start"]}
            self._wait(book["id"], uid, "add", qso | {"my_location": book["location"]})
        names = ", ".join(f'"{f}"' for f in qso)
        self._run(f"INSERT INTO qso (uid, logbook, changed, {names}) VALUES (?, ?, ?{', ?' * len(qso)})",
                  (uid, book["id"], now(), *qso.values()))  # fmt: skip
        for service in book["uploads"].split() if upload else ():
            at = int(time.time())
            self._run("INSERT INTO upload (uid, service, logbook, made, next_try) VALUES (?, ?, ?, ?, ?)", (uid, service, book["id"], at, at))
        self.worked.add((qso["callsign"], qso["band"]))
        self.version += 1
        return uid

    def add(self, fields: dict) -> str:
        qso = check(fields)
        with self._lock:
            self._run("BEGIN")  # the QSO and what has to be done with it, or nothing
            try:
                uid = self._insert(qso, upload=True)
                self._run("COMMIT")
            except BaseException:
                self._run("ROLLBACK")
                raise
        log.info("logged: %s", _said(qso))
        self.changed("add", uid)
        return uid

    def _change(self, row: sqlite3.Row, fields: dict, more: dict[str, str]) -> dict[str, str]:
        """Changes one QSO, here and if need be on its server; ``more`` from _checked_more."""
        wanted = {f: v for f, v in fields.items() if f in FIELDS}
        if "band" in wanted and "freq" not in wanted and row["freq"] and band_of(int(row["freq"])) != str(wanted["band"]).lower():
            wanted["freq"] = ""  # the frequency is not in that band
        qso = check({f: row[f] for f in FIELDS} | wanted)
        for f in ("station", "operator"):
            if qso[f] != row[f] and (qso[f] or f == "station"):
                call_of(qso[f])
        for f, top in (("cqz", 40), ("ituz", 90), ("dxcc", 999)):
            if qso[f] and qso[f] != row[f] and not (qso[f].isdigit() and int(qso[f]) <= top):
                raise LogError(f"{f} is a number up to {top}")
        server = self._on_server(row["logbook"])
        kept = json.loads(row["extra"] or "{}")
        tags = {tag: text for tag, text in more.items() if text != kept.get(tag, "") and (server or tag.isupper())}
        if server:
            qso = {f: v for f, v in qso.items() if f not in LACKS} | {"end": qso["start"]}
            other = {f: v for f, v in qso.items() if v != row[f]} | ({"extra": json.dumps(tags, ensure_ascii=False)} if tags else {})
            if other:
                self._wait(row["logbook"], row["uid"], "change", other)
        new = qso | {"extra": _with(row["extra"], tags)}
        names = ", ".join(f'"{f}" = ?' for f in new)
        self._run(f"UPDATE qso SET changed = ?, {names} WHERE uid = ?", (now(), *new.values(), row["uid"]))
        self._run("UPDATE upload SET state = 'waiting', tries = 0, made = ?, next_try = ? WHERE uid = ? AND state = 'refused'",
                  (int(time.time()), int(time.time()), row["uid"]))  # fmt: skip
        return qso

    def _take_out(self, row: sqlite3.Row) -> None:
        if self._on_server(row["logbook"]):
            self._wait(row["logbook"], row["uid"], "remove", {})
        self._run("DELETE FROM qso WHERE uid = ?", (row["uid"],))
        self._run("DELETE FROM upload WHERE uid = ?", (row["uid"],))

    def _each(self, uids: object, do: Callable[[sqlite3.Row], object]) -> list[sqlite3.Row]:
        """Does something with these QSOs of the logbook in use, with all of them or with none."""
        if not isinstance(uids, list) or not uids:
            raise LogError("choose the QSOs first")
        with self._lock:
            book = self._need()["id"]
            self._run("BEGIN")
            try:
                found = []
                for uid in dict.fromkeys(str(u) for u in uids):
                    row = self._run("SELECT * FROM qso WHERE uid = ? AND logbook = ?", (uid, book)).fetchone()
                    if row is None:
                        raise LogError("one of the QSOs is not in the logbook any more: choose them again")
                    try:
                        do(row)
                    except LogError as exc:
                        raise LogError(f"{_said(row)}: {exc}" if len(uids) > 1 else str(exc)) from None
                    found.append(row)
                self._run("COMMIT")
            except BaseException:
                self._run("ROLLBACK")
                raise
            self._read_worked()
        return found

    def edit(self, uids: object, fields: dict) -> None:
        """Changes one QSO or several; ``fields`` has only what has to change, "more" in it the fields of MORE."""
        more = _checked_more(fields["more"] if isinstance(fields.get("more"), dict) else {})
        if several := isinstance(uids, list) and len(uids) > 1:
            fields = {f: v for f, v in fields.items() if f not in ("callsign", "start", "end")}
        for row in (rows := self._each(uids if isinstance(uids, list) else [uids], lambda row: self._change(row, fields, more))):
            self.changed("change", row["uid"])
        what = f"{len(rows)} QSOs, {', '.join([f for f in fields if f != 'more'] + [*more])}" if several else _said(rows[0])
        log.info("changed: %s", what)

    def remove(self, uids: object) -> None:
        for row in self._each(uids if isinstance(uids, list) else [uids], self._take_out):
            log.info("removed: %s", _said(row))
            self.changed("remove", row["uid"])

    def fill(self, uids: object, find: Callable[[str], dict[str, str]]) -> int:
        """Writes what ``find`` tells about the callsign over what these QSOs have; of how many it told something."""
        filled = []

        def one(row: sqlite3.Row) -> None:
            if found := {f: v for f, v in find(row["callsign"]).items() if v and f in FIELDS}:
                with contextlib.suppress(LogError):  # another program's QSO that is not right, or an answer that is not
                    self._change(row, found, {})
                    filled.append(row["uid"])

        self._each(uids, one)
        for uid in filled:
            self.changed("change", uid)
        log.info("filled in: %d QSOs", len(filled))
        return len(filled)

    def calls(self, uids: object) -> list[str]:
        """The callsigns of these QSOs, each once."""
        return list(dict.fromkeys(row["callsign"] for row in self._each(uids, lambda row: None)))

    def upload(self, uids: object, service: str) -> None:
        """Puts QSOs in the queue of a service, also when they went there before. Reports of listeners are not QSOs."""
        at = int(time.time())

        def one(row: sqlite3.Row) -> None:
            if service not in self._need()["uploads"].split():
                raise LogError("this logbook does not upload there: switch it on in the Station Setup")
            if "swl" not in json.loads(row["extra"] or "{}"):
                self._run("INSERT OR REPLACE INTO upload (uid, service, logbook, made, next_try) VALUES (?, ?, ?, ?, ?)",
                          (row["uid"], service, row["logbook"], at, at))  # fmt: skip

        self._each(uids, one)

    def _looked(self, text: object) -> tuple[str, list]:
        """What the search leaves of the logbook in use, as an SQL condition."""
        where, values, text = "logbook = ?", [self._need()["id"]], str(text or "").strip()
        if text:
            like = "%" + re.sub(r"([\\%_])", r"\\\1", text) + "%"
            looked = ("callsign", "name", "country", "locator", "comment")
            where += " AND (" + " OR ".join(f"{f} LIKE ? ESCAPE '\\'" for f in looked) + ")"
            values += [like] * len(looked)
        return where, values

    def uids(self, text: object = "") -> list[str]:
        """All QSOs that find would give."""
        with self._lock:
            where, values = self._looked(text)
            return [r[0] for r in self._run(f"SELECT uid FROM qso WHERE {where}", values)]

    def find(self, text: object = "", offset: object = 0, sort: object = "start", down: object = True) -> dict:
        """QSOs of the logbook in use, newest first or by a field; ``text`` is a part of the callsign, name,
        country, locator or comment."""
        by = f'"{sort}"' if sort in FIELDS else "start"
        if sort in MORE:  # these are in extra; an exchange with letters has a name of its own there
            by = "COALESCE(" + ", ".join(f"json_extract(NULLIF(extra, ''), '$.{tag}')" for tag in (f"{sort}_STRING", sort)) + ", '')"
        by = f"CAST({by} AS INTEGER)" if sort in ("freq", "dxcc", "cqz", "ituz") else by
        with self._lock:
            where, values = self._looked(text)
            count = self._run(f"SELECT COUNT(*) FROM qso WHERE {where}", values).fetchone()[0]
            offset = offset if isinstance(offset, int) and offset > 0 else 0
            rows = self._run(f"SELECT * FROM qso WHERE {where} ORDER BY {by} {'DESC' if down else 'ASC'}, start DESC, uid LIMIT ? OFFSET ?",
                             [*values, PAGE, offset])  # fmt: skip
            return {"count": count, "qsos": [{k: r[k] for k in ("uid", *FIELDS)} | {"more": more_of(r["extra"])} for r in rows]}

    def stations(self) -> list[tuple[str, str, str, str]]:
        """(callsign, band, locator, DXCC number) of every QSO in the logbook in use."""
        with self._lock:
            book = self.current["id"] if self.current else None
            return [tuple(r) for r in self._run("SELECT DISTINCT callsign, band, locator, dxcc FROM qso WHERE logbook = ?", (book,))]

    def last(self, since: str) -> str:
        """The callsign of the latest QSO, when it is not from before ``since``."""
        with self._lock:
            if self.current is None:
                return ""
            row = self._run("SELECT callsign FROM qso WHERE logbook = ? AND start >= ? ORDER BY start DESC, rowid DESC LIMIT 1", (self.current["id"], since)).fetchone()
        return row["callsign"] if row else ""

    def before(self, call: object) -> list[dict]:
        """The latest QSOs with the stations whose callsign begins like this, also after a prefix (F/PA5DJ), as in
        ShackAssistant. Those with this very station come first and have "same", also when one of the two is portable."""
        call = str(call or "").strip().upper()
        if len(call) < 2:
            return []
        base = _base(call)
        with self._lock:
            rows = self._run("SELECT callsign, start, band, mode, submode FROM qso WHERE logbook = ? AND "
                             "(substr(callsign, 1, ?) = ? OR callsign = ? OR instr(callsign, '/') > 0) ORDER BY start DESC",
                             (self._need()["id"], len(call), call, base)).fetchall()  # fmt: skip
        found = [dict(r) | {"same": r["callsign"] == call or _base(r["callsign"]) == base} for r in rows
                 if r["callsign"].startswith(call) or _base(r["callsign"]).startswith(call) or _base(r["callsign"]) == base]  # fmt: skip
        return sorted(found, key=lambda q: not q["same"])[:50]

    def export(self, format_: object = "adif", uids: list | None = None) -> tuple[str, str]:
        """The logbook, or these QSOs of it, as a file: its name and its text."""
        if not isinstance(format_, str) or format_ not in FORMATS:
            raise LogError("unknown format")
        some = [] if uids is None else self._each(uids, lambda row: None)
        with self._lock:
            book = self._need()
            if uids is None:
                rows = self._run("SELECT * FROM qso WHERE logbook = ? AND start <> '' ORDER BY start, uid", (book["id"],)).fetchall()
            else:
                rows = sorted((row for row in some if row["start"]), key=lambda row: (row["start"], row["uid"]))
        head = {"ADIF_VER": "3.1.4", "CREATED_TIMESTAMP": datetime.now(timezone.utc).strftime("%Y%m%d %H%M%S"),
                "PROGRAMID": "PiSCU-LAN", "PROGRAMVERSION": __version__}  # fmt: skip
        lines = [f"PiSCU-LAN logbook {_ascii(book['name']).replace('<', '(')}", *(f"<{t}:{len(v)}>{v}" for t, v in head.items()), "<EOH>\n"]
        return FORMATS[format_].file, "\n".join(lines) + "".join(FORMATS[format_].record(dict(row)) for row in rows)

    def load(self, text: str) -> dict:
        """Adds the QSOs of an ADIF text; one with the same station, band and mode in the same minute is there already.
        Its end counts as well: ShackAssistant keeps that as the time."""
        added: list[str] = []
        double = 0
        bad: list[str] = []
        with self._lock:
            book = self._need()["id"]
            self._run("BEGIN")
            try:
                for record in from_adif(text):
                    try:
                        qso = check(_from_record(record))
                    except LogError as exc:
                        bad.append(f"{record.get('CALL', '?')[:20]}: {exc}")
                        continue
                    at = datetime.strptime(qso["start"], TIME)
                    near = [(at + timedelta(seconds=s)).strftime(TIME) for s in (-60, 60)]
                    if self._run("SELECT 1 FROM qso WHERE logbook = ? AND callsign = ? AND band = ? AND mode = ? "
                                 "AND (start BETWEEN ? AND ? OR end BETWEEN ? AND ?)",
                                 (book, qso["callsign"], qso["band"], qso["mode"], *near, *near)).fetchone():  # fmt: skip
                        double += 1
                        continue
                    added.append(self._insert(qso, _extra(record)))
                self._run("COMMIT")
            except BaseException:
                self._run("ROLLBACK")
                self._read_worked()
                raise
        log.info("imported: %d QSOs, %d were there already, %d refused", len(added), double, len(bad))
        for uid in added:
            self.changed("import", uid)
        return {"added": len(added), "double": double, "refused": len(bad), "why": bad[:5]}
