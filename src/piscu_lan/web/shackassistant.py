"""ShackAssistant's network logbook: a MariaDB or MySQL server with one database for each logbook.

A logbook there is used the way ShackAssistant does it (its Models/NetworkLogStore.cs). Every change takes a number
from the table ``seq`` first and puts it in the row's ``change_seq``: that is how the other computers see it. A QSO is
never deleted, its row says deleted=1. Of two versions of a QSO they take the one with the highest ``origin_seq``, so a
change from here gets a higher one than the row had. Only what was changed here is written, so whatever a QSO has that
the Pi knows nothing of stays. A new logbook gets the very tables that ShackAssistant makes (Servers.make); those of one
that is there are never altered.

The logins stay on the Pi, in a file only the service can read; a password is never given back or logged.
"""

from __future__ import annotations

import contextlib
import json
import re
import socket
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path

from . import services
from .logbook import LOCATOR, Away, LogError, call_of, mode_of
from .qrz import write_private

#: The form of the tables this was made for (SqliteLogStore.SchemaVersion).
SCHEMA = "1"
#: Our fields and their columns; start is date and time there.
COLUMNS = {
    "callsign": "callsign", "band": "band", "mode": "mode", "submode": "submode", "freq": "frequency", "sent": "sent",
    "received": "received", "locator": "locator", "name": "name", "country": "country", "dxcc": "dxcc", "cqz": "cq_zone",
    "ituz": "itu_zone", "state": "state", "qsl_via": "qsl_via", "comment": "comment", "station": "my_callsign",
    "my_locator": "my_locator", "operator": "my_operator",
}  # fmt: skip
#: ADIF fields that the logbook on the Pi has no place for, and theirs has.
EXTRA = {
    "SAT_NAME": "satellite", "PROP_MODE": "propagation", "FREQ_RX": "frequency_rx", "BAND_RX": "band_rx", "ARRL_SECT": "arrl_sect",
    "POTA_REF": "pota_ref", "WWFF_REF": "wwff_ref", "SOTA_REF": "sota_ref", "IOTA": "iota_ref", "MY_POTA_REF": "my_pota_ref",
    "MY_WWFF_REF": "my_wwff_ref", "MY_SOTA_REF": "my_sota_ref", "MY_IOTA": "my_iota_ref",
}  # fmt: skip
#: All that ShackAssistant has a column for, in the order of its QsoRecord; the ones in QSO_FLAGS are yes or no.
QSO_COLUMNS = (
    "date time callsign name country band mode submode frequency sent received locator comment satellite propagation dxcc cq_zone itu_zone state "
    "arrl_sect sent_exchange received_exchange my_callsign my_operator my_locator my_location my_arrl_sect transmitter station_name radio_nr "
    "frequency_rx band_rx qsl_sent qsl_sent_date qsl_sent_via qsl_received qsl_received_date qsl_received_via qsl_via qsl_queued qsl_queue_printed "
    "swl swl_received swl_callsign swl_received_date contest lotw_sent lotw_sent_date lotw_received lotw_received_date eqsl_sent eqsl_sent_date "
    "eqsl_received eqsl_received_date eqsl_ag pota_ref my_pota_ref wwff_ref my_wwff_ref sota_ref my_sota_ref iota_ref my_iota_ref club_log_match "
    "club_log_match_date"
).split()
QSO_FLAGS = {"qsl_queued", "swl", "swl_received"}
#: The tables of a logbook, as in ShackAssistant's NetworkLogStore.Schema.
TABLES = {
    "meta": "`key` VARCHAR(64) NOT NULL PRIMARY KEY, value TEXT NOT NULL",
    "seq": "id TINYINT NOT NULL PRIMARY KEY, n BIGINT NOT NULL",
    "station": "`key` VARCHAR(64) NOT NULL PRIMARY KEY, value TEXT NOT NULL",
    "contest": "id INT NOT NULL PRIMARY KEY, rec LONGTEXT NOT NULL",
    "station_seen": "machine VARCHAR(64) NOT NULL PRIMARY KEY, callsign VARCHAR(32) NOT NULL DEFAULT '', `operator` VARCHAR(32) NOT NULL DEFAULT '', "
    "band VARCHAR(16) NOT NULL DEFAULT '', mode VARCHAR(16) NOT NULL DEFAULT '', contest VARCHAR(64) NOT NULL DEFAULT '', "
    "version VARCHAR(16) NOT NULL DEFAULT '', address VARCHAR(45) NOT NULL DEFAULT '', fp_serial VARCHAR(8) NOT NULL DEFAULT '', "
    "fp_rules VARCHAR(8) NOT NULL DEFAULT '', definition VARCHAR(64) NOT NULL DEFAULT '', seen_utc DATETIME NOT NULL",
    "ctd_share": "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, asked_by VARCHAR(64) NOT NULL, asked_of VARCHAR(64) NOT NULL, "
    "folder VARCHAR(64) NOT NULL, name VARCHAR(128) NOT NULL DEFAULT '', body LONGTEXT NOT NULL, ready TINYINT NOT NULL DEFAULT 0, "
    "at_utc DATETIME NOT NULL, KEY ix_share (asked_by, folder)",
    "serial_hold": "n BIGINT NOT NULL PRIMARY KEY, origin VARCHAR(64) NOT NULL, held_utc DATETIME NOT NULL",
    "qso": "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, uid CHAR(32) NOT NULL, change_seq BIGINT NOT NULL, origin_seq BIGINT NOT NULL DEFAULT 0, "
    "deleted TINYINT NOT NULL DEFAULT 0, qso_utc DATETIME NULL, origin VARCHAR(64), created_utc DATETIME NULL, "
    + "".join(f"`{c}` " + ("TINYINT NOT NULL DEFAULT 0" if c in QSO_FLAGS else "TEXT" if c == "comment" else "VARCHAR(255) NOT NULL DEFAULT ''") + ", "
              for c in QSO_COLUMNS)
    + "UNIQUE KEY ux_uid (uid), KEY ix_seq (change_seq), KEY ix_call (callsign)",
}  # fmt: skip
#: The version of a logbook file that ShackAssistant writes next to SCHEMA (LogBook.CurrentVersion).
BOOK_VERSION = "3.8"
#: What it keeps of an upload; only written here, by their own names.
FLAGS = {"eqsl_sent", "eqsl_sent_date"}
#: What a logbook says of its own station.
STATION = {"station": "Callsign", "locator": "Locator", "operator": "Operator", "location": "Location"}
#: The rest of ShackAssistant's Station Setup, by its own keys: "text", "upper" (in capitals), "call", "flag" ("True" or
#: "False"), the highest number of a zone, or "secret". A secret is only written here, and the page only hears
#: whether there is one; for the uploads the Pi reads those that they need (upload_setup).
SETUP: dict[str, str | int] = {
    "Name": "text", "Street": "text", "Postalcode": "upper", "City": "text", "County": "text", "Country": "text", "Email": "text",
    "CQ Zone": 40, "ITU Zone": 90, "ARRL Section": "upper",
    "QRZUpload": "flag", "QRZAPI": "secret", "LoTWLocation": "text",
    "ClubLogUpload": "flag", "ClubLogEmail": "text", "ClubLogPassword": "secret",
    "EqslUpload": "flag", "EqslUser": "call", "EqslPassword": "secret", "EqslQthNickname": "text",
    "HrdLogUpload": "flag", "HrdLogCallsign": "call", "HrdLogCode": "secret", "HrdLogOnAir": "flag",
    "Qo100DxUpload": "flag", "Qo100DxApiKey": "secret",
}  # fmt: skip
SECRETS = [key for key, kind in SETUP.items() if kind == "secret"]
#: Every row has these besides.
OWN = {"uid", "change_seq", "origin_seq", "deleted", "qso_utc", "origin", "created_utc", "date", "time"}
#: Rows taken at a time.
PAGE = 2000
#: The server is away or busy: 2xxx is the client's own trouble with the connection, the others are too many
#: connections, shutting down, a lock that took too long and a deadlock.
BUSY = {0, 1040, 1053, 1205, 1213}


def setup_values(fields: dict, known: dict[str, str | int] = SETUP) -> dict[str, str]:
    """Fields of SETUP as they go into the logbook. A secret that is empty stays what it was; None removes it."""
    values = {}
    for key, value in fields.items():
        kind = known.get(key)
        if kind is None:
            raise LogError(f"unknown field {str(key)[:40]}")
        if kind == "flag":
            values[key] = "True" if value is True else "False"
            continue
        if kind == "secret" and value == "":
            continue
        text = str(value if value is not None else "")
        if len(text) > 200 or re.search(r"[\x00-\x1f\x7f]", text):
            raise LogError(f"{key} is too long, or has a character that cannot be used")
        if key != "EqslPassword":  # ShackAssistant keeps that one as it was typed
            text = text.strip()
        if kind in ("upper", "call"):
            text = text.upper()
        if kind == "call" and text:
            text = call_of(text)
        if isinstance(kind, int) and text and not (text.isascii() and text.isdigit() and 1 <= int(text) <= kind):
            raise LogError(f"{key} is a number from 1 to {kind}")
        values[key] = text
    return values


def nice(database: str) -> str:
    """The name as ShackAssistant shows it."""
    return database[3:] if database.lower().startswith("sa_") else database


def database_for(name: str) -> str:
    """The database that ShackAssistant would make for a logbook of this name (NetworkLogStore.DatabaseNameFor)."""
    made = "sa_" + "".join(c if c.isalpha() or c.isdecimal() else "_" for c in name.strip().lower())
    made = made.rstrip("_")[:64]
    if len(made) < 4:
        raise LogError("a name on a server needs letters or digits")
    return made


def connect(login: dict, database: str):
    try:
        import pymysql
    except ImportError:
        raise LogError("this needs PyMySQL, which is not on this Pi: run the installer once more") from None
    return pymysql.connect(host=login["host"], port=login["port"], user=login["user"], password=login["password"], database=database or None,
                           charset="utf8mb4", connect_timeout=6, read_timeout=10, write_timeout=10, autocommit=True)  # fmt: skip


def _problem(exc: Exception, host: str) -> LogError:
    code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else -1
    if isinstance(exc, OSError) or code in BUSY or 2000 <= code < 3000:
        return Away(f"{host} does not answer")
    why = {
        1007: "there is already a logbook with that name",
        1044: "this account has no rights there; it needs them on ShackAssistant's databases, which are called sa_…",
        1045: "the server did not accept the user name and password",
        1049: "that logbook is not on the server any more",
        1130: "the server does not let this Pi in: the account has to be allowed from other addresses",
        1142: "this account may not change that logbook",
    }.get(code)
    return LogError(f"{host}: {why or (str(exc.args[1]) if len(exc.args) > 1 else str(exc))[:200]}")


class Connection:
    """One connection, that says what is wrong in words."""

    def __init__(self, login: dict, database: str, connect_=connect) -> None:
        self.host = login["host"]
        with self._told():
            self._db = connect_(login, database)

    @contextlib.contextmanager
    def _told(self) -> Iterator[None]:
        try:
            yield
        except LogError:
            raise
        except Exception as exc:  # the package's own errors, and those of the network
            raise _problem(exc, self.host) from None

    def ask(self, sql: str, values: tuple | list = ()) -> list[tuple]:
        with self._told(), self._db.cursor() as cursor:
            cursor.execute(sql, values)
            return list(cursor.fetchall())

    def do(self, sql: str, values: tuple | list = ()) -> int:
        """Rows it was done to."""
        with self._told(), self._db.cursor() as cursor:
            return cursor.execute(sql, values)

    @contextlib.contextmanager
    def all_or_nothing(self) -> Iterator[None]:
        with self._told():
            self._db.begin()
        try:
            yield
            with self._told():
                self._db.commit()
        except BaseException:
            with contextlib.suppress(Exception):
                self._db.rollback()
            raise

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._db.close()


# ------------------------------------------------------------------ rows


def to_row(fields: dict[str, str]) -> dict[str, str | None]:
    """Fields of ours, and "extra", as columns of theirs. What has no column there is left out."""
    row: dict[str, str | None] = {}
    for field, value in fields.items():
        if field == "start":
            row["date"], row["time"], row["qso_utc"] = value[:10], value[11:], value or None
        elif field == "freq":
            whole, _, part = f"{int(value or 0) / 1e6:.6f}".partition(".")
            row["frequency"] = f"{whole}.{part.rstrip('0').ljust(3, '0')}" if value else ""
        elif field == "extra":
            row |= {EXTRA[tag]: text[:255] for tag, text in json.loads(value or "{}").items() if tag in EXTRA}
        elif field == "my_location" or field in FLAGS:
            row[field] = value
        elif field in COLUMNS:
            row[COLUMNS[field]] = value
    return row


def from_row(row: dict[str, object]) -> dict[str, str]:
    text = {k: str(v if v is not None else "").strip() for k, v in row.items()}
    qso = {field: text.get(column, "") for field, column in COLUMNS.items()}
    qso["callsign"], qso["band"] = qso["callsign"].upper(), qso["band"].lower()
    qso["mode"], qso["submode"] = mode_of(qso["mode"], qso["submode"])
    try:
        qso["freq"] = str(round(float(qso["freq"].replace(",", ".")) * 1e6)) if qso["freq"] else ""
    except (OverflowError, ValueError):
        qso["freq"] = ""
    at = re.fullmatch(r"(\d{4}-\d\d-\d\d) (\d\d:\d\d)(:\d\d)?", f"{text['date']} {text['time']}")
    qso["start"] = qso["end"] = f"{at[1]} {at[2]}{at[3] or ':00'}" if at else ""
    extra = {tag: text[column] for tag, column in EXTRA.items() if text.get(column)}
    return qso | {"extra": json.dumps(extra, ensure_ascii=False) if extra else ""}


# ------------------------------------------------------------- a logbook


class Remote:
    """A logbook on the server; for one thread at a time."""

    def __init__(self, login: dict, database: str, connect_=connect, origin: str = "") -> None:
        self._db = Connection(login, database, connect_)
        self.host, self.name = login["host"], nice(database)
        self.title = f"{self.name} on {login['name']}"
        self.origin = (origin or socket.gethostname())[:64]
        self._columns: list[str] = []
        self._writable: set[str] = set()
        try:
            self.head()
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        self._db.close()

    def meta(self) -> dict[str, str]:
        """What says that something changed: "n" is the number of the latest change, "head_rev" that of the station."""
        found = {str(k): str(v) for k, v in self._db.ask("SELECT `key`, value FROM meta")}
        rows = self._db.ask("SELECT n FROM seq WHERE id = 1")
        return found | {"n": str(rows[0][0] if rows else 0)}

    def head(self) -> dict[str, str]:
        """The station of the logbook; raises when it is not one to work in."""
        columns = {str(r[0]).lower() for r in self._db.ask(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'qso'")}  # fmt: skip
        if not columns:
            raise LogError(f"{self.host}: {self.name} is not a logbook, or this account has no rights on it")
        if self.meta().get("schema", SCHEMA) != SCHEMA or "rec" in columns:
            raise LogError(f"{self.host}: {self.name} was made by a version of ShackAssistant that this version of PiSCU-LAN does not know")
        if missing := (OWN | set(COLUMNS.values())) - columns:
            raise LogError(f"{self.host}: {self.name} lacks {', '.join(sorted(missing)[:3])}: open it once in the newest ShackAssistant")
        if self._db.ask("SELECT COUNT(*) FROM contest")[0][0]:
            raise LogError(f"{self.name} is a contest logbook: ShackAssistant hands out the serial numbers there, so log in it from there")
        self._columns = ["date", "time", *COLUMNS.values(), *(c for c in EXTRA.values() if c in columns)]
        self._writable = {*self._columns, "qso_utc", *(({"my_location"} | FLAGS) & columns)}
        station = {str(k): str(v).strip() for k, v in self._db.ask(
            "SELECT `key`, value FROM station WHERE `key` IN (%s, %s, %s, %s)", [*STATION.values()])}  # fmt: skip
        try:
            call = call_of(station.get("Callsign"))
        except LogError:
            raise LogError(f"{self.name} has no station callsign yet: fill it in in ShackAssistant") from None
        try:
            operator = call_of(station.get("Operator"))
        except LogError:
            operator = ""
        locator = station.get("Locator", "").upper()[:8]
        return {"station": call, "operator": operator, "locator": locator if LOCATOR.fullmatch(locator) else "",
                "location": station.get("Location", "")}  # fmt: skip

    checked = staticmethod(setup_values)

    def setup(self) -> dict[str, str | bool]:
        """The rest of the station setup (SETUP); of a secret only whether it is there."""
        plain = [key for key in SETUP if key not in SECRETS]
        found = {str(k): str(v or "") for k, v in self._db.ask(
            f"SELECT `key`, value FROM station WHERE `key` IN ({', '.join(['%s'] * len(plain))})", plain)}  # fmt: skip
        there = {str(k) for (k,) in self._db.ask(
            f"SELECT `key` FROM station WHERE value <> '' AND `key` IN ({', '.join(['%s'] * len(SECRETS))})", SECRETS)}  # fmt: skip
        return {key: key in there if kind == "secret" else found.get(key, "").lower() == "true" if kind == "flag" else found.get(key, "")
                for key, kind in SETUP.items()}  # fmt: skip

    def uploads(self) -> list[str]:
        """The services that this logbook uploads to."""
        found = self._station([*services.FLAGS.values()])
        return [name for name, flag in services.FLAGS.items() if found.get(flag, "").lower() == "true"]

    def upload_setup(self) -> dict[str, str]:
        """What the uploads log in with, so with the passwords: for web/upload.py only."""
        return self._station([key for needs in services.NEEDS.values() for key in needs if key in SETUP])

    def _station(self, keys: list[str]) -> dict[str, str]:
        rows = self._db.ask(f"SELECT `key`, value FROM station WHERE `key` IN ({', '.join(['%s'] * len(keys))})", keys)
        found = {str(k): re.sub(r"[\x00-\x1f\x7f]", "", str(v or "")) for k, v in rows}
        return {k: v if k == "EqslPassword" else v.strip() for k, v in found.items()}

    def set_station(self, fields: dict[str, str], more: dict[str, str]) -> None:
        """Changes the station of the logbook, for everybody who works in it; ``fields`` as in STATION, ``more`` from
        setup_values. What is not named stays as it is."""
        put = "INSERT INTO {} (`key`, value) VALUES (%s, %s) ON DUPLICATE KEY UPDATE value = VALUES(value)"
        with self._db.all_or_nothing():
            for key, value in ({STATION[field]: value for field, value in fields.items()} | more).items():
                self._db.do(put.format("station"), (key, value))
            # Another value here makes the other computers read the station again.
            self._db.do(put.format("meta"), ("head_rev", uuid.uuid4().hex.upper()))

    def changes(self, since: int) -> list[tuple[int, str, dict[str, str] | None]]:
        """(number, uid, QSO) of the next changes, None for a QSO that was deleted; empty when there are no more."""
        names = ", ".join(f"`{c}`" for c in self._columns)
        rows = self._db.ask(f"SELECT change_seq, uid, deleted, {names} FROM qso WHERE change_seq > %s ORDER BY change_seq LIMIT {PAGE}", (since,))
        return [(int(n), str(uid), None if gone else from_row(dict(zip(self._columns, row, strict=True)))) for n, uid, gone, *row in rows]

    def write(self, jobs: list[tuple[str, str, dict[str, str]]]) -> None:
        """Does (what, uid, fields) for each: "add", "change" or "remove"; all of them or none.
        A QSO that is there already is not added again, and one that was deleted there stays deleted."""
        with self._db.all_or_nothing():
            for what, uid, fields in jobs:
                # The counter first, always: everybody waits for that one row, so nobody waits for each other.
                number = self._number()
                there = self._db.ask("SELECT deleted, origin_seq FROM qso WHERE uid = %s", (uid,))
                if bool(there) == (what == "add") or (there and there[0][0]):
                    continue
                own = self._db.ask("SELECT IFNULL(MAX(origin_seq), 0) FROM qso WHERE origin = %s", (self.origin,))[0][0]
                row = {"change_seq": number, "origin": self.origin, "origin_seq": max(int(own), int(there[0][1]) if there else 0) + 1}
                if what == "remove":
                    row["deleted"] = 1
                else:
                    row |= {k: v for k, v in to_row(fields).items() if k in self._writable}
                if what == "add":
                    row |= {"uid": uid, "deleted": 0}
                    names = ", ".join(f"`{c}`" for c in row)
                    self._db.do(f"INSERT INTO qso (created_utc, {names}) VALUES (UTC_TIMESTAMP(){', %s' * len(row)})", [*row.values()])
                else:
                    names = ", ".join(f"`{c}` = %s" for c in row)
                    self._db.do(f"UPDATE qso SET {names} WHERE uid = %s", [*row.values(), uid])

    def _number(self) -> int:
        take = "UPDATE seq SET n = LAST_INSERT_ID(n + 1) WHERE id = 1"
        if not self._db.do(take):
            self._db.do("INSERT IGNORE INTO seq (id, n) SELECT 1, IFNULL(MAX(change_seq), 0) FROM qso")
            self._db.do(take)
        return int(self._db.ask("SELECT LAST_INSERT_ID()")[0][0])


# --------------------------------------------------------------- servers


class Servers:
    """The logins, each under a name of the operator's. What a logbook here refers to is its key, which stays the same
    when the name or the address changes; it looks like "host:port"."""

    def __init__(self, path: Path, connect_=connect) -> None:
        self._path, self._connect = path, connect_
        self._lock = threading.Lock()
        self._logins: dict[str, dict] = {}
        try:
            data = json.loads(path.read_text("utf-8"))
            self._logins = {k: {"name": str(v.get("name") or v["host"]), "host": str(v["host"]), "port": int(v["port"]), "user": str(v["user"]),
                                "password": str(v["password"])}
                            for k, v in data.items()}  # fmt: skip
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            pass

    def known(self) -> list[dict]:
        """Without the passwords."""
        return [{"server": k} | {f: v[f] for f in ("name", "host", "port", "user")} for k, v in self._logins.items()]

    def _login(self, server: object) -> dict:
        login = self._logins.get(str(server))
        if login is None:
            raise LogError(f"there is no login for {str(server)[:80]} any more: add the server under SQL logbooks")
        return login

    def save(self, server: object, name: object, host: object, port: object, user: object, password: object) -> str:
        """Keeps a login, a new one when ``server`` is empty, and gives its key. An empty password keeps the one there
        was, but only for the same account: it must not go to another address."""
        name = " ".join(str(name or "").split())
        host, user, password = str(host or "").strip().lower(), str(user or "").strip(), str(password or "")
        try:
            number = int(str(port or "").strip() or 3306)
        except ValueError:
            number = 0
        if not name or len(name) > 40:
            raise LogError("give the server a name, of 40 characters at most")
        if not re.fullmatch(r"[a-z0-9]([a-z0-9._-]{0,252})", host) or not 0 < number < 65536:
            raise LogError("fill in the name or address of the server, and its port (usually 3306)")
        if not user or max(len(user), len(password)) > 200:
            raise LogError("fill in the user name and password of the server")
        with self._lock:
            key = str(server or "")
            before = self._login(key) if key else {}
            for other, login in self._logins.items():
                if other != key and login["name"].casefold() == name.casefold():
                    raise LogError(f"there is already a server called {login['name']}")
                if other != key and (login["host"], login["port"], login["user"]) == (host, number, user):
                    raise LogError(f"this account is there already: {login['name']}")
            if not password and before:
                if (before["host"], before["port"], before["user"]) != (host, number, user):
                    raise LogError("type the password again: this is another server or user name")
                password = before["password"]
            if not key:
                key, n = f"{host}:{number}", 1
                while key in self._logins:
                    n += 1
                    key = f"{host}:{number}#{n}"
            self._logins = self._logins | {key: {"name": name, "host": host, "port": number, "user": user, "password": password}}
            write_private(self._path, self._logins)
        return key

    def forget(self, server: object = None) -> None:
        """Removes a login; without a server all of them."""
        with self._lock:
            self._logins = {k: v for k, v in self._logins.items() if server is not None and k != server}
            if self._logins:
                write_private(self._path, self._logins)
            else:
                self._path.unlink(missing_ok=True)

    def find(self, server: object) -> list[dict]:
        """The logbooks on a server: {"database", "name", "station", "qsos", "contest"}."""
        db = Connection(self._login(server), "", self._connect)
        try:
            found = []
            for (database,) in db.ask(
                "SELECT table_schema FROM information_schema.tables WHERE table_name IN ('qso', 'meta') "
                "AND table_schema NOT IN ('mysql', 'information_schema', 'performance_schema', 'sys') "
                "GROUP BY table_schema HAVING COUNT(DISTINCT table_name) = 2 ORDER BY table_schema"):  # fmt: skip
                if "`" in database:
                    continue
                book = {"database": database, "name": nice(database), "station": "", "qsos": 0, "contest": False}
                with contextlib.suppress(LogError):  # one that cannot be read does not cost the list
                    book["qsos"] = int(db.ask(f"SELECT COUNT(*) FROM `{database}`.qso WHERE deleted = 0")[0][0])
                    book["contest"] = bool(db.ask(f"SELECT COUNT(*) FROM `{database}`.contest")[0][0])
                    for (call,) in db.ask(f"SELECT value FROM `{database}`.station WHERE `key` = 'Callsign'"):
                        book["station"] = str(call)
                found.append(book)
            return found
        finally:
            db.close()

    def make(self, server: str, name: str, station: dict[str, str]) -> str:
        """Makes an empty logbook as ShackAssistant does and gives its database; ``station`` as in STATION. Never touches
        one that is there. What says that it is a logbook goes in last, so one that failed halfway can be made again."""
        login, database = self._login(server), database_for(name)
        there = LogError(f"there is already a logbook called {nice(database)} on {login['name']}")
        db = Connection(login, "", self._connect)
        try:
            tables = {str(t).lower() for (t,) in db.ask("SELECT table_name FROM information_schema.tables WHERE table_schema = %s", (database,))}
            if tables - TABLES.keys():
                raise there
            if not db.ask("SELECT schema_name FROM information_schema.schemata WHERE schema_name = %s", (database,)):
                db.do(f"CREATE DATABASE `{database}` CHARACTER SET utf8mb4")
        finally:
            db.close()
        db = Connection(login, database, self._connect)
        try:
            for table in ("meta", "qso"):
                if table in tables and db.ask(f"SELECT COUNT(*) FROM {table}")[0][0]:
                    raise there
            for table, columns in TABLES.items():
                db.do(f"CREATE TABLE IF NOT EXISTS {table} ({columns}) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4")
            with db.all_or_nothing():
                db.do("INSERT IGNORE INTO seq (id, n) SELECT 1, IFNULL(MAX(change_seq), 0) FROM qso")
                for field, value in station.items():
                    db.do("INSERT INTO station (`key`, value) VALUES (%s, %s) ON DUPLICATE KEY UPDATE value = VALUES(value)", (STATION[field], value))
                for key, value in (("schema", SCHEMA), ("book_version", BOOK_VERSION), ("logbook_id", ""), ("head_rev", uuid.uuid4().hex.upper())):
                    db.do("INSERT INTO meta (`key`, value) VALUES (%s, %s)", (key, value))
        finally:
            db.close()
        return database

    def open(self, server: str, database: str) -> Remote:
        return Remote(self._login(server), database, self._connect)
