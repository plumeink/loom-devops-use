"""Exercise the UI with an existing Playwright installation, Chrome and a private site.

Set LOOM_PLAYWRIGHT_MODULE to a Node Playwright module path if not on NODE_PATH.
Set LOOM_BROWSER_EXECUTABLE for an installed browser instead of a Playwright binary.
No package or browser is downloaded. The native unit is the same temporary test
adapter used in test_management, with the real loopback API, journal and executor.
"""

import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import threading
import unittest
from unittest.mock import patch

from executor.jobs import drain
from manager.state import Store
from tests import test_management
from web.server import server_at


class Portal(unittest.TestCase):
    def test_browser_publish_and_disconnect(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("requires Node.js")
        script = Path(__file__).with_suffix(".cjs")
        if not os.getenv("LOOM_PLAYWRIGHT_MODULE") and subprocess.run(
            [node, "-e", "require.resolve('playwright')"],
            cwd=script.parent,
            stderr=subprocess.DEVNULL,
        ).returncode:
            self.skipTest("requires existing Playwright or LOOM_PLAYWRIGHT_MODULE")

        trial = test_management.Trial()
        self.addCleanup(trial.doCleanups)
        trial.setUp()
        grants = trial.site["grants"]
        grants["reviewer"] = dict(grants["operator"], approvals=[])
        secrets_env = {}
        credentials = {}
        for name, grant in grants.items():
            key = "PORTAL_TEST_" + name.upper()
            grant["token_env"] = key
            secrets_env[key] = credentials[name] = secrets.token_hex(24)
        trial.write()
        trial.start()
        original = set(trial.db.all("operation"))
        server = server_at(trial.db, 0)
        stop = threading.Event()
        errors = []

        def executor():
            worker = Store(trial.db.path)
            try:
                while not stop.is_set():
                    if server.signal.wait(0.25):
                        server.signal.clear()
                        drain(worker)
            except Exception as exc:
                errors.append(exc)
            finally:
                worker.close()

        listener = threading.Thread(target=server.serve_forever, daemon=True)
        runner = threading.Thread(target=executor, daemon=True)
        env = dict(os.environ)
        env.pop("LOOM_DEVOPS_DATABASE_URL", None)
        config = {
            "origin": "http://127.0.0.1:" + str(server.server_port),
            "credentials": credentials,
            "deployment": trial.target["deployment"],
        }
        with patch.dict(os.environ, secrets_env):
            listener.start()
            runner.start()
            try:
                result = subprocess.run(
                    [node, str(script)],
                    env=env,
                    cwd=script.parent,
                    input=json.dumps(config),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=90,
                )
            finally:
                server.shutdown()
                server.server_close()
                stop.set()
                server.signal.set()
                listener.join(5)
                runner.join(10)
        self.assertFalse(runner.is_alive())
        self.assertFalse(errors, errors)
        self.assertEqual(result.returncode, 0, result.stderr)
        operations = trial.db.all("operation")
        added = set(operations) - original
        self.assertEqual(len(added), 1)
        job = operations[added.pop()]
        self.assertEqual(job["actor"], "operator")
        self.assertEqual(job["action"], "publish")
        self.assertEqual(job["status"], "succeeded")
        self.assertEqual(job["operation_id"], result.stdout.strip())
        self.assertEqual(trial.ask("status", {"target": trial.target})["version"], "two")


if __name__ == "__main__":
    unittest.main()
