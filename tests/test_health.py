"""The loopback health endpoint must prove state access and executor liveness."""

import json
import threading
import unittest
import urllib.error
import urllib.request

import psycopg

from web.server import server_at


class Connection:
    def __init__(self, store):
        self.store = store

    def base_site(self):
        self.store.probes += 1
        if self.store.options.get("corrupt"):
            raise ValueError("invalid site")
        return {"version": 1}

    def pending(self):
        return [{}] * self.store.options.get("pending", 0)

    def close(self):
        pass


class Store:
    def __init__(self, **options):
        self.options = options
        self.probes = 0

    def reopen(self):
        if self.options.get("down"):
            raise psycopg.OperationalError("connection refused")
        return Connection(self)


class Health(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.server = server_at(self.store, 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://127.0.0.1:%d" % self.server.server_port

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=5) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.headers, error.read()

    def body(self, path):
        status, _, payload = self.get(path)
        return status, json.loads(payload)

    def test_readable_state_without_executor(self):
        self.server.reopen = Store(pending=2).reopen
        status, body = self.body("/health")
        self.assertEqual((status, body["status"], body["worker"]), (200, "ok", "none"))
        self.assertEqual(body["pending"], 2)
        self.assertEqual(body["release"], self.server.release)

    def test_stopped_executor_is_degraded(self):
        worker = threading.Thread(target=lambda: None)
        worker.start()
        worker.join()
        self.server.worker = worker
        status, body = self.body("/health")
        self.assertEqual((status, body["status"], body["worker"]), (503, "degraded", "stopped"))

    def test_live_executor_is_ok(self):
        self.server.worker = threading.current_thread()
        status, body = self.body("/health")
        self.assertEqual((status, body["worker"]), (200, "alive"))

    def test_database_unavailable(self):
        self.server.reopen = Store(down=True).reopen
        status, body = self.body("/health")
        self.assertEqual((status, body["status"]), (503, "database_unavailable"))

    def test_unreadable_state(self):
        self.server.reopen = Store(corrupt=True).reopen
        status, body = self.body("/health")
        self.assertEqual((status, body["status"]), (503, "state_unreadable"))

    def test_failed_probe_releases_the_slot(self):
        self.server.reopen = Store(down=True).reopen
        for _ in range(6):
            self.body("/health")
        self.assertTrue(self.server.connections.acquire(blocking=False))
        self.server.connections.release()

    def test_other_paths_are_unchanged(self):
        status, headers, _ = self.get("/")
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/html"))
        self.assertEqual(self.body("/healthz")[0], 404)


if __name__ == "__main__":
    unittest.main()
