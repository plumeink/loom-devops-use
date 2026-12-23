"""Offline conversion and fail-closed behaviour on a disposable PostgreSQL DB."""

from contextlib import closing
import os
from pathlib import Path
from shutil import copyfile
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from manager.import_sqlite import import_journal
from manager.state import DATABASE_ENV, Store
from sdk.contract import Refusal, compact


class ImportJournal(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "manager.sqlite"
        (self.root / "site.json").write_text('{"version":1}', encoding="utf-8")
        with closing(sqlite3.connect(self.source)) as old, old:
            old.execute("CREATE TABLE docs(kind TEXT,id TEXT,data TEXT,PRIMARY KEY(kind,id))")
            old.executemany("INSERT INTO docs VALUES (?,?,?)", [
                ("operation", "z", compact(dict(status="running", check="回滚"))),
                ("operation", "a", compact(dict(status="succeeded"))),
                ("operation", "b", compact(dict(status="unknown"))),
                ("release", "v1", compact(dict(value=1e28))),
            ])

    def test_explicit_import_preserves_order_and_prior_state(self):
        original = self.source.read_bytes()
        with self.assertRaisesRegex(Refusal, "migration_required"):
            Store(self.root)
        self.assertEqual(import_journal(self.root)["imported"], 4)
        self.assertEqual(original, self.source.read_bytes())
        with self.assertRaisesRegex(Refusal, "site_already_initialized"):
            import_journal(self.root)
        self.source.unlink()
        with closing(Store(self.root)) as db:
            self.assertEqual(list(db.all("operation")), ["b", "a", "z"])
            self.assertEqual(list(db.pending()), ["b", "z"])
            self.assertEqual(db.get("operation", "z")["check"], "回滚")
            self.assertEqual(compact(db.get("release", "v1")), compact(dict(value=1e28)))
            db.put("operation", "z", dict(status="failed"))
            self.assertEqual(list(db.pending()), ["b"])
        self.assertFalse(self.source.exists())

    def test_failed_conversion_never_activates_partial_data(self):
        with closing(sqlite3.connect(self.source)) as old, old:
            old.execute("INSERT INTO docs VALUES ('backup','x','broken-json')")
        with self.assertRaisesRegex(Refusal, "invalid_journal"):
            import_journal(self.root)
        self.assertFalse((self.root / "site.id").exists())
        with closing(sqlite3.connect(self.source)) as old, old:
            old.execute("UPDATE docs SET data='{}' WHERE id='x'")
        self.assertEqual(import_journal(self.root)["imported"], 5)

    def test_no_fallback_or_silent_rebinding(self):
        with patch.dict(os.environ, {DATABASE_ENV: ""}):
            with self.assertRaisesRegex(Refusal, "database_url_required"):
                Store(self.root / "new")
        self.source.unlink()
        with self.assertRaisesRegex(Refusal, "site_identity_missing"):
            Store(self.root)
        with closing(Store(self.root / "new")) as db:
            (db.path / "site.id").write_text("0" * 32, encoding="ascii")
            with self.assertRaisesRegex(Refusal, "site_identity_changed"):
                db.reopen()
            with self.assertRaisesRegex(Refusal, "site_not_registered"):
                Store(db.path)

    def test_site_lock_also_applies_to_another_directory(self):
        import_journal(self.root)
        other = self.root / "copy"
        other.mkdir()
        copyfile(self.root / "site.id", other / "site.id")
        with closing(Store(self.root)) as db, closing(Store(other)) as peer:
            with db.leader():
                with self.assertRaisesRegex(Refusal, "executor_busy"):
                    with peer.leader():
                        self.fail("site has two writers")
                self.assertFalse(db.in_transaction)
            with peer.leader():
                self.assertFalse(peer.in_transaction)
