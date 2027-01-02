# SPDX-License-Identifier: GPL-3.0-only
"""Durable record of operations, events and the state each map should be in.

The journal explains and remembers; it never repeats an operation. The panel stays the
authority on the real state of a map. If the journal cannot be used, automatic starts and
schedules are refused, while an operator can still save, stop and start maps.
"""
import contextlib
import json
import os
import sqlite3
import threading
import time

SCHEMA = 7
KEEP_SECONDS = 90 * 86400
KEEP_OPERATIONS = 5000
KEEP_EVENTS = 20000
PRUNE_EVERY = 200
MARK = "restore-unfinished."  # file name, followed by the server ID
# Only these fields are stored. Values are fixed texts and names made by the controller itself.
EVENT_FIELDS = ("action", "source", "schedule", "status", "previous", "reason", "version", "mode", "server", "setting", "user")
# "resume": stopped only because the controller itself was stopped.
DESIRED = ("online", "offline", "resume")


class Journal:
    def __init__(self, path=":memory:", *, wall=time.time, say=print):
        self.path, self.wall, self.say = path, wall, say
        self.lock = threading.RLock()
        self.failed = False
        self.db = None
        self.wanted = {}
        self.folder = None if path == ":memory:" else os.path.dirname(os.path.abspath(path))
        self.unfinished, self.unreadable = set(), False  # server IDs with a world that a restore may have left incomplete
        self.marks()
        try:
            if path != ":memory:" and not os.path.lexists(path):
                os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            self.db = sqlite3.connect(path, timeout=5, check_same_thread=False, isolation_level=None)
            self.prepare()
            self.wanted = dict(self.db.execute("SELECT server, state FROM desired"))
        except (sqlite3.Error, OSError, ValueError) as exc:
            self.fail(exc)

    def prepare(self):
        version, = self.db.execute("PRAGMA user_version").fetchone()
        if version > SCHEMA:
            raise ValueError("made by a newer controller version")
        self.db.execute("PRAGMA synchronous=FULL")
        if version < 1:
            self.db.executescript("""BEGIN IMMEDIATE;
                CREATE TABLE desired (server TEXT PRIMARY KEY, state TEXT NOT NULL, at REAL NOT NULL);
                CREATE TABLE operations (id INTEGER PRIMARY KEY AUTOINCREMENT, started REAL NOT NULL, finished REAL,
                    source TEXT NOT NULL, action TEXT NOT NULL, maps TEXT NOT NULL, status TEXT NOT NULL);
                CREATE TABLE signals (operation INTEGER NOT NULL REFERENCES operations(id), at REAL NOT NULL,
                    map TEXT NOT NULL, signal TEXT NOT NULL, result TEXT NOT NULL);
                CREATE INDEX signals_operation ON signals(operation);
                PRAGMA user_version=1;
                COMMIT;""")
        if version < 2:
            self.db.executescript("""BEGIN IMMEDIATE;
                CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, kind TEXT NOT NULL,
                    level TEXT NOT NULL, maps TEXT NOT NULL, details TEXT NOT NULL, operation INTEGER);
                PRAGMA user_version=2;
                COMMIT;""")
        if version < 3:
            self.db.executescript("""BEGIN IMMEDIATE;
                CREATE TABLE seen (kind TEXT NOT NULL, item TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (kind, item));
                PRAGMA user_version=3;
                COMMIT;""")
        if version < 4:
            self.db.executescript("""BEGIN IMMEDIATE;
                CREATE TABLE changes (id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL NOT NULL, finished REAL, server TEXT NOT NULL,
                    name TEXT NOT NULL, value TEXT, previous TEXT, status TEXT NOT NULL, reason TEXT, before_hash TEXT, after_hash TEXT);
                PRAGMA user_version=4;
                COMMIT;""")
        if version < 5:
            self.db.executescript("""BEGIN;
                CREATE TABLE backup_checks (uuid TEXT PRIMARY KEY, at REAL NOT NULL, ok INTEGER NOT NULL, facts TEXT NOT NULL);
                PRAGMA user_version=5;
                COMMIT;""")
        if version < 6:
            self.db.executescript("""BEGIN;
                CREATE TABLE visits (player TEXT NOT NULL, server TEXT NOT NULL, name TEXT NOT NULL, first REAL NOT NULL, last REAL NOT NULL,
                    seconds REAL NOT NULL, PRIMARY KEY (player, server));
                PRAGMA user_version=6;
                COMMIT;""")
        if version < 7:
            self.db.executescript("""BEGIN;
                CREATE TABLE mod_changes (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, server TEXT NOT NULL, before TEXT NOT NULL, after TEXT NOT NULL);
                PRAGMA user_version=7;
                COMMIT;""")

    def fail(self, exc):
        if not self.failed:
            self.failed = True
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            self.say(f"OPERATION JOURNAL UNAVAILABLE ({reason}): automatic starts and schedules are refused; manual commands still work. "
                     "Check free disk space. If data/controller.sqlite3 is damaged, stop the controller with update prepare, delete that file and start again.")

    def execute(self, sql, values=()):
        """Run one durable statement. Returns None after a failure; never raises."""
        with self.lock:
            if self.db is None or self.failed:
                return None
            try:
                return self.db.execute(sql, values)
            except sqlite3.Error as exc:
                self.fail(exc)
                return None

    def rows(self, sql, values=()):
        with self.lock:
            cursor = self.execute(sql, values)
            try:
                return cursor.fetchall() if cursor else []
            except sqlite3.Error as exc:
                self.fail(exc)
                return []

    def close(self):
        with self.lock:
            if self.db is not None:
                self.db.close()
                self.db = None

    # --- Desired state ---

    def remember(self, server, state):
        if state not in DESIRED:
            raise ValueError("Invalid desired state")
        with self.lock:
            if self.wanted.get(server) != state:
                self.wanted[server] = state
                self.execute("INSERT OR REPLACE INTO desired VALUES (?, ?, ?)", (server, state, self.wall()))

    def desired(self):
        with self.lock:
            return dict(self.wanted)

    def forget_others(self, servers):
        """A map that was disabled or removed starts without history when it returns."""
        with self.lock:
            for server in set(self.wanted) - set(servers):
                del self.wanted[server]
                self.execute("DELETE FROM desired WHERE server = ?", (server,))

    # --- Worlds that may be incomplete ---

    # One file per server next to the database, so that a damaged or removed database cannot hide them.

    def marks(self):
        """Read the marks at the start. When that is impossible, every world counts as unfinished."""
        if self.folder is None:
            return
        try:
            self.unfinished = {name.removeprefix(MARK) for name in os.listdir(self.folder) if name.startswith(MARK)}
        except OSError as exc:
            self.unreadable = True
            self.say(f"UNFINISHED RESTORES UNKNOWN ({type(exc).__name__}): the data folder cannot be read, so no map is started. Saving and stopping still work.")

    def held(self, server):
        return self.unreadable or server in self.unfinished

    def sync(self):
        number = os.open(self.folder, os.O_RDONLY)
        try:
            os.fsync(number)
        finally:
            os.close(number)

    def hold(self, server):
        """Durable before the first file of a world is replaced. False when it cannot be recorded."""
        with self.lock:
            try:
                if self.folder is not None:
                    number = os.open(os.path.join(self.folder, MARK + server), os.O_CREAT | os.O_WRONLY, 0o600)
                    try:
                        os.fsync(number)
                    finally:
                        os.close(number)
                    self.sync()
            except OSError:
                return False
            self.unfinished.add(server)
            return True

    def release(self, server):
        """False when the mark could not be removed; the map then stays blocked."""
        with self.lock:
            if self.unreadable:
                return False
            try:
                if self.folder is not None:
                    with contextlib.suppress(FileNotFoundError):
                        os.unlink(os.path.join(self.folder, MARK + server))
                    self.sync()
            except OSError:
                return False
            self.unfinished.discard(server)
            return True

    # --- Operations ---

    def begin(self, action, maps, source):
        with self.lock:
            cursor = self.execute("INSERT INTO operations (started, source, action, maps, status) VALUES (?, ?, ?, ?, 'running')",
                                  (self.wall(), source, action, json.dumps(list(maps))))
            return cursor.lastrowid if cursor else None

    def signal(self, operation, name, signal, result):
        """Record 'sending' before a power signal, so an interruption cannot hide it."""
        if operation is not None:
            self.execute("INSERT INTO signals VALUES (?, ?, ?, ?, ?)", (operation, self.wall(), name, signal, result))

    def finish(self, operation, status):
        if operation is None:
            return
        with self.lock:
            self.execute("UPDATE operations SET finished = ?, status = ? WHERE id = ?", (self.wall(), status, operation))
            for table, column in (("signals", "operation"), ("operations", "id")):
                self.execute(f"DELETE FROM {table} WHERE {column} IN (SELECT id FROM operations WHERE status != 'running' "
                             "AND (started < ? OR id <= ?))", (self.wall() - KEEP_SECONDS, operation - KEEP_OPERATIONS))

    def interrupted(self):
        """Close operations that a previous process left unfinished, and return them once."""
        with self.lock:
            found = [self.record(row) for row in self.rows(
                "SELECT id, started, finished, source, action, maps, status FROM operations WHERE status = 'running' ORDER BY id")]
            for item in found:
                self.finish(item["id"], "interrupted")
            return found

    def recent(self, limit=20):
        return [self.record(row) for row in self.rows(
            "SELECT id, started, finished, source, action, maps, status FROM operations ORDER BY id DESC LIMIT ?", (limit,))]

    def last_power(self, name):
        """(source, action) of the last completed power action of this controller on a map, or None."""
        for source, action, maps in self.rows("SELECT source, action, maps FROM operations WHERE status = 'completed' "
                                              "AND action IN ('start', 'stop', 'restart') ORDER BY id DESC LIMIT 200", ()):
            if name in json.loads(maps):
                return source, action
        return None

    def recovery_starts(self, name, since):
        """Times of automatic starts after a crash, newest first, since an operator last acted on this map."""
        found = []
        for started, source, action, maps in self.rows(
                "SELECT started, source, action, maps FROM operations WHERE started >= ? AND action != 'save' ORDER BY id DESC", (since,)):
            if name not in json.loads(maps) or source == "autostart":
                continue
            if source != "recovery":
                break
            found.append(started)
        return found

    def visit(self, player, name, server, gap):
        """Remember a player who is online now. True when this is the start of a visit to this map."""
        with self.lock:
            now = self.wall()
            known = self.rows("SELECT last FROM visits WHERE player = ? AND server = ?", (player, server))
            if not known:
                self.execute("INSERT INTO visits (player, server, name, first, last, seconds) VALUES (?, ?, ?, ?, ?, 0)", (player, server, name, now, now))
                return True
            passed = now - known[0][0]
            self.execute("UPDATE visits SET name = ?, last = ?, seconds = seconds + ? WHERE player = ? AND server = ?",
                         (name, now, passed if 0 < passed <= gap else 0, player, server))
            return passed > gap

    def visits(self):
        return [dict(zip(("player", "server", "name", "last", "seconds"), row)) for row in
                self.rows("SELECT player, server, name, last, seconds FROM visits ORDER BY last DESC", ())]

    def forget_visits(self, before):
        """Remove old visits, or all of them with None."""
        self.execute("DELETE FROM visits WHERE last < ?", (float("inf") if before is None else before,))

    def mod_changed(self, server, before, after):
        self.execute("INSERT INTO mod_changes (at, server, before, after) VALUES (?, ?, ?, ?)", (self.wall(), server, json.dumps(before), json.dumps(after)))
        self.execute("DELETE FROM mod_changes WHERE at < ? AND id NOT IN (SELECT MAX(id) FROM mod_changes GROUP BY server)", (self.wall() - KEEP_SECONDS,))

    def mod_changes(self):
        """Newest first."""
        return [{"at": at, "server": server, "before": json.loads(before), "after": json.loads(after)} for at, server, before, after in
                self.rows("SELECT at, server, before, after FROM mod_changes ORDER BY id DESC LIMIT 200", ())]

    def backup_checked(self, uuid, ok, facts):
        facts = {key: value for key, value in facts.items() if key != "sizes"}  # names of these files are player IDs
        self.execute("INSERT OR REPLACE INTO backup_checks (uuid, at, ok, facts) VALUES (?, ?, ?, ?)", (uuid, self.wall(), int(ok), json.dumps(facts)))
        self.execute("DELETE FROM backup_checks WHERE at < ?", (self.wall() - 4 * KEEP_SECONDS,))

    def backup_checks(self):
        return {uuid: {"at": at, "ok": bool(ok), **json.loads(facts)} for uuid, at, ok, facts in
                self.rows("SELECT uuid, at, ok, facts FROM backup_checks", ())}

    def record(self, row):
        item = dict(zip(("id", "started", "finished", "source", "action", "maps", "status"), row))
        item["maps"] = json.loads(item["maps"])
        item["signals"] = {}
        for name, signal in self.rows("SELECT map, signal FROM signals WHERE operation = ? ORDER BY rowid", (item["id"],)):
            sent = item["signals"].setdefault(name, [])
            if signal not in sent:
                sent.append(signal)
        return item


    # --- Changes to game settings ---

    CHANGE = ("id", "created", "finished", "server", "name", "value", "previous", "status", "reason", "before_hash", "after_hash")

    def change_rows(self, where, values=()):
        return [dict(zip(self.CHANGE, row)) for row in self.rows(f"SELECT {', '.join(self.CHANGE)} FROM changes WHERE {where}", values)]

    def add_change(self, server, name, value, created=None):
        with self.lock:
            self.execute("UPDATE changes SET status = 'replaced', finished = ? WHERE server = ? AND name = ? AND status = 'waiting'",
                         (self.wall(), server, name))
            cursor = self.execute("INSERT INTO changes (created, server, name, value, status) VALUES (?, ?, ?, ?, 'waiting')",
                                  (self.wall() if created is None else created, server, name, value))
            self.execute("DELETE FROM changes WHERE status NOT IN ('waiting', 'writing') AND created < ?", (self.wall() - KEEP_SECONDS,))
            return cursor.lastrowid if cursor else None

    def waiting_changes(self, server):
        return self.change_rows("server = ? AND status IN ('waiting', 'writing') ORDER BY id", (server,))

    def recent_changes(self, limit=300):
        return self.change_rows("1 ORDER BY status IN ('waiting', 'writing') DESC, id DESC LIMIT ?", (limit,))

    def start_changes(self, ids, before, after):
        """Durable plan before a write. False when a change was cancelled meanwhile or cannot be recorded."""
        with self.lock:
            done = [self.execute("UPDATE changes SET status = 'writing', before_hash = ?, after_hash = ? WHERE id = ? AND status = 'waiting'",
                                 (before, after, number)) for number in ids]
            if all(cursor and cursor.rowcount == 1 for cursor in done):
                return True
            self.reset_changes([number for number, cursor in zip(ids, done) if cursor and cursor.rowcount == 1])
            return False

    def reset_changes(self, ids):
        for number in ids:
            self.execute("UPDATE changes SET status = 'waiting', before_hash = NULL, after_hash = NULL WHERE id = ?", (number,))

    def finish_change(self, number, status, *, reason=None, previous=None):
        self.execute("UPDATE changes SET status = ?, finished = ?, reason = ?, previous = ?, before_hash = NULL, after_hash = NULL WHERE id = ?",
                     (status, self.wall(), reason, previous, number))

    def cancel_change(self, number):
        cursor = self.execute("UPDATE changes SET status = 'cancelled', finished = ? WHERE id = ? AND status = 'waiting'", (self.wall(), number))
        return bool(cursor and cursor.rowcount == 1)

    def known(self, kind, item):
        return bool(self.rows("SELECT 1 FROM seen WHERE kind = ? AND item = ?", (kind, item)))

    def first_time(self, kind, item):
        """True once per item, also across restarts. False when that cannot be recorded."""
        cursor = self.execute("INSERT OR IGNORE INTO seen VALUES (?, ?, ?)", (kind, item, self.wall()))
        return bool(cursor and cursor.rowcount == 1)

    # --- Events ---

    def event(self, payload, level="info", operation=None):
        maps = payload.get("maps", [payload["map"]] if payload.get("map") else [])
        maps = [name for name in maps if isinstance(name, str)] if isinstance(maps, (list, tuple)) else []
        details = {key: str(payload[key])[:200] for key in EVENT_FIELDS if payload.get(key) is not None}
        with self.lock:
            cursor = self.execute("INSERT INTO events (at, kind, level, maps, details, operation) VALUES (?, ?, ?, ?, ?, ?)",
                                  (self.wall(), str(payload["kind"])[:80], level, json.dumps(maps), json.dumps(details), operation))
            if cursor and cursor.lastrowid % PRUNE_EVERY == 0:
                self.execute("DELETE FROM events WHERE at < ? OR id <= ?", (self.wall() - KEEP_SECONDS, cursor.lastrowid - KEEP_EVENTS))

    def events(self, limit=50, *, before=None, name=None, problems=False, kinds=None):
        """Newest events first; before is the id of the oldest event already shown."""
        where, values = ["1"], []
        if before is not None:
            where.append("id < ?")
            values.append(before)
        if name is not None:
            where.append("instr(maps, ?) > 0")
            values.append(json.dumps(name))
        if problems:
            where.append("level != 'info'")
        if kinds is not None:
            where.append(f"kind IN ({', '.join('?' * len(kinds))})")
            values += kinds
        rows = self.rows(f"SELECT id, at, kind, level, maps, details, operation FROM events WHERE {' AND '.join(where)} "
                         "ORDER BY id DESC LIMIT ?", (*values, limit))
        return [{**json.loads(details), "id": number, "at": at, "kind": kind, "level": level, "maps": json.loads(maps), "operation": operation}
                for number, at, kind, level, maps, details, operation in rows]


class AlreadyRunning(RuntimeError):
    pass


class InstanceLock:
    """Two controllers on the same files would send conflicting power signals."""

    def __init__(self, path):
        self.stream = None
        try:
            import fcntl
        except ImportError:
            return  # not on POSIX: development only
        stream = open(path, "a")
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            stream.close()
            raise AlreadyRunning("another controller process already uses these files") from None
        except OSError:
            stream.close()  # file system without locks
            return
        self.stream = stream

    def close(self):
        if self.stream:
            self.stream.close()
            self.stream = None
