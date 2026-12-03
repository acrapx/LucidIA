# SQLite connection (lucidia.sqlite in the data folder, config.DATA_DIR) + schema creation and migrations.
import hashlib
import sqlite3
from dataclasses import fields
from datetime import datetime, timezone
from pathlib import Path

from ..config import DB_FILE, machine
from ..contract.harness_contract import HarnessContract
from ..contract.llm_contract import LLMContract
from ..contract.server_contract import ServerContract

# One generic table for every record kind; typed views on top (read by Datasette, dashboard...).
SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id          TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,      -- "llm" | "harness" | "server" (a model server's other routes: slots, embeddings...)
    source      TEXT NOT NULL,      -- vendor (llm) or client id (harness)
    started_at  TEXT NOT NULL,      -- ISO 8601, UTC
    session_id  TEXT,
    raw_ref     TEXT UNIQUE,        -- raw flow id: makes replays idempotent
    payload     TEXT NOT NULL       -- full contract as JSON
);
CREATE INDEX IF NOT EXISTS events_started_at ON events (started_at);
CREATE INDEX IF NOT EXISTS events_session_id ON events (session_id);

-- Raw content behind an event (prompt, response, headers). Credentials redacted, bodies zlib-compressed.
CREATE TABLE IF NOT EXISTS raw_flows (
    raw_ref           TEXT PRIMARY KEY,   -- = events.raw_ref
    request_headers   TEXT NOT NULL,      -- JSON list of [name, value]
    response_headers  TEXT NOT NULL,
    request_body      BLOB,
    response_body     BLOB,
    request_line      TEXT,               -- "POST https://api.anthropic.com/v1/messages?beta=true HTTP/1.1"
    response_line     TEXT                -- "HTTP/1.1 200 OK"
);

-- Source entry behind a harness event (one line of a client log), secrets redacted, zlib-compressed.
-- One entry can give several events (an assistant message with 3 tool calls): they share its raw_ref prefix.
CREATE TABLE IF NOT EXISTS raw_entries (
    raw_ref  TEXT PRIMARY KEY,          -- id of the entry in its log
    source   TEXT NOT NULL,             -- where it was read (log file path)
    entry    BLOB NOT NULL              -- the entry as read (JSON line)
);

-- Client logs already read: bytes read so far per file. Emptied by a clear, so logs are read again from the start.
CREATE TABLE IF NOT EXISTS harness_sources (
    path    TEXT PRIMARY KEY,
    offset  INTEGER NOT NULL
);

-- Remote session of a client (a remote-control feature) -> local session. Linked only when certain: all the API calls
-- quoted by the remote session's worker events (request_id) carry the same local session id. NULL = ambiguous.
CREATE TABLE IF NOT EXISTS session_links (
    remote_session_id  TEXT PRIMARY KEY,
    session_id         TEXT
);
CREATE INDEX IF NOT EXISTS events_request_id ON events (json_extract(payload, '$.request_id'));
CREATE INDEX IF NOT EXISTS events_remote_session ON events (json_extract(payload, '$.remote_session_id'));

CREATE INDEX IF NOT EXISTS events_kind ON events (kind);

-- Small key/value store, kept when the captured data is deleted.
-- "generation": bumped by every clear. seq (rowid) restarts at 1 afterwards, so live readers compare generations.
-- "pref.<name>": dashboard preferences as JSON (e.g. pref.layout.<name>: a saved column layout, pref.layout-active).
CREATE TABLE IF NOT EXISTS meta (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
"""

# Columns added after a table was first created: CREATE TABLE IF NOT EXISTS never adds them to an existing database.
ADDED_COLUMNS = {"raw_flows": {"request_line": "TEXT", "response_line": "TEXT"}}


#### [add_missing_columns] ####
def _add_missing_columns(conn: sqlite3.Connection) -> None:
    for table, columns in ADDED_COLUMNS.items():
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        for name, kind in columns.items():
            if name in existing:
                continue
            try:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            except sqlite3.OperationalError as e:  # proxy and dashboard connecting at the same time: one of them wins
                if "duplicate column" not in str(e):
                    raise


#### [contract_views] ####
def _contract_view(view: str, contract: type, kind: str) -> str:
    """One column per contract field, generated so the view never drifts from the contract."""
    columns = ",\n    ".join(f"json_extract(payload, '$.{f.name}') AS {f.name}" for f in fields(contract))
    return f"DROP VIEW IF EXISTS {view};\nCREATE VIEW {view} AS SELECT\n    {columns}\nFROM events WHERE kind = '{kind}';\n"


def _views() -> str:
    return (_contract_view("llm_calls", LLMContract, "llm") + _contract_view("harness_events", HarnessContract, "harness")
            + _contract_view("server_requests", ServerContract, "server"))


# Meta keys renamed since: the stored value keeps its place under the new name (the old one stays if both exist).
RENAMED_META = "\nUPDATE OR IGNORE meta SET key = 'stack.scan' WHERE key = 'setup.scan';"  # the setup page became stack (2026-11-04)


#### [utc] ####
def utc(value: datetime) -> datetime:
    """Every time is stored in UTC: as text, times sort and compare in the right order only with one offset (a layer's
    own log writes local time, "...T10:25:30+01:00", which read as text comes after 09:32 UTC). A naive time is UTC."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


#### [migrations] ####
# Changes to the data already stored, applied once each, in order (meta "schema.migrations": how many are applied).
# Append only: never edit or remove one that has shipped.
def _utc_times(conn: sqlite3.Connection) -> None:
    """The times written before every time was stored in UTC (595 events of a layer's log, on 2026-11-13)."""
    rows = conn.execute("SELECT rowid, started_at FROM events WHERE started_at NOT LIKE '%+00:00'").fetchall()
    for rowid, text in rows:
        iso = utc(datetime.fromisoformat(text.replace("Z", "+00:00"))).isoformat()
        conn.execute("UPDATE events SET started_at = ?, payload = json_set(payload, '$.started_at', ?) WHERE rowid = ?",
                     (iso, iso, rowid))


MIGRATIONS = (_utc_times,)

# What the setup of this version of the code makes: when the database holds another one (a new file, an older or newer
# LucidIA, a contract with new fields), the next connection sets it up again. Read on every connection, written once.
FINGERPRINT = hashlib.sha256((SCHEMA + _views() + RENAMED_META + repr(ADDED_COLUMNS)
                              + repr([m.__name__ for m in MIGRATIONS]) + "machine").encode()).hexdigest()[:16]
FINGERPRINT_KEY, MIGRATIONS_KEY, MACHINE_KEY = "schema.fingerprint", "schema.migrations", "schema.machine"


def _ready(conn: sqlite3.Connection) -> bool:
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (FINGERPRINT_KEY,)).fetchone()
    except sqlite3.OperationalError:  # a new file: no meta table yet
        return False
    return row is not None and row[0] == FINGERPRINT


def _setup(conn: sqlite3.Connection, path: Path) -> None:
    """Schema, typed views, renamed keys, added columns, then the migrations not applied yet. One write transaction:
    two processes setting up at once (the proxy and the dashboard starting) would otherwise interleave DROP VIEW /
    CREATE VIEW, and one fails with "view llm_calls already exists"."""
    conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + _views() + RENAMED_META + "\nCOMMIT;")
    _add_missing_columns(conn)
    conn.execute("BEGIN IMMEDIATE")  # the count is read under the write lock: two processes never run a migration twice
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (MIGRATIONS_KEY,)).fetchone()
        for migration in MIGRATIONS[int(row[0]) if row else 0:]:
            migration(conn)
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (MIGRATIONS_KEY, str(len(MIGRATIONS))))
        # The machine whose captures these are: all of them, one LucidIA per machine (config.machine; its file sits in
        # the database's own folder).
        conn.execute("INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)",
                     (MACHINE_KEY, machine(path.parent / "machine.json")["id"]))
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (FINGERPRINT_KEY, FINGERPRINT))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


#### [connect] ####
def connect(path: Path = DB_FILE) -> sqlite3.Connection:
    """Open the database. Its schema is set up (and migrated) only when it is not this version's yet: an ordinary
    connection only reads, so the pages' requests never wait on a write lock to open the database."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")  # readers (Datasette, CLI) don't block the proxy writing
    if not _ready(conn):
        _setup(conn, path)
    return conn


#### [compact] ####
def compact(conn: sqlite3.Connection) -> None:
    """Give freed pages back to the disk: rebuild the file, then empty the WAL.
    Only after a clear: VACUUM may renumber rowids, and rowid is the dashboard's seq."""
    conn.execute("VACUUM")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")


#### [disk_size] ####
def disk_size(path: Path = DB_FILE) -> int:
    """Bytes on disk: database file + its WAL and shared-memory files."""
    files = (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm"))
    return sum(f.stat().st_size for f in files if f.exists())
