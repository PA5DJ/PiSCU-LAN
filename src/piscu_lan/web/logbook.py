"""The logbooks on the Pi: QSOs of every mode, in SQLite (/var/lib/piscu-lan/logbook.db).

There can be several logbooks, each with the station's callsign, locator and operator; one is in use.
Every QSO keeps the station data it was made with, and a ``uid`` of its own, so that other logbooks
(ShackAssistant's, or one on the internet) can be brought up to date from here later on.

Modes are ADIF's: SSB with submode USB or LSB, FT8, and FT4 as MFSK with submode FT4. An import takes the names
that other programs write for them too, and keeps every field that the logbook itself has no place for (QSL, LoTW,
POTA, contests...): the export gives those back as they came.
The methods wait for the SD card: call them through asyncio.to_thread.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import unicodedata
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import __version__
from ..rig.models import BANDS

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
#: The most that is kept of them for one QSO (characters).
EXTRA = 6000
#: Rows per page of the list at most.
PAGE = 200

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS logbook (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    station TEXT NOT NULL, locator TEXT NOT NULL DEFAULT '', operator TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS qso (
    uid TEXT PRIMARY KEY, logbook INTEGER NOT NULL REFERENCES logbook(id) ON DELETE CASCADE,
    changed TEXT NOT NULL, extra TEXT NOT NULL DEFAULT '', {", ".join(f'"{f}" TEXT NOT NULL DEFAULT ""'.replace('DEFAULT ""', "DEFAULT ''") for f in FIELDS)});
CREATE INDEX IF NOT EXISTS qso_start ON qso (logbook, start);
CREATE INDEX IF NOT EXISTS qso_call ON qso (logbook, callsign);
"""


class LogError(ValueError):
    """A request that cannot be done; the text says why."""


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
        out.setdefault(tag, _ascii(value))
    return " ".join(f"<{tag}:{len(value)}>{value}" for tag, value in out.items() if value) + " <EOR>\n"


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
        #: Called with what happened ("add", "import", "change" or "remove") and the QSO's uid, once it is in the
        #: file; from the thread that did it. For sending QSOs on to other logbooks (docs/PLAN-LOG-UPLOAD.md).
        self.changed: Callable[[str, str], None] = lambda what, uid: None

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
            self._db = db
            self._use(self._meta("current"))

    def close(self) -> None:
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
        self.current = dict(row) if row else None
        if self.current:
            self._run("INSERT OR REPLACE INTO meta VALUES ('current', ?)", (str(self.current["id"]),))
        self._read_worked()

    def _read_worked(self) -> None:
        book = self.current["id"] if self.current else None
        self.worked = {(r[0], r[1]) for r in self._run("SELECT callsign, band FROM qso WHERE logbook = ?", (book,))}

    def _need(self) -> dict:
        if self.current is None:
            raise LogError("make a logbook first")
        return self.current

    # books

    def books(self) -> dict:
        with self._lock:
            rows = self._run(
                "SELECT b.*, (SELECT COUNT(*) FROM qso WHERE logbook = b.id) AS qsos FROM logbook b ORDER BY name COLLATE NOCASE"
            )
            return {"books": [dict(r) for r in rows], "current": self.current["id"] if self.current else None}

    @staticmethod
    def _book(fields: dict) -> tuple[str, str, str, str]:
        name = _text(fields.get("name"), "name")
        if not name:
            raise LogError("give the logbook a name")
        operator = fields.get("operator")
        return name, call_of(fields.get("station")), _locator(fields.get("locator")), call_of(operator) if operator else ""

    def create(self, fields: dict) -> None:
        with self._lock:
            made = self._run("INSERT INTO logbook (name, station, locator, operator) VALUES (?, ?, ?, ?)", self._book(fields))
            self._use(made.lastrowid)

    def change(self, book: object, fields: dict) -> None:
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
        """Removes a logbook with its QSOs; ``name`` has to be its name, as a safeguard."""
        with self._lock:
            if not self._run("DELETE FROM logbook WHERE id = ? AND name = ?", (book, name)).rowcount:
                raise LogError("the name is not right: nothing was removed")
            self._use(self.current["id"] if self.current else None)

    # QSOs

    def _insert(self, qso: dict[str, str], extra: str = "") -> str:
        book = self._need()
        qso = {"station": book["station"], "my_locator": book["locator"], "operator": book["operator"]} | {
            k: v for k, v in qso.items() if v} | {"extra": extra}  # fmt: skip
        uid = uuid.uuid4().hex
        names = ", ".join(f'"{f}"' for f in qso)
        self._run(f"INSERT INTO qso (uid, logbook, changed, {names}) VALUES (?, ?, ?{', ?' * len(qso)})",
                  (uid, book["id"], now(), *qso.values()))  # fmt: skip
        self.worked.add((qso["callsign"], qso["band"]))
        return uid

    def add(self, fields: dict) -> str:
        qso = check(fields)
        with self._lock:
            uid = self._insert(qso)
        self.changed("add", uid)
        return uid

    def edit(self, uid: object, fields: dict) -> None:
        with self._lock:
            row = self._run("SELECT * FROM qso WHERE uid = ?", (uid,)).fetchone()
            if row is None:
                raise LogError("that QSO is not in the logbook")
            qso = check({f: row[f] for f in FIELDS} | {f: v for f, v in fields.items() if f in FIELDS})
            names = ", ".join(f'"{f}" = ?' for f in qso)
            self._run(f"UPDATE qso SET changed = ?, {names} WHERE uid = ?", (now(), *qso.values(), uid))
            self._read_worked()
        self.changed("change", str(uid))

    def remove(self, uid: object) -> None:
        with self._lock:
            if not self._run("DELETE FROM qso WHERE uid = ?", (uid,)).rowcount:
                raise LogError("that QSO is not in the logbook")
            self._read_worked()
        self.changed("remove", str(uid))

    def find(self, text: object = "", offset: object = 0, sort: object = "start", down: object = True) -> dict:
        """QSOs of the logbook in use, newest first or by a field; ``text`` is a part of the callsign, name,
        country, locator or comment."""
        by = f'"{sort}"' if sort in FIELDS else "start"
        by = f"CAST({by} AS INTEGER)" if sort in ("freq", "dxcc", "cqz", "ituz") else by
        with self._lock:
            book, text = self._need()["id"], str(text or "").strip()
            where, values = "logbook = ?", [book]
            if text:
                like = "%" + re.sub(r"([\\%_])", r"\\\1", text) + "%"
                looked = ("callsign", "name", "country", "locator", "comment")
                where += " AND (" + " OR ".join(f"{f} LIKE ? ESCAPE '\\'" for f in looked) + ")"
                values += [like] * len(looked)
            count = self._run(f"SELECT COUNT(*) FROM qso WHERE {where}", values).fetchone()[0]
            offset = offset if isinstance(offset, int) and offset > 0 else 0
            rows = self._run(f"SELECT * FROM qso WHERE {where} ORDER BY {by} {'DESC' if down else 'ASC'}, start DESC, uid LIMIT ? OFFSET ?",
                             [*values, PAGE, offset])  # fmt: skip
            return {"count": count, "qsos": [{k: r[k] for k in ("uid", *FIELDS)} for r in rows]}

    def before(self, call: object) -> list[dict]:
        """The latest QSOs with a station, newest first."""
        with self._lock:
            rows = self._run('SELECT callsign, start, band, mode, submode FROM qso WHERE logbook = ? AND callsign = ? '
                             "ORDER BY start DESC LIMIT 50", (self._need()["id"], str(call or "").strip().upper()))  # fmt: skip
            return [dict(r) for r in rows]

    def export(self, end: bool = True) -> str:
        with self._lock:
            book = self._need()
            rows = self._run("SELECT * FROM qso WHERE logbook = ? ORDER BY start, uid", (book["id"],)).fetchall()
        head = {"ADIF_VER": "3.1.4", "CREATED_TIMESTAMP": datetime.now(timezone.utc).strftime("%Y%m%d %H%M%S"),
                "PROGRAMID": "PiSCU-LAN", "PROGRAMVERSION": __version__}  # fmt: skip
        lines = [f"PiSCU-LAN logbook {_ascii(book['name']).replace('<', '(')}", *(f"<{t}:{len(v)}>{v}" for t, v in head.items()), "<EOH>\n"]
        return "\n".join(lines) + "".join(to_adif(dict(row), end) for row in rows)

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
        for uid in added:
            self.changed("import", uid)
        return {"added": len(added), "double": double, "refused": len(bad), "why": bad[:5]}
