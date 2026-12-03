# The database: every time stored in UTC (a layer's log writes local time), the times already stored moved to UTC by a
# migration, and the schema set up once per version, not on every connection. Temporary databases only.
# Run: .venv/bin/python -m unittest discover -s tests
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from lucidia.contract.harness_contract import HarnessContract
from lucidia.storage import db, repository

PARIS = timezone(timedelta(hours=1))


class UtcTest(unittest.TestCase):
    def test_offsets_and_naive(self):
        self.assertEqual(db.utc(datetime(2026, 11, 13, 10, 25, 30, tzinfo=PARIS)).isoformat(), "2026-11-13T09:25:30+00:00")
        self.assertEqual(db.utc(datetime(2026, 11, 13, 9, 25, 30)).isoformat(), "2026-11-13T09:25:30+00:00")


class StorageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "lucidia.sqlite"

    def tearDown(self):
        self.tmp.cleanup()

    def test_event_in_local_time_stored_in_utc(self):
        conn = db.connect(self.path)
        event = HarnessContract(client="claude_code", raw_ref="r1", event="session", name="config-changes",
                                started_at=datetime(2026, 11, 13, 10, 25, 30, tzinfo=PARIS), session_id="s1")
        repository.insert_harness_contract(conn, event)
        column, payload = conn.execute("SELECT started_at, payload FROM events").fetchone()
        self.assertEqual(column, "2026-11-13T09:25:30+00:00")
        self.assertEqual(json.loads(payload)["started_at"], column)
        conn.close()

    def test_migration_moves_stored_times_to_utc(self):
        conn = db.connect(self.path)
        local = "2026-11-13T10:25:30+01:00"
        conn.execute("INSERT INTO events (id, kind, source, started_at, payload) VALUES ('e1', 'harness', 'claude_code', ?, ?)",
                     (local, json.dumps({"started_at": local})))
        # as stored by a LucidIA before the migration existed
        conn.execute("DELETE FROM meta WHERE key LIKE 'schema.%'")
        conn.commit()
        conn.close()
        conn = db.connect(self.path)
        column, payload = conn.execute("SELECT started_at, payload FROM events WHERE id = 'e1'").fetchone()
        self.assertEqual(column, "2026-11-13T09:25:30+00:00")
        self.assertEqual(json.loads(payload)["started_at"], column)
        self.assertEqual(conn.execute("SELECT value FROM meta WHERE key = ?", (db.MIGRATIONS_KEY,)).fetchone()[0],
                         str(len(db.MIGRATIONS)))
        conn.close()

    def test_schema_set_up_once(self):
        db.connect(self.path).close()
        with mock.patch.object(db, "_setup") as setup:
            db.connect(self.path).close()
        setup.assert_not_called()

    def test_new_or_other_version_set_up_again(self):
        db.connect(self.path).close()
        conn = sqlite_set(self.path, db.FINGERPRINT_KEY, "an-older-version")
        conn.close()
        with mock.patch.object(db, "_setup", wraps=db._setup) as setup:
            db.connect(self.path).close()
        setup.assert_called_once()

    def test_machine_recorded_beside_the_database(self):
        conn = db.connect(self.path)
        stored = conn.execute("SELECT value FROM meta WHERE key = ?", (db.MACHINE_KEY,)).fetchone()[0]
        self.assertEqual(json.loads((self.path.parent / "machine.json").read_text())["id"], stored)
        conn.close()

    def test_clear_kept_keeps_the_schema_bookkeeping(self):
        conn = db.connect(self.path)
        repository.set_meta(conn, "pref.layout.mine", "{}")
        self.assertEqual(repository.kept_results(conn).get("other", 0), 0)
        repository.clear_kept(conn)
        keys = {k for (k,) in conn.execute("SELECT key FROM meta")}
        self.assertIn(db.FINGERPRINT_KEY, keys)
        self.assertNotIn("pref.layout.mine", keys)
        conn.close()


class RetentionTest(unittest.TestCase):
    """Raw content past its days deleted, the records kept; recent content untouched; the setting checked."""

    def test_purge_old_raw_content_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = db.connect(Path(tmp) / "lucidia.sqlite")
            rows = [("old-call", "llm", "2026-10-01T10:00:00+00:00", "flow-old"), ("new-call", "llm", "2026-11-13T10:00:00+00:00", "flow-new"),
                    ("old-ev", "harness", "2026-10-01T10:00:00+00:00", "claude_code:entry-old#0"),
                    ("new-ev", "harness", "2026-11-13T10:00:00+00:00", "claude_code:entry-new#0")]
            for id_, kind, at, ref in rows:
                conn.execute("INSERT INTO events (id, kind, source, started_at, raw_ref, payload) VALUES (?, ?, 'x', ?, ?, '{}')",
                             (id_, kind, at, ref))
            for ref in ("flow-old", "flow-new"):
                conn.execute("INSERT INTO raw_flows (raw_ref, request_headers, response_headers) VALUES (?, '[]', '[]')", (ref,))
            for ref in ("claude_code:entry-old", "claude_code:entry-new"):
                conn.execute("INSERT INTO raw_entries (raw_ref, source, entry) VALUES (?, 'log', x'00')", (ref,))
            conn.commit()
            gone = repository.purge_raw(conn, "2026-10-14T00:00:00+00:00")
            self.assertEqual(gone, {"raw_flows": 1, "raw_entries": 1})
            self.assertEqual([r for (r,) in conn.execute("SELECT raw_ref FROM raw_flows")], ["flow-new"])
            self.assertEqual([r for (r,) in conn.execute("SELECT raw_ref FROM raw_entries")], ["claude_code:entry-new"])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0], 4)  # the records stay
            conn.close()

    def test_setting(self):
        from lucidia.core import services, settings
        defaults = services.SERVICES["collector"].defaults
        self.assertEqual(defaults["keep_days"], 30)
        self.assertEqual(settings.validate("collector", {"keep_days": "7"}, defaults, {})["keep_days"], 7)
        for wrong in (-1, 4000, "a", 1.5, True):
            with self.subTest(value=wrong), self.assertRaises(settings.Invalid):
                settings.validate("collector", {"keep_days": wrong}, defaults, {})
        self.assertIn("--keep-days", services.SERVICES["collector"].command({**defaults}))


def sqlite_set(path: Path, key: str, value: str):
    import sqlite3
    conn = sqlite3.connect(path)
    conn.execute("UPDATE meta SET value = ? WHERE key = ?", (value, key))
    conn.commit()
    return conn


if __name__ == "__main__":
    unittest.main()
