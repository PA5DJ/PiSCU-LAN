"""A stand-in for ShackAssistant's database server: its tables in SQLite, behind what PyMySQL gives.

It knows only the statements that web/shackassistant.py uses, so a real server still has the last word."""

import re
import sqlite3
import threading

FIELDS = ("date time callsign name country band mode submode frequency sent received locator comment satellite propagation dxcc cq_zone itu_zone "
          "state arrl_sect sent_exchange received_exchange my_callsign my_operator my_locator my_location qsl_sent qsl_via qsl_queued contest "
          "frequency_rx band_rx pota_ref my_pota_ref wwff_ref my_wwff_ref sota_ref my_sota_ref iota_ref my_iota_ref eqsl_sent eqsl_sent_date "
          "my_arrl_sect qsl_sent_date qsl_sent_via qsl_received qsl_received_date qsl_received_via lotw_sent lotw_sent_date lotw_received "
          "lotw_received_date eqsl_received eqsl_received_date eqsl_ag swl_received swl_received_date swl_callsign transmitter station_name "
          "radio_nr swl").split()  # fmt: skip


class OperationalError(Exception):
    pass


class Database:
    def __init__(self, station="PA5DJ", contest=False, fields=FIELDS, empty=False):
        self.db = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
        self.busy = threading.RLock()
        if empty:
            return
        columns = "".join(f", {f} TEXT NOT NULL DEFAULT ''" for f in fields)
        self.db.executescript(f"""
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT); CREATE TABLE seq (id INTEGER PRIMARY KEY, n INTEGER);
            CREATE TABLE station (key TEXT PRIMARY KEY, value TEXT); CREATE TABLE contest (id INTEGER PRIMARY KEY, rec TEXT);
            CREATE TABLE qso (id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT UNIQUE NOT NULL, change_seq INTEGER NOT NULL, origin_seq INTEGER NOT NULL
                DEFAULT 0, deleted INTEGER NOT NULL DEFAULT 0, qso_utc TEXT, origin TEXT, created_utc TEXT{columns});
            INSERT INTO meta VALUES ('schema', '1'), ('logbook_id', 'one'), ('head_rev', 'a'); INSERT INTO seq VALUES (1, 0);
            INSERT INTO station VALUES ('Callsign', '{station}'), ('Locator', 'JO22tc'), ('Operator', ''),
                ('Location', 'Home'), ('ClubLogPassword', 'secret')""")
        if contest:
            self.db.execute("INSERT INTO contest VALUES (1, '{}')")

    def shack(self, uid, origin="SHACK-PC", **fields):
        """ShackAssistant on another computer adds or changes a QSO."""
        fields = {"date": "2026-12-30", "time": "18:45:00", "band": "20m", "mode": "SSB", "submode": "USB", "frequency": "14.2725"} | fields
        with self.busy:
            number = self.db.execute("UPDATE seq SET n = n + 1 RETURNING n").fetchone()[0]
            own = self.db.execute("SELECT IFNULL(MAX(origin_seq), 0) + 1 FROM qso WHERE origin = ?", (origin,)).fetchone()[0]
            row = {"uid": uid, "change_seq": number, "origin": origin, "origin_seq": own} | fields
            names, new = ", ".join(row), ", ".join(f"{k} = excluded.{k}" for k in row)
            self.db.execute(f"INSERT INTO qso ({names}) VALUES ({', '.join('?' * len(row))}) ON CONFLICT (uid) DO UPDATE SET {new}", [*row.values()])

    def has_qsos(self):
        with self.busy:
            return self.db.execute("SELECT 1 FROM sqlite_master WHERE name = 'qso'").fetchone() is not None

    def rows(self, where="deleted = 0"):
        with self.busy:
            cursor = self.db.execute(f"SELECT * FROM qso WHERE {where} ORDER BY id")
            return [dict(zip([c[0] for c in cursor.description], r, strict=True)) for r in cursor]


class Server:
    """What ``connect`` is for web/shackassistant.py."""

    def __init__(self, **databases):
        self.databases, self.away, self.read_only, self.said = databases, False, False, []
        self.uploads = False  # only the uploads may read the passwords
        self.no_rights, self.breaks_at = False, ""

    def __call__(self, login, database):
        self._check()
        if login["password"] != "right":
            raise OperationalError(1045, f"Access denied for user '{login['user']}'@'pi' (using password: YES)")
        if database and database not in self.databases:
            raise OperationalError(1049, "Unknown database")
        return _Connection(self, database)

    def _check(self):
        if self.away:
            raise OperationalError(2003, "Can't connect to MySQL server")


class _Connection:
    def __init__(self, server, name):
        self.server, self.name, self.last, self.holds = server, name, 0, False

    def begin(self):
        self._do("BEGIN")

    def commit(self):
        self._do("COMMIT")

    def rollback(self):
        self._do("ROLLBACK")

    def close(self):
        pass

    def _do(self, sql):
        self.server._check()
        base = self.server.databases[self.name]
        if sql == "BEGIN":
            base.busy.acquire()
        base.db.execute(sql)
        if sql != "BEGIN":
            base.busy.release()

    def cursor(self):
        return _Cursor(self)


class _Cursor:
    def __init__(self, connection):
        self.c, self.found = connection, []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def fetchall(self):
        return self.found

    def execute(self, sql, values=()):
        server, name = self.c.server, self.c.name
        server._check()
        server.said.append(sql)
        if server.read_only and re.match("INSERT|UPDATE", sql):
            raise OperationalError(1142, "command denied to user")
        if server.no_rights and sql.startswith("CREATE DATABASE"):
            raise OperationalError(1044, "Access denied for user to database")
        if "information_schema.schemata" in sql:
            self.found = [(n,) for n in server.databases if n == values[0]]
            return len(self.found)
        if "WHERE table_schema = %s" in sql:
            base = server.databases.get(values[0])
            self.found = base.db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite%'").fetchall() if base else []
            return len(self.found)
        if made := re.fullmatch(r"CREATE DATABASE `(\w+)` CHARACTER SET utf8mb4", sql):
            assert made[1] not in server.databases
            server.databases[made[1]] = Database(empty=True)
            return 1
        if made := re.fullmatch(r"(CREATE TABLE IF NOT EXISTS \w+ \(.*)\) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4", sql):
            if server.breaks_at and server.breaks_at in sql:
                raise OperationalError(2013, "Lost connection to MySQL server during query")
            text = re.sub(r", (UNIQUE )?KEY \w+ \([^)]*\)", "", made[1]).replace("BIGINT NOT NULL AUTO_INCREMENT", "INTEGER").replace("uid CHAR(32) NOT NULL", "uid CHAR(32) NOT NULL UNIQUE")
            server.databases[name].db.execute(text + ")")
            return 0
        if "information_schema.tables" in sql:
            self.found = [(n,) for n, b in sorted(server.databases.items()) if b.has_qsos()]
            return len(self.found)
        assert self.c.server.uploads or not re.search(r"SELECT .*value.* FROM station", sql) or not {"ClubLogPassword", "QRZAPI", "EqslPassword"} & {*values} or "SELECT `key` FROM" in sql
        if other := re.search(r"`(\w+)`\.(qso|contest|station)", sql):
            name, sql = other[1], sql.replace(other[0], other[2])
        base = server.databases[name]
        with base.busy:
            if "information_schema.columns" in sql:
                self.found = [(r[1],) for r in base.db.execute("PRAGMA table_info(qso)")]
                return len(self.found)
            if sql == "SELECT LAST_INSERT_ID()":
                self.found = [(self.c.last,)]
                return 1
            take = "LAST_INSERT_ID(n + 1)" in sql
            assert sql.count("%s") == len(values)
            sql = sql.replace("LAST_INSERT_ID(n + 1)", "n + 1").replace("UTC_TIMESTAMP()", "datetime('now')").replace("%s", "?").replace("INSERT IGNORE", "INSERT OR IGNORE")
            sql = sql.replace("ON DUPLICATE KEY UPDATE value = VALUES(value)", "ON CONFLICT (key) DO UPDATE SET value = excluded.value")
            cursor = base.db.execute(sql, values)
            self.found = cursor.fetchall()
            if take and cursor.rowcount:
                self.c.last = base.db.execute("SELECT n FROM seq").fetchone()[0]
            return cursor.rowcount
