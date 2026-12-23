"""Real PostgreSQL connections, isolated by per-test site directories."""

import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from manager.api import call
from manager.state import Store
from sdk.contract import Refusal


class PostgresStore(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = Store(self.root / "one")
        self.addCleanup(self.db.close)
        self.peer = self.db.reopen()
        self.addCleanup(self.peer.close)

    def race(self, action):
        ready = Barrier(2, timeout=10)

        def run(store):
            ready.wait()
            return action(store)

        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(run, (self.db, self.peer)))

    def test_concurrent_first_use_cannot_publish_a_second_site(self):
        root = self.root / "initializing"
        root.mkdir()
        # The local guard serializes the commit and the publication of site.id.
        create = Store._create

        def initialize(store, marker, records):
            with self.assertRaisesRegex(Refusal, "^executor_busy$"):
                Store(root)
            create(store, marker, records)

        with patch.object(Store, "_create", initialize):
            db = Store(root)
            self.addCleanup(db.close)
        peer = Store(root)
        self.addCleanup(peer.close)
        self.assertEqual(peer.site_id, db.site_id)

    def test_site_isolation_and_reopen(self):
        other = Store(self.root / "two")
        self.addCleanup(other.close)
        self.assertNotEqual(
            (self.db.path / "site.id").read_bytes(), (other.path / "site.id").read_bytes()
        )
        self.assertIsNot(self.db.db, self.peer.db)
        self.assertTrue(self.db.db.autocommit)
        self.db.put("project", "p", {"v": 1})
        self.assertEqual(self.peer.get("project", "p"), {"v": 1})
        self.assertEqual(other.all("project"), {})
        other.put("project", "p", {"v": 2})
        self.assertEqual(self.db.all("project"), {"p": {"v": 1}})
        with self.db.leader(), other.leader():
            self.assertEqual(other.get("project", "p"), {"v": 2})

    def test_executor_lock_released_by_disconnect(self):
        with self.db.leader():
            with self.assertRaisesRegex(Refusal, "^executor_busy$"):
                with self.peer.leader():
                    self.fail("two executors claimed one site")
            self.db.close()
        # The server releases session locks when it observes the disconnect.
        deadline = time.monotonic() + 3
        while True:
            try:
                with self.peer.leader():
                    return
            except Refusal as exc:
                if exc.code != "executor_busy" or time.monotonic() >= deadline:
                    raise
                time.sleep(0.02)

    def test_rollback_and_insertion_order(self):
        for key in ("z", "a", "b"):
            self.db.put("operation", key, {"v": 1})
        self.db.put("operation", "z", {"v": 2})
        with self.assertRaisesRegex(RuntimeError, "abort"):
            with self.db.atomic():
                self.db.put("operation", "z", {"v": 3})
                self.db.put("operation", "x", {"v": 1})
                raise RuntimeError("abort")
        self.assertEqual(list(self.peer.all("operation")), ["b", "a", "z"])
        self.assertEqual(self.db.get("operation", "z"), {"v": 2})

    def test_atomic_increment(self):
        self.db.put("monitor", "counter", {"n": 0})

        def increment(store):
            for _ in range(5):
                with store.atomic():
                    value = store.get("monitor", "counter")["n"]
                    time.sleep(0.01)
                    store.put("monitor", "counter", {"n": value + 1})

        self.race(increment)
        self.assertEqual(self.db.get("monitor", "counter"), {"n": 10})

    def submit(self, same_request):
        (self.db.path / "site.json").write_text(
            '{"version":1,"sources":{},"environments":{},"grants":{}}', encoding="utf8"
        )
        self.db.put(
            "deployment",
            "dep",
            dict(deployment="dep", state="running", project="demo", environment="test"),
        )

        def probe(store):
            request = "first" if same_request or store is self.db else "second"
            try:
                return call(
                    store, "@local", "healthcheck", {"deployment": "dep"}, request
                )
            except Refusal as exc:
                return {"status": exc.code}

        replies = self.race(probe)
        self.assertEqual(len(self.db.all("operation")), 1)
        self.assertEqual(len(self.db.all("plan")), 1)
        return replies

    def test_duplicate_request_returns_one_operation(self):
        first, second = self.submit(same_request=True)
        self.assertEqual(first["status"], "queued")
        self.assertEqual(first["operation_id"], second["operation_id"])

    def test_competing_requests_only_one_claims_deployment(self):
        replies = self.submit(same_request=False)
        self.assertCountEqual([r["status"] for r in replies], ["queued", "busy"])
