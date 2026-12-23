"""The console is served as one document, including in an extracted release."""

from base64 import b64decode
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import release
from web import page


class ConsolePage(unittest.TestCase):
    def test_release_inlines_assets_and_license(self):
        with TemporaryDirectory() as work:
            dest = Path(work) / "release"
            release.build(dest)
            with ZipFile(dest / "manager.zip") as package:
                self.assertIn("web/page.py", package.namelist())
                package.extractall(work)
            with patch.object(page, "ROOT", Path(work) / "web"):
                html = page.render()
        self.assertEqual(html, page.render())
        for name in ("symbols.svg", "app.js", "fonts/inter-OFL.txt"):
            self.assertIn((page.ROOT / name).read_text(encoding="utf-8"), html)
        data = re.search(r"data:font/woff2;base64,([a-zA-Z0-9+/=]+)", html)
        self.assertIsNotNone(data)
        self.assertEqual(
            b64decode(data[1], validate=True),
            (page.ROOT / "fonts/inter.woff2").read_bytes(),
        )
        self.assertNotIn("INTER_LATIN_BASE64", html)

    def test_line_endings_only_change_in_text_files(self):
        with TemporaryDirectory() as work, patch.object(release, "ROOT", Path(work).resolve()):
            payload = b"abc\r\ndef"
            names = ["demo.woff2", "demo.css"]
            for name in names:
                (release.ROOT / name).write_bytes(payload)
            dest = release.ROOT / "example.zip"
            release.archive(names, dest)
            with ZipFile(dest) as package:
                self.assertEqual(package.read("demo.woff2"), payload)
                self.assertEqual(package.read("demo.css"), b"abc\ndef")
