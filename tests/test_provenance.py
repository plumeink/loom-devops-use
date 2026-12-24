import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from manager.provenance import annotate, validate
from sdk.contract import Refusal

OIS = "sha256:" + "1" * 64
APP = "a" * 64
PROJECT = "polaris-a-ra"


class FakeDB:
    def __init__(self, root, site, deployments, releases, pending=None):
        self.path = root
        self.deployments = deployments
        self.releases = releases
        self.pending_ops = pending or {}
        (root / "site.json").write_text(json.dumps(site), encoding="utf8")

    def base_site(self):
        return json.loads((self.path / "site.json").read_text(encoding="utf8"))

    def all(self, kind):
        assert kind == "deployment"
        return copy.deepcopy(self.deployments)

    def get(self, kind, key, must=True):
        assert kind == "release"
        return copy.deepcopy(self.releases[key])

    def pending(self):
        return dict(self.pending_ops)


class Annotate(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.site = dict(
            version=1,
            sources={"site-source": dict(project=PROJECT, format="compose")},
            environments={},
            grants={},
        )
        self.dep = dict(project=PROJECT, deployment="dep-1", state="running", release_id="rel-1")
        self.release = dict(
            project=PROJECT,
            artifacts={"ois": OIS},
            spec=dict(document=dict(artifacts={"app": dict(kind="oiapp", version=APP)})),
        )
        self.db = FakeDB(
            self.root, self.site, {"dep-1": self.dep}, {"rel-1": self.release}
        )

    def records(self):
        return {
            "ois": dict(
                digest=OIS,
                repository="https://github.com/wyw-ai/loom-remote-agent",
                commit="c" * 40,
                version="606d175",
            ),
            "app": dict(
                digest=APP,
                repository="https://github.com/wyw-ai/loom-oi",
                commit="d" * 40,
            ),
        }

    def test_binds_current_artifacts_and_persists_to_site(self):
        result = annotate(self.db, PROJECT, self.records())
        self.assertEqual(result["project"], PROJECT)
        self.assertEqual([r["unit"] for r in result["annotated"]], ["ois", "app"])
        site = self.db.base_site()
        bound = site["sources"]["site-source"]["provenance"]
        self.assertEqual(bound[OIS]["release_id"], "rel-1")
        self.assertEqual(bound[OIS]["repository"], "https://github.com/wyw-ai/loom-remote-agent")
        self.assertEqual(bound[OIS]["version"], "606d175")
        self.assertEqual(bound[APP]["commit"], "d" * 40)
        self.assertEqual(json.loads((self.root / "site.json").read_text(encoding="utf8")), site)

    def test_rejects_artifact_outside_the_current_release(self):
        records = {
            "ois": dict(digest="sha256:" + "9" * 64, repository="https://github.com/a/b")
        }
        with self.assertRaisesRegex(Refusal, "artifact_not_current"):
            annotate(self.db, PROJECT, records)
        self.assertNotIn("provenance", self.db.base_site()["sources"]["site-source"])

    def test_ignores_stopped_deployments(self):
        self.db.deployments["dep-1"]["state"] = "stopped"
        with self.assertRaisesRegex(Refusal, "not_running"):
            annotate(self.db, PROJECT, self.records())

    def test_rejects_malformed_records(self):
        bad = [
            {"ois": dict(digest="nothex", repository="https://github.com/a/b")},
            {"ois": dict(digest=OIS, repository="https://evil.example/a/b.git")},
            {"ois": dict(digest=OIS, repository="https://github.com/a/b", commit="master")},
            {"ois": dict(digest=OIS, repository="https://github.com/a/b", extra=1)},
            {"ois": dict(digest=OIS, repository="https://github.com/a/b", version="v1\n")},
        ]
        for records in bad:
            with self.subTest(records=records), self.assertRaises(Refusal):
                annotate(self.db, PROJECT, records)
        self.assertNotIn("provenance", self.db.base_site()["sources"]["site-source"])

    def test_rebinding_is_idempotent_but_conflicts_and_pending_work_refuse(self):
        annotate(self.db, PROJECT, {"ois": self.records()["ois"]})
        annotate(self.db, PROJECT, {"ois": self.records()["ois"]})
        changed = dict(self.records()["ois"], commit="e" * 40)
        with self.assertRaisesRegex(Refusal, "provenance_conflict"):
            annotate(self.db, PROJECT, {"ois": changed})
        with self.assertRaisesRegex(Refusal, "provenance_conflict"):
            annotate(self.db, PROJECT, {"other": self.records()["ois"]})
        self.db.pending_ops = {"op": dict(status="running", project=PROJECT)}
        with self.assertRaisesRegex(Refusal, "pending_operations"):
            annotate(self.db, PROJECT, {"app": self.records()["app"]})
        self.assertNotIn(APP, self.db.base_site()["sources"]["site-source"]["provenance"])

    def test_upgrades_partial_to_verified_with_the_same_artifact_identity(self):
        partial = dict(digest=OIS, repository="https://github.com/wyw-ai/loom-remote-agent",
                       version="606d175", source_path="/srv/ops/source", note="image only")
        annotate(self.db, PROJECT, {"ois": partial})
        verified = dict(partial,
                        commit="c" * 40,
                        note="binary self-report matches release tag")
        annotate(self.db, PROJECT, {"ois": verified})
        bound = self.db.base_site()["sources"]["site-source"]["provenance"][OIS]
        self.assertEqual(bound["commit"], "c" * 40)
        self.assertEqual(bound["version"], "606d175")

    def test_github_verification_fails_closed_on_mismatch(self):
        response = mock.MagicMock(status=200)
        response.read.return_value = json.dumps(dict(sha="f" * 40)).encode()
        response.__enter__.return_value = response
        opener = mock.MagicMock()
        opener.open.return_value = response
        with mock.patch(
            "manager.provenance.urllib.request.build_opener", return_value=opener
        ):
            with self.assertRaisesRegex(Refusal, "github_revision_changed"):
                annotate(self.db, PROJECT, self.records(), verify=True)
        self.assertNotIn("provenance", self.db.base_site()["sources"]["site-source"])

    def test_github_verification_accepts_the_registered_commit(self):
        response = mock.MagicMock(status=200)
        response.read.return_value = json.dumps(dict(sha="c" * 40)).encode()
        response.__enter__.return_value = response
        opener = mock.MagicMock()
        opener.open.return_value = response
        with mock.patch(
            "manager.provenance.urllib.request.build_opener", return_value=opener
        ):
            result = annotate(self.db, PROJECT, {"ois": self.records()["ois"]}, verify=True)
        self.assertEqual(result["annotated"][0]["commit"], "c" * 40)
        self.assertEqual(
            self.db.base_site()["sources"]["site-source"]["provenance"][OIS]["commit"], "c" * 40
        )

    def test_accepts_remote_posix_paths_on_windows(self):
        record = validate(dict(
            digest=APP,
            repository="https://github.com/wyw-ai/loom-oi",
            source_path="/opt/loom/code-mode/app.yaml",
        ))
        self.assertEqual(record["source_path"], "/opt/loom/code-mode/app.yaml")


if __name__ == "__main__":
    unittest.main()
