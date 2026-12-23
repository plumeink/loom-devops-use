"""Exercise service discovery in the rendered console without a running site."""

import os
from pathlib import Path
import shutil
import subprocess
import unittest

from web.page import render


class OfficialUI(unittest.TestCase):
    def run_browser(self, scenario):
        node = shutil.which("node")
        script = Path(__file__).with_suffix(".cjs")
        module = os.getenv("LOOM_PLAYWRIGHT_MODULE", "playwright")
        if not node or subprocess.run(
            [node, "-e", "require.resolve(process.argv[1])", module],
            cwd=script.parent,
            stderr=subprocess.DEVNULL,
        ).returncode:
            self.skipTest("requires installed Playwright or LOOM_PLAYWRIGHT_MODULE")
        env = dict(os.environ)
        env.pop("LOOM_DEVOPS_DATABASE_URL", None)
        result = subprocess.run(
            [node, str(script), scenario],
            cwd=script.parent,
            env=env,
            input=render(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_search_and_launch_on_mobile(self):
        self.run_browser("launch")

    def test_registry_launch_with_registration(self):
        self.run_browser("registry")

    def test_chat_launch_for_existing_project_on_mobile(self):
        self.run_browser("chat")

    def test_mismatched_slot_and_failed_service_verification(self):
        self.run_browser("failed")

    def test_site_links_are_scoped_and_read_only(self):
        self.run_browser("links")

    def test_running_and_stopped_services(self):
        self.run_browser("existing")

    def test_unconfigured_and_unauthorized_services(self):
        self.run_browser("restricted")
