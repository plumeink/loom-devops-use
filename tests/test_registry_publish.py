"""Exercise the Registry receiver without needing GitHub, a server, or site credentials."""
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'catalog'))
try:
    import ingest
    import publish
finally:
    sys.path.pop(0)


class RegistryReceiverTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.dest = Path(root.name) / "store"
        self.spool = Path(root.name) / "incoming"
        self.dest.mkdir()
        self.spool.mkdir()
        self.rule = dict(repository="example/a", id=1001, visibility="private",
                         app=["tool"], channels=["lab"], platforms={"tool": ["linux"]})
        self.policy = dict(repositories={"a": self.rule}, publisher="lab",
                           workflow="example/ops/.github/workflows/registry-build.yml@refs/heads/main",
                           directory=str(self.dest), spool=str(self.spool))
        self.claims = dict(repository="example/a", repository_id="1001",
                           repository_visibility="private", sha="2" * 40,
                           event_name="push", ref="refs/heads/main", runner_environment="github-hosted",
                           workflow_ref="example/a/.github/workflows/registry.yml@refs/heads/main",
                           job_workflow_ref=self.policy["workflow"])
        self.entry = dict(repo="a", kind="app", commit=self.claims["sha"],
                          path="lab/app/tool/2026.1224.1/linux-amd64.zip",
                          manifest=dict(name="tool", version="2026.1224.1", publisher="lab",
                                        platform="linux", arch="amd64"))
        self.archive("app.yaml")

    def archive(self, name):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(name, "name: tool")
        self.data = buf.getvalue()
        self.size = len(self.data)
        self.entry.update(sha256=hashlib.sha256(self.data).hexdigest(), size_bytes=self.size)

    def send(self, op, offset=0, data=b""):
        return ingest.receive(self.policy, dict(entry=self.entry, operation=op, offset=offset), data)

    def test_github_source_and_publisher_scope(self):
        ingest.authorize(self.policy, self.entry, self.claims)
        for key in self.claims:
            with self.subTest(key=key), self.assertRaises(PermissionError):
                ingest.authorize(self.policy, self.entry, {**self.claims, key: "unrelated"})
        self.rule["channels"] = ["*"]
        with self.assertRaises(PermissionError):
            ingest.authorize(self.policy, self.entry, self.claims)

    def test_name_platform_and_archive_path_are_bound_to_policy(self):
        for field, value in [("name", "other"), ("platform", "windows"), ("publisher", "alt")]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                publish.checked({**self.entry, "manifest": {**self.entry["manifest"], field: value}}, self.policy)
        with self.assertRaises(ValueError):
            publish.checked({**self.entry, "path": "other.zip"}, self.policy)

    def test_retries_and_incomplete_upload(self):
        self.assertEqual(self.send("begin"), 0)
        for _ in range(2):
            self.assertEqual(self.send("append", 0, self.data[:11]), 11)
        self.assertEqual(self.send("begin"), 11)
        with self.assertRaises(ValueError):
            self.send("append", 0, b"different")
        with self.assertRaises(ValueError):
            self.send("publish", self.size)
        self.assertEqual(self.send("append", 11, self.data[11:]), self.size)
        self.assertFalse((self.dest / "access.json").exists())

    def test_archive_contents_are_checked_before_submission(self):
        path = self.spool / "test.zip"
        for name in ["app.yaml", "../app.yaml", "other"]:
            with self.subTest(name=name):
                self.archive(name)
                path.write_bytes(self.data if name != "app.yaml" else b"x" * self.size)
                with self.assertRaises(ValueError):
                    publish.verify(path, self.entry)

    @unittest.skipUnless(os.name == "posix", "site uses Linux file locks")
    @patch.object(publish, "submit")
    def test_failed_submission_can_resume_without_exposing_package(self, submit):
        submit.side_effect = [OSError("offline"), None, None]
        self.send("append", 0, self.data)
        with self.assertRaises(OSError):
            self.send("publish", self.size)
        acl = self.dest / "access.json"
        self.assertFalse(acl.exists())
        for _ in range(2):
            self.assertEqual(self.send("begin"), self.size)
            self.assertEqual(self.send("publish", self.size), self.size)
        self.assertEqual(json.loads(acl.read_text()), {self.entry["sha256"]: ["lab"]})
        self.assertEqual(len(list(self.dest.glob("*.zip"))), 1)
        self.rule["channels"] = ["another"]
        with self.assertRaises(ValueError):
            self.send("publish", self.size)
        self.assertEqual(submit.call_count, 3)
