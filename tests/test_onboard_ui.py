"""Exercise the rendered console with a local Playwright installation and no site."""

import os
from pathlib import Path
import shutil
import subprocess
import unittest

from web.page import render


class OnboardUI(unittest.TestCase):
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

    def test_github_publish_on_mobile(self):
        self.run_browser("github")

    def test_create_and_edit_environment(self):
        self.run_browser("environment")
