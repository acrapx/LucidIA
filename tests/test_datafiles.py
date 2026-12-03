# System › Data (core/datafiles.py, /api/data/backup): every file of the data folder is listed, a database table by
# table with its write-ahead log counted, secrets by name only, and only what is listed as openable can be opened.
import json
import sqlite3
import stat
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException

from lucidia.core import datafiles
from lucidia.dashboard import routes


class DataFolderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        conn = sqlite3.connect(self.dir / "lucidia.sqlite")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, x TEXT)")
        conn.execute("CREATE TABLE raw_flows (id INTEGER PRIMARY KEY, body BLOB)")
        conn.executemany("INSERT INTO events (x) VALUES (?)", [("a",), ("b",), ("c",)])
        conn.execute("INSERT INTO raw_flows (body) VALUES (?)", (b"x" * 5000,))
        conn.commit()
        self.conn = conn  # kept open: its -wal file exists, as under a running proxy
        (self.dir / "secrets.json").write_text(json.dumps({"litellm_api_key": "sk-THE-SECRET-VALUE"}))
        (self.dir / "services.json").write_text("{}")
        (self.dir / "mitmdump.log").write_text("line\n")
        (self.dir / "mitmdump.log.1").write_text("older\n")
        (self.dir / "stray.bin").write_bytes(b"\0" * 10)
        (self.dir / "backups").mkdir()
        (self.dir / "backups" / "a").write_text("12345")
        (self.dir / "backups" / "b").write_text("123")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def entries(self):
        return {e.name: e for e in datafiles.kept(self.dir, keep_days=7)}

    def test_every_file_is_listed_the_side_files_with_their_database(self):
        names = set(self.entries())
        self.assertIn("stray.bin", names)  # a file not known here is listed too
        self.assertTrue(any(n.endswith("-wal") for n in (p.name for p in self.dir.iterdir())))
        self.assertFalse(any(n.endswith(("-wal", "-shm")) for n in names))
        db = self.entries()["lucidia.sqlite"]
        files = [self.dir / "lucidia.sqlite", *(self.dir / f"lucidia.sqlite{s}" for s in ("-wal", "-shm"))]
        self.assertEqual(db.bytes, sum(f.stat().st_size for f in files if f.exists()))

    def test_a_database_table_by_table_with_its_retention(self):
        db = self.entries()["lucidia.sqlite"]
        tables = {t["name"]: t for t in db.tables}
        self.assertEqual(tables["events"]["rows"], 3)
        self.assertEqual(tables["raw_flows"]["rows"], 1)
        self.assertTrue(tables["raw_flows"]["raw"])
        self.assertFalse(tables["events"]["raw"])
        self.assertEqual(db.keep, "raw content 7 d")
        forever = {e.name: e for e in datafiles.kept(self.dir, keep_days=0)}["lucidia.sqlite"]
        self.assertEqual(forever.keep, "kept")  # 0 days: nothing purged
        self.assertEqual(db.actions, ["backup", "purge"])

    def test_secrets_by_name_never_their_value(self):
        e = self.entries()["secrets.json"]
        self.assertEqual(e.keys, ["litellm_api_key"])
        self.assertEqual(e.sensitivity, "credentials")
        self.assertNotIn("sk-THE-SECRET-VALUE", json.dumps(datafiles.inventory(self.dir, 7)))
        self.assertNotIn("open", e.actions)

    def test_a_folder_adds_up_its_files_a_turned_log_is_named(self):
        e = self.entries()
        self.assertEqual((e["backups"].bytes, e["backups"].files), (8, 2))
        self.assertIn("previous", e["mitmdump.log.1"].holds)

    def test_only_what_is_listed_as_openable_opens(self):
        self.assertEqual(datafiles.openable("kept:services.json", self.dir), self.dir / "services.json")
        self.assertEqual(datafiles.openable("kept:backups", self.dir), self.dir / "backups")
        for refused in ("kept:secrets.json", "kept:lucidia.sqlite", "kept:../../etc/passwd", "/etc/passwd", "nothing"):
            self.assertIsNone(datafiles.openable(refused, self.dir), refused)

    def test_backup_is_one_consistent_private_file(self):
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(db_path=self.dir / "lucidia.sqlite")))
        with self.assertRaises(HTTPException) as no_header:
            routes.data_backup(request, None)
        self.assertEqual(no_header.exception.status_code, 403)
        out = routes.data_backup(request, routes.BACKUP_HEADER)
        copy = Path(out["path"])
        self.assertEqual(copy.parent, self.dir / "snapshots")
        self.assertEqual(stat.S_IMODE(copy.stat().st_mode), 0o600)
        with closing(sqlite3.connect(copy)) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM events").fetchone()[0], 3)
            self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0], "ok")


if __name__ == "__main__":
    unittest.main()
