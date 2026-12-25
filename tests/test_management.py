"""Contract and crash tests with an isolated adapter. No Docker daemon required."""

import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import psycopg

from executor.jobs import abandon, drain
from manager.api import call
from manager.maintenance import tick
from manager.state import Store, now
from sdk.contract import ACTION_GROUP, Refusal, check, compact, new
from sdk.manifest import bindings, manifest, snapshot

BUILDER = """
import json,sys,hashlib,pathlib,os
assert "LOOM_DEVOPS_DATABASE_URL" not in os.environ
payload=json.load(sys.stdin)
path=pathlib.Path(sys.argv[1])
if payload['action']=='build':
    print(json.dumps(dict(ok=True,digest=hashlib.sha256(payload['revision'].encode()).hexdigest())))
else:
    if payload['action']=='probe':
        ok=not (path/'unhealthy').exists()
    else:
        ok=True
        if payload['action']=='apply':
            (path/'unhealthy').unlink(missing_ok=True)
    with (path/'events').open('a') as f:
        f.write(json.dumps(payload)+chr(10))
    print(json.dumps(dict(ok=ok)))
"""


class Trial(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.root = root
        self.db = Store(root / "state")
        self.addCleanup(self.db.close)
        self.doc = dict(
            version=1,
            project="demo",
            artifacts=dict(
                app=dict(kind="binary", source="offline", binary="sample", version="2")
            ),
            units=dict(server=dict(provider="native", artifact="app")),
            maintenance=dict(on_failure="rollback"),
        )
        revisions = {}
        for name in ("one", "two", "three"):
            folder = root / name
            folder.mkdir()
            (folder / "app.json").write_text(compact(self.doc))
            (folder / "version").write_text(name)
            revisions[name] = dict(path=str(folder), digest=snapshot(folder))
        argv = [sys.executable, "-c", BUILDER, str(root)]
        self.data = root / "volume"
        self.data.mkdir()
        (self.data / "file").write_text("kept")
        self.slot = dict(
            project="demo",
            units=dict(server=dict(provider="native", argv=argv)),
            max_replicas=3,
            data=dict(db=str(self.data)),
            compatible=True,
            monitor=dict(actor="operator", seconds=10, rollback=True),
        )
        grant = dict(
            actions=list(ACTION_GROUP),
            approvals=["*"],
            projects=["demo"],
            environments=["team"],
            deployments=["*"],
            intents=["*"],
            data=["db"],
            sources=["source"],
            audit=["*"],
        )
        self.site = dict(
            version=1,
            sources=dict(
                source=dict(
                    project="demo",
                    current="two",
                    revisions=revisions,
                    builder=dict(argv=argv),
                )
            ),
            environments=dict(team=dict(slots=dict(primary=self.slot)), other={}),
            grants=dict(
                operator=grant,
                readonly=dict(grant, actions=["discover", "status", "preflight"]),
            ),
        )
        self.write()
        self.change(
            "save_project",
            mode="create",
            project="demo",
            source="source",
            manifest="app.json",
        )

    def write(self):
        (self.db.path / "site.json").write_text(compact(self.site))

    def ask(self, action, params, actor="operator"):
        return call(self.db, actor, action, params)

    def plan(self, a, **kw):
        p = self.ask("preflight", dict(action=a, input=kw))
        self.assertEqual(p["state"], "ready", p)
        return dict(plan_ref=p["plan_ref"], confirm=True)

    def change(self, a, **kw):
        args = self.plan(a, **kw)
        self.ask(a, args)
        drain(self.db)
        final = self.ask(a, args)
        self.assertEqual(final["status"], "succeeded", final)
        return final

    def start(self):
        self.job = self.change(
            "publish",
            project="demo",
            name="primary",
            environment="team",
            revision="one",
        )
        self.target = dict(deployment=self.job["deployment"])

    def stuck(self, status="unknown", recovery="verification_failed", action="publish"):
        key = new("op")
        record = dict(
            operation_id=key,
            plan_ref="git-" + new("plan"),
            actor="operator",
            action=action,
            status=status,
            project="demo",
            environment="team",
            deployment=self.job["deployment"],
            release_id=self.job["release_id"],
            created=now(),
            finished=now(),
            steps=[],
        )
        if recovery is not None:
            record["recovery"] = recovery
        self.db.put("operation", key, record)
        return record

    def test_all_changes(self):
        self.start()
        target = self.target
        self.assertTrue(self.ask("check_updates", target)["change"])
        self.change("change_runtime", intent="scale", replicas=2, **target)
        self.change("change_runtime", intent="stop", **target)
        b = self.change("backup", data="db", **target)
        (self.data / "file").write_text("modified")
        dest = self.change(
            "restore", backup_id=b["backup_id"], data="db", destination="new", **target
        )
        self.assertEqual(
            (self.db.path / "isolated" / dest["operation_id"] / "file").read_text(),
            "kept",
        )
        self.assertEqual((self.data / "file").read_text(), "modified")
        self.change(
            "restore",
            backup_id=b["backup_id"],
            data="db",
            destination="replace",
            **target,
        )
        self.assertEqual((self.data / "file").read_text(), "kept")
        self.change("change_runtime", intent="start", **target)
        self.change(
            "set_policy",
            changes=dict(on_failure="rollback"),
            expected_revision=0,
            **target,
        )
        r = self.change("build", project="demo", revision="two")
        self.change("deploy", release_id=r["release_id"], **target)
        third = self.change("publish", revision="three", **target)
        self.change("rollback", release_id=self.job["release_id"], **target)
        self.change("prune", **target)
        self.assertTrue(self.db.get("release", r["release_id"])["pruned"])
        self.assertFalse(self.db.get("release", third["release_id"]).get("pruned"))
        self.assertTrue(self.ask("diagnose", target)["steps"])
        self.assertEqual(self.ask("status", dict(target=target))["version"], "one")
        self.assertTrue(self.ask("history", dict(target=target))["items"])
        self.change("undeploy", **target)
        self.assertTrue(self.data.exists())
        self.change("remove_project", project="demo", expected_revision=1)

    def test_maintenance_rollback(self):
        self.start()
        self.change("publish", revision="two", **self.target)
        self.change(
            "set_policy",
            expected_revision=0,
            changes=dict(on_failure="rollback"),
            **self.target,
        )
        (self.root / "unhealthy").touch()
        for n in (1, 2, 3):
            with patch("manager.maintenance.now", return_value=10000 * n):
                tick(self.db)
        status = self.ask("status", dict(target=self.target))
        self.assertEqual(status["version"], "one", status)
        self.assertEqual(status["maintenance"]["quarantine"], ["two"])
        self.assertEqual(len(self.db.all("incident")), 1)
        self.assertEqual(
            next(iter(self.db.all("incident").values()))["state"], "resolved"
        )

    def test_crash_during_replacement(self):
        self.start()
        args = self.plan("publish", revision="two", **self.target)
        job = self.ask("publish", args)
        from providers.runtime import action

        def crash(*a):
            action(*a)
            raise KeyboardInterrupt()

        with patch("providers.runtime.action", crash):
            with self.assertRaises(KeyboardInterrupt):
                drain(self.db)
        with closing(self.db.reopen()) as restarted:
            drain(restarted)
        final = self.ask("publish", args)
        self.assertEqual(final["operation_id"], job["operation_id"])
        self.assertEqual((final["status"], final["recovery"]), ("failed", "restored"))
        self.assertEqual(self.ask("status", dict(target=self.target))["version"], "one")

    def test_abandon_verification_failed_unknown_operation(self):
        self.start()
        op = self.stuck()
        before_deployment = self.db.get("deployment", op["deployment"])
        before_release = self.db.get("release", self.job["release_id"])
        plan = self.plan("change_runtime", **self.target, intent="stop")
        with self.assertRaisesRegex(Refusal, "outcome_unknown"):
            self.ask("change_runtime", plan)

        preview = abandon(self.db, op["operation_id"])
        self.assertEqual(preview["state"], "ready")
        self.assertEqual(preview["status"], "unknown")
        self.assertEqual(preview["recovery"], "verification_failed")
        self.assertEqual(preview["steps"], 0)

        closed = abandon(self.db, op["operation_id"], preview["fingerprint"])
        self.assertEqual(closed["state"], "closed")
        self.assertEqual(closed["status"], "failed")
        self.assertEqual(closed["recovery"], "verification_failed")
        self.assertEqual(closed["finished"], op["finished"])
        self.assertEqual(closed["steps"][-1]["step"], "operator_abandoned")
        self.assertEqual(closed["steps"][-1]["actor"], "@local")
        self.assertNotIn(op["operation_id"], self.db.pending())
        stored = self.db.get("operation", op["operation_id"])
        self.assertEqual((stored["status"], stored["recovery"]), ("failed", "verification_failed"))
        self.assertEqual(self.db.get("deployment", op["deployment"]), before_deployment)
        self.assertEqual(self.db.get("release", self.job["release_id"]), before_release)
        self.assertEqual(self.ask("change_runtime", plan)["status"], "queued")

    def test_abandon_refuses_other_states(self):
        self.start()
        for status in ("queued", "running", "waiting", "succeeded", "failed"):
            op = self.stuck(status=status)
            with self.subTest(status=status), self.assertRaisesRegex(
                Refusal, "cannot_close"
            ):
                abandon(self.db, op["operation_id"])
        for recovery in (None, "paused", "restored"):
            op = self.stuck(recovery=recovery)
            with self.subTest(recovery=recovery), self.assertRaisesRegex(
                Refusal, "cannot_close"
            ):
                abandon(self.db, op["operation_id"])
        op = self.stuck(action="change_runtime")
        with self.assertRaisesRegex(Refusal, "cannot_close"):
            abandon(self.db, op["operation_id"])

    def test_abandon_requires_the_previewed_fingerprint(self):
        self.start()
        op = self.stuck()
        preview = abandon(self.db, op["operation_id"])
        with self.assertRaisesRegex(Refusal, "stale_plan"):
            abandon(self.db, op["operation_id"], "0" * 64)
        self.assertEqual(
            self.db.get("operation", op["operation_id"])["status"], "unknown"
        )

        self.db.put(
            "operation",
            op["operation_id"],
            dict(op, code="changed_after_preview"),
        )
        with self.assertRaisesRegex(Refusal, "stale_plan"):
            abandon(self.db, op["operation_id"], preview["fingerprint"])

        closed = abandon(
            self.db,
            op["operation_id"],
            abandon(self.db, op["operation_id"])["fingerprint"],
        )
        self.assertEqual(closed["status"], "failed")
        with self.assertRaisesRegex(Refusal, "cannot_close"):
            abandon(self.db, op["operation_id"], closed["fingerprint"])
        self.assertEqual(
            len(self.db.get("operation", op["operation_id"])["steps"]), 1
        )

    def test_checkpoint_error_defers_recovery_until_reconnect(self):
        self.start()
        args = self.plan("publish", revision="two", **self.target)
        job = self.ask("publish", args)
        put = self.db.put

        def interrupt(kind, key, value):
            if kind == "operation" and value["steps"][-1]["step"] == "healthy":
                raise psycopg.OperationalError("interrupted checkpoint")
            put(kind, key, value)

        with patch.object(self.db, "put", interrupt):
            with self.assertRaises(psycopg.OperationalError):
                drain(self.db)
        with closing(self.db.reopen()) as restarted:
            row = restarted.get("operation", job["operation_id"])
            self.assertEqual(row["status"], "running")
            self.assertEqual(row["steps"][-1]["step"], "switching")
            drain(restarted)
        self.assertEqual(self.ask("publish", args)["recovery"], "restored")
        self.assertEqual(self.ask("status", dict(target=self.target))["version"], "one")

    def test_probe_idempotence(self):
        self.start()
        probe = lambda: call(self.db, "operator", "healthcheck", self.target, "fixed")
        job = probe()
        self.assertEqual(job, probe())
        drain(self.db)
        self.assertEqual(probe()["status"], "succeeded")
        self.assertEqual(len(self.db.all("operation")), 3)

    def test_authority(self):
        self.start()
        q = dict(action="undeploy", input=self.target)
        self.assertNotIn("plan_ref", self.ask("preflight", q, "readonly"))
        params = self.plan("undeploy", **self.target)
        with self.assertRaises(Refusal):
            self.ask("undeploy", params, "readonly")
        with self.assertRaises(Refusal):
            self.ask("prune", params)
        self.site["grants"]["operator"]["actions"].remove("undeploy")
        self.write()
        with self.assertRaises(Refusal):
            self.ask("undeploy", params)
        self.assertNotIn("other", compact(self.ask("discover", {}, "readonly")))

    def test_stale(self):
        self.start()
        pre = self.plan("change_runtime", **self.target, intent="stop")
        self.change("change_runtime", **self.target, intent="restart")
        with self.assertRaisesRegex(Refusal, "stale_plan"):
            self.ask("change_runtime", pre)
        (self.root / "two" / "version").write_text("changed")
        self.assertEqual(
            self.ask(
                "preflight",
                dict(action="publish", input=dict(self.target, revision="two")),
            )["code"],
            "source_changed",
        )

    def test_manifest_and_dependencies(self):
        with self.assertRaises(Refusal):
            manifest(self.root, "../demo", "demo")
        (self.root / "bad").write_text('{"version":1,"version":1}')
        with self.assertRaises(Refusal):
            manifest(self.root, "bad", "demo")
        view = dict(
            document=dict(
                dependencies=dict(
                    pc=dict(
                        kind="environment",
                        mode="dedicated",
                        allowed_modes=["dedicated", "shared", "external"],
                    )
                )
            ),
            templates=dict(
                pc=dict(capabilities=["gpu"], provision=dict(resources=dict(gpu=1)))
            ),
        )
        site = dict(
            modes=["dedicated", "external"],
            capabilities=["gpu"],
            available=dict(gpu=1),
            resources=dict(
                lab=dict(mode="external", health="healthy", capabilities=["gpu"])
            ),
        )
        _, totals = bindings(view, {}, site, {}, lambda _: True)
        self.assertEqual(totals["gpu"], 1)
        with self.assertRaisesRegex(Refusal, "binding_required"):
            bindings(view, dict(pc=dict(mode="external")), site, {}, lambda _: True)
        _, totals = bindings(
            view, dict(pc=dict(mode="external", ref="lab")), site, {}, lambda _: True
        )
        self.assertEqual(totals, {})
        with self.assertRaises(Refusal):
            bindings(
                view,
                dict(pc=dict(mode="external", ref="lab")),
                site,
                {},
                lambda _: False,
            )

    def test_contract(self):
        self.assertEqual(len(ACTION_GROUP), 21)
        for bad in (
            dict(deployment="x", revision="two", name="another"),
            dict(revision="two"),
            dict(project="p", environment="e", name="A", revision="two", extra=True),
        ):
            with self.assertRaises(Refusal):
                check("publish", bad, True)
        with self.assertRaises(Refusal):
            check("publish", dict(plan_ref="x", confirm=1))
