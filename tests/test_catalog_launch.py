"""Official launch uses a private site and the isolated native test adapter."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch

from executor.jobs import drain
from manager import catalog_launch
from sdk.contract import Refusal, compact
from sdk.manifest import snapshot
from tests import test_management


class CatalogLaunch(unittest.TestCase):
    def setUp(self):
        t = self.trial = test_management.Trial()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.db = t.db
        self.grant = t.site["grants"]["operator"]
        self.grant.update(projects=["demo", "sample"], sources=["source", "approved"])
        self.root = t.root / "sample"
        (self.root / "deploy").mkdir(parents=True)
        (self.root / "deploy" / "deployment.yaml").write_text(
            compact(dict(t.doc, project="sample")), encoding="utf8"
        )
        self.source = t.site["sources"]["approved"] = dict(
            project="sample", official="ra", current="stable",
            revisions=dict(stable=dict(path=str(self.root), digest=snapshot(self.root))),
            builder=t.site["sources"]["source"]["builder"],
        )
        self.slots = t.site["environments"]["team"]["slots"]
        self.slots["extra"] = dict(t.slot, project="sample")
        t.write()
        self.choice = dict(service="ra", project="sample", source="approved",
                           revision="stable", environment="team", name="extra")

    def preview(self, **changes):
        return catalog_launch.call(
            self.db, "operator", "preview_official", dict(self.choice, **changes)
        )

    def submit(self, pre, actor="operator", db=None, **changes):
        args = {"plan_ref": pre["plan_ref"], "confirm": True, **changes}
        return catalog_launch.call(db or self.db, actor, "publish_official", args)

    def test_new_registration_preview_concurrent_confirmation_and_execution(self):
        before = set(self.db.all("operation"))
        pre = self.preview()
        self.assertTrue(pre["registration"])
        self.assertEqual((pre["state"], pre["approval"]), ("ready", "approved"))
        self.assertEqual(pre["sequence"], ["server"])
        self.assertEqual(pre["target"]["project"], "sample")
        self.assertNotIn(str(self.root), compact(pre))
        ref = dict(plan_ref=pre["plan_ref"])
        self.assertEqual(self.trial.ask("get_operation", ref)["status"], "not_accepted")
        with self.assertRaisesRegex(Refusal, "denied"):
            self.trial.ask("publish", dict(ref, confirm=True))
        self.assertNotIn("sample", self.db.all("project"))
        self.assertEqual(set(self.db.all("operation")), before)

        with closing(self.db.reopen()) as peer, ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(lambda db: self.submit(pre, db=db), (self.db, peer))
        self.assertEqual(first["operation_id"], second["operation_id"])
        self.assertEqual(set(self.db.all("operation")) - before, {first["operation_id"]})
        self.assertEqual(first["action"], "publish")
        self.assertEqual(self.db.get("project", "sample")["manifest"], "deploy/deployment.yaml")
        drain(self.db)
        final = self.trial.ask("get_operation", ref)
        self.assertEqual(final["status"], "succeeded", final)
        self.assertEqual(self.submit(pre)["operation_id"], final["operation_id"])
        dep = self.db.get("deployment", pre["target"]["deployment"])
        self.assertEqual((dep["state"], dep["version"]), ("running", "stable"))

    def test_registered_source_needs_no_save_permission_and_never_duplicates(self):
        self.trial.site["sources"]["source"]["official"] = "ra"
        self.slots["spare"] = dict(self.trial.slot)
        self.grant["actions"].remove("save_project")
        self.trial.write()
        target = dict(project="demo", source="source", revision="two", name="primary")
        before = self.db.get("project", "demo")
        pre = self.preview(**target)
        self.assertFalse(pre["registration"])
        op = self.submit(pre)
        drain(self.db)
        self.assertEqual(self.db.get("project", "demo"), before)
        self.trial.change("change_runtime", deployment=op["deployment"], intent="stop")
        for name in ("primary", "spare"):
            with self.assertRaisesRegex(Refusal, "deployment_exists"):
                self.preview(**dict(target, name=name))

    def test_only_the_approved_source_version_and_empty_slot(self):
        with self.assertRaisesRegex(Refusal, "unknown_action"):
            self.trial.ask("preview_official", self.choice)
        for change, code in [
            (dict(manifest="other.yaml"), "invalid_fields"),
            (dict(service="other"), "source_denied"),
            (dict(source="source"), "source_denied"),
            (dict(revision="two"), "stale_plan"),
            (dict(name="primary"), "slot_unavailable"),
        ]:
            with self.subTest(change=change), self.assertRaisesRegex(Refusal, code):
                self.preview(**change)
        for item, change, code in [
            (self.source, dict(github=True), "source_denied"),
            (self.source, dict(approve_digest=True), "approval_required"),
            (self.source, dict(retired=["stable"]), "offline_restore_required"),
            (self.slots["extra"], dict(adopt_only=True), "explicit_adoption_required"),
        ]:
            with patch.dict(item, change), self.assertRaisesRegex(Refusal, code):
                self.trial.write()
                self.preview()
        self.trial.site["sources"]["approved"] = dict(self.source, project="demo")
        self.trial.write()
        with self.assertRaisesRegex(Refusal, "project_conflict"):
            self.preview(project="demo", name="primary")

    def test_action_approval_and_resource_scopes(self):
        for key in ("projects", "sources", "environments", "deployments"):
            with patch.dict(self.grant, {key: []}), self.assertRaises(Refusal):
                self.trial.write()
                self.preview()
        for action in ("get_operation", "preflight", "publish", "build", "deploy", "save_project"):
            actions = [a for a in self.grant["actions"] if a != action]
            with patch.dict(self.grant, actions=actions), self.assertRaisesRegex(Refusal, "denied"):
                self.trial.write()
                self.preview()
        for approval in ("save_project", "publish"):
            with patch.dict(self.grant, approvals=[approval]), self.assertRaisesRegex(
                Refusal, "approval_required"
            ):
                self.trial.write()
                self.preview()
        self.assertNotIn("sample", self.db.all("project"))

    def test_expiry_actor_revocation_and_changed_snapshot(self):
        pre = self.preview()
        with self.assertRaisesRegex(Refusal, "denied"):
            self.submit(pre, "readonly")
        with self.assertRaisesRegex(Refusal, "confirmation_required"):
            self.submit(pre, confirm=1)
        with patch("manager.catalog_launch.now", return_value=pre["expires_at"] + 1):
            with self.assertRaisesRegex(Refusal, "plan_expired"):
                self.submit(pre)
        with patch.dict(self.grant, approvals=["publish"]):
            self.trial.write()
            with self.assertRaisesRegex(Refusal, "approval_required"):
                self.submit(pre)
        self.trial.write()
        (self.root / "extra").write_text("changed")
        with self.assertRaisesRegex(Refusal, "source_changed"):
            self.submit(pre)
        self.assertNotIn("sample", self.db.all("project"))
        self.assertFalse(self.db.pending())

    def test_late_refusal_rolls_back_registration_and_plan(self):
        pre = self.preview()
        self.slots["extra"]["max_replicas"] = 1
        self.trial.write()
        with self.assertRaisesRegex(Refusal, "stale_plan"):
            self.submit(pre)
        self.assertNotIn("sample", self.db.all("project"))
        self.assertFalse(self.db.pending())
        self.assertEqual(self.db.get("plan", pre["plan_ref"])["action"], "publish_official")

    def test_competing_publish_leaves_no_partial_registration(self):
        pre = self.preview()
        args = self.trial.plan("publish", project="demo", name="primary",
                               environment="team", revision="two")
        other = self.trial.ask("publish", args)
        with self.assertRaisesRegex(Refusal, "busy"):
            self.submit(pre)
        self.assertNotIn("sample", self.db.all("project"))
        self.assertEqual(list(self.db.pending()), [other["operation_id"]])

    def test_registration_between_preview_and_confirm_requires_new_review(self):
        pre = self.preview()
        self.trial.change("save_project", mode="create", project="sample", source="approved")
        with self.assertRaisesRegex(Refusal, "stale_plan"):
            self.submit(pre)
        self.assertFalse(self.preview()["registration"])
        self.assertFalse(self.db.pending())
