"""Check login across Chrome restarts with the same prerequisites as test_portal."""

import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import threading
import unittest
from unittest.mock import patch

from tests import test_management
from web.server import server_at


class BrowserLogin(unittest.TestCase):
    def test_remember_resume_and_logout(self):
        node = shutil.which("node")
        script = Path(__file__).with_suffix(".cjs")
        module = os.getenv("LOOM_PLAYWRIGHT_MODULE", "playwright")
        if not node or subprocess.run(
            [node, "-e", "require.resolve(process.argv[1])", module],
            cwd=script.parent,
            stderr=subprocess.DEVNULL,
        ).returncode:
            self.skipTest("requires installed Playwright or LOOM_PLAYWRIGHT_MODULE")

        trial = test_management.Trial()
        self.addCleanup(trial.doCleanups)
        trial.setUp()
        trial.start()
        credential = secrets.token_hex(24)
        trial.site["grants"]["readonly"]["token_env"] = "LOGIN_TEST_READONLY"
        trial.write()
        env = dict(os.environ)
        env.pop("LOOM_DEVOPS_DATABASE_URL", None)
        with patch.dict(os.environ, LOGIN_TEST_READONLY=credential):
            with server_at(trial.db, 0) as server:
                listener = threading.Thread(target=server.serve_forever, daemon=True)
                config = {
                    "origin": f"http://127.0.0.1:{server.server_port}",
                    "profile": str(trial.root / "chrome"),
                    "credential": credential,
                }
                listener.start()
                try:
                    result = subprocess.run(
                        [node, str(script)],
                        cwd=script.parent,
                        env=env,
                        input=json.dumps(config),
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        timeout=90,
                    )
                finally:
                    server.shutdown()
                    listener.join(5)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
