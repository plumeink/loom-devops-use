"""check_updates per-component contract: read-only, no Docker or daemon."""

import json
import tempfile
import unittest
from pathlib import Path

from manager.api import call
from manager.updates import candidate_units, revision_digest
from sdk.contract import Refusal

APP = "a" * 64
OTHER = "b" * 64
IMAGE = "sha256:" + "c" * 64
OTHER_IMAGE = "sha256:" + "d" * 64
PROJECT = "demo"
SOURCE = "source"


class FakeDB:
    def __init__(self, site, deployment, release, projects, pending=None, monitor=None):
        self.path = Path(".")
        self._site = site
        self._pending = pending or {}
        self.deployment = deployment
        self.release = release
        self.projects = projects
        self._pending = pending or {}
        self.monitor = monitor or {}

    def site(self):
        return self._site

    def get(self, kind, key, must=True):
        if kind == "deployment":
            return dict(self.deployment, deployment=key)
        if kind == "project":
            return self.projects[key]
        if kind == "release":
            return self.release
        if kind == "monitor":
            return self.monitor
        raise AssertionError(kind)

    def all(self, kind):
        assert kind == "deployment"
        return {self.deployment["deployment"]: dict(self.deployment)}

    def pending(self):
        return dict(self._pending)

    def atomic(self):
        import contextlib

        return contextlib.nullcontext()


class ComponentUpdates(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.candidate_root = self.root / "candidate"
        self.current_root = self.root / "current"
        self.current_root.mkdir()
        self.candidate_root.mkdir()
        (self.current_root / "app.json").write_text(json.dumps(
            {"version": 1, "artifacts": {"app": {"kind": "oiapp", "version": APP}},
             "units": {"server": {"provider": "oic", "artifact": "app"}}}))
        (self.candidate_root / "app.json").write_text(json.dumps(
            {"version": 1, "artifacts": {"app": {"kind": "oiapp", "version": OTHER}},
             "units": {"server": {"provider": "oic", "artifact": "app"}}}))
        self.deployment = dict(
            project=PROJECT, deployment="dep-1", state="running",
            release_id="rel-1", version="r1", environment="team", name="primary",
        )
        self.release = {
            "project": PROJECT,
            "spec": {
                "sequence": ["server"],
                "document": {
                    "artifacts": {
                        "app": {"kind": "oiapp", "source": "offline", "package": "app", "version": APP}
                    },
                    "units": {"server": {"provider": "oic", "artifact": "app"}},
                },
            },
        }
        self.units = {PROJECT: dict(project=PROJECT, source=SOURCE, manifest="app.json")}
        self.site = {
            "version": 1,
            "grants": {
                "operator": {
                    "actions": ["check_updates"],
                    "projects": [PROJECT],
                    "environments": ["team"],
                    "deployments": ["*"],
                    "audit": ["*"],
                }
            },
            "sources": {
                SOURCE: {
                    "project": PROJECT,
                    "current": "r2",
                    "revisions": {
                        "r1": {"digest": APP, "path": str(self.current_root)},
                        "r2": {"digest": OTHER, "path": str(self.candidate_root)},
                    },
                }
            },
            "environments": {
                "team": {
                    "slots": {
                        "primary": {
                            "project": PROJECT,
                            "units": {"server": {"releases": {APP: str(self.current_root / "app.json")}}},
                        }
                    }
                }
            },
        }
        self.db = FakeDB(self.site, self.deployment, self.release, self.units)

    def ask(self, component=None, site=None, pending=None, monitor=None):
        db = FakeDB(
            site or self.site, self.deployment, self.release, self.units,
            pending=pending, monitor=monitor,
        )
        args = dict(deployment="dep-1")
        if component is not None:
            args["component"] = component
        return call(db, "operator", "check_updates", args)

    def test_revision_digest_comes_from_the_site_registry_only(self):
        self.assertEqual(revision_digest(self.site, self.units[PROJECT], "r2"), OTHER)
        self.assertIsNone(revision_digest(self.site, self.units[PROJECT], "missing"))
        self.assertIsNone(revision_digest({}, None, "r2"))

    def test_candidate_units_resolve_the_manifest_without_executing_anything(self):
        resolved = candidate_units(self.site, self.units[PROJECT], "r2")
        self.assertEqual(resolved["server"]["kind"], "oiapp")
        self.assertEqual(resolved["server"]["digest"], OTHER)
        self.assertIsNone(candidate_units(self.site, self.units[PROJECT], "missing"))
        self.site["sources"][SOURCE]["revisions"]["r2"]["path"] = str(self.root / "gone")
        self.assertIsNone(candidate_units(self.site, self.units[PROJECT], "r2"))

    def test_compose_candidate_uses_the_pinned_image_of_each_service(self):
        (self.candidate_root / "rollout.json").write_text(json.dumps({
            "project": "demo-rollout",
            "steps": [{"service": "web", "image": IMAGE}, {"service": "api", "image": OTHER_IMAGE}],
        }))
        self.release["spec"] = {"compose": {"steps": [
            {"service": "web", "image": IMAGE}, {"service": "api", "image": OTHER_IMAGE}]}}
        self.release["artifacts"] = {"web": IMAGE, "api": OTHER_IMAGE}
        resolved = candidate_units(self.site, self.units[PROJECT], "r2")
        self.assertEqual(resolved["web"]["kind"], "compose")
        self.assertEqual(resolved["api"]["digest"], OTHER_IMAGE)

    def test_rows_follow_managed_units_and_keep_the_project_shape(self):
        answer = self.ask()
        self.assertEqual(answer["current"], "r1")
        self.assertEqual(answer["candidate"], "r2")
        self.assertEqual(answer["source"], SOURCE)
        self.assertTrue(answer["change"])
        self.assertEqual([row["component"] for row in answer["components"]], ["server"])
        row = answer["components"][0]
        self.assertEqual(row["kind"], "oiapp")
        self.assertEqual(row["digest"], APP)
        self.assertEqual(row["candidate"], OTHER)
        self.assertTrue(row["change"])
        self.assertIn("candidate_not_approved_for_unit", {c["code"] for c in row["conditions"]})
        self.assertFalse(row["stable"])

    def test_compose_rows_compare_images_not_revision_digests(self):
        (self.candidate_root / "rollout.json").write_text(json.dumps({
            "project": "demo-rollout",
            "steps": [{"service": "web", "image": OTHER_IMAGE}],
        }))
        self.release["spec"] = {"compose": {"steps": [{"service": "web", "image": IMAGE}]}}
        self.release["artifacts"] = {"web": IMAGE}
        answer = self.ask()
        row = answer["components"][0]
        self.assertEqual(row["kind"], "compose")
        self.assertEqual(row["digest"], IMAGE)
        self.assertEqual(row["candidate"], OTHER_IMAGE)
        self.assertTrue(row["change"])
        self.assertNotIn("candidate_image_unresolved", {c["code"] for c in row["conditions"]})
        self.assertIn("candidate_not_approved_for_unit", {c["code"] for c in row["conditions"]})
        self.assertFalse(row["stable"])

    def test_candidate_equal_to_current_is_stable(self):
        self.site["sources"][SOURCE]["current"] = "r1"
        answer = self.ask()
        self.assertFalse(answer["change"])
        row = answer["components"][0]
        self.assertFalse(row["change"])
        self.assertIn("candidate_matches_current", {c["code"] for c in row["conditions"]})
        self.assertTrue(row["stable"])

    def test_component_filter_and_unknown_component(self):
        answer = self.ask(component="server")
        self.assertEqual(answer["component"], "server")
        self.assertNotIn("components", answer)
        with self.assertRaises(Refusal) as caught:
            self.ask(component="desktop")
        self.assertEqual(caught.exception.code, "unknown_component")

    def test_adopt_only_slot_blocks_the_component(self):
        self.site["environments"]["team"]["slots"]["primary"]["adopt_only"] = True
        row = self.ask()["components"][0]
        self.assertIn("slot_adopt_only", {c["code"] for c in row["conditions"]})
        self.assertFalse(row["stable"])

    def test_pending_operations_block_every_component(self):
        row = self.ask(pending={"op-1": {"deployment": "dep-1"}})["components"][0]
        self.assertIn("deployment_busy", {c["code"] for c in row["conditions"]})
        self.assertFalse(row["stable"])

    def test_quarantined_candidate_is_reported_not_retried(self):
        row = self.ask(monitor={"revision": "rel-x", "quarantine": ["r2"]})["components"][0]
        self.assertIn("candidate_quarantined", {c["code"] for c in row["conditions"]})

    def test_missing_candidate_revision_is_explicit(self):
        self.site["sources"][SOURCE]["current"] = "missing"
        answer = self.ask()
        self.assertEqual(answer["candidate"], "missing")
        self.assertTrue(answer["change"])
        row = answer["components"][0]
        self.assertFalse(row["change"])
        self.assertIn("candidate_revision_missing", {c["code"] for c in row["conditions"]})
        self.assertIsNone(row["candidate"])
        self.assertFalse(row["stable"])

    def test_unreadable_candidate_reports_a_condition_instead_of_failing(self):
        self.site["sources"][SOURCE]["revisions"]["r2"]["path"] = str(self.root / "gone")
        row = self.ask()["components"][0]
        self.assertIn("candidate_unavailable", {c["code"] for c in row["conditions"]})

    def test_unknown_component_name_never_leaks_paths(self):
        rendered = json.dumps(self.ask())
        self.assertNotIn(str(self.root), rendered)


if __name__ == "__main__":
    unittest.main()
