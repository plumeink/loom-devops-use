"""The lab controls files only. All authority and probe expectations live outside it."""

from io import BytesIO
from pathlib import Path
import hashlib
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from manager.iteration import command
from manager.state import Store
from providers import ra
from sdk.contract import Refusal, compact, digest


class Iteration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.db = Store(root / "manager")
        self.addCleanup(self.db.close)
        self.work = root / "projects"
        self.work.mkdir()
        url = "http://127.0.0.1:12345"
        self.config = dict(
            project_dir=str(self.work),
            owner="lab",
            package="echo-use",
            actions=["echo"],
            action="echo",
            platform="linux",
            arch="amd64",
            registry=dict(
                name="store",
                url=url,
                ois_id="ois-lab",
                instance="registry",
                channel="work",
                instance_ref="inst-registry",
                token_env="PUBLISH",
                read_token_env="READ",
                publisher="team",
                source="store",
                store="store",
                artifact_origin=url,
            ),
            target=dict(
                url=url,
                ois_id="ois-lab",
                token_env="CONTROL",
                consumer_token_env="USE",
                channel="work",
                host="work",
                instance="speaker",
            ),
            probes={
                "1.0.0": dict(
                    input={"text": "independent"}, expected={"message": "independent"}
                )
            },
        )
        self.write_site()
        self.path = self.work / "request-r1.json"
        self.proposal = self.package()
        self.path.write_text(compact(self.proposal))

    def write_site(self):
        (self.db.path / "site.json").write_text(
            compact(dict(version=1, iterations=dict(test=self.config)))
        )

    def package(self, extra=False, *, version="1.0.0", request_id="r1"):
        exports = dict(actions=["echo"])
        app = dict(
            version=1,
            app=dict(code="echo-use", version=version),
            exports=exports,
            runtime=dict(command=["python3", "-B", "worker.py"]),
            actions=dict(echo={}),
        )
        buf = BytesIO()
        with ZipFile(buf, "w") as z:

            def write(name, text):
                info = ZipInfo(name)
                info.external_attr = 0o100644 << 16
                z.writestr(info, text)

            write("app.yaml", compact(app))
            write(
                "worker.py",
                'raise RuntimeError("Review must never execute the worker")',
            )
            if extra:
                write("unreviewed.txt", "no")
        data = buf.getvalue()
        sha = hashlib.sha256(data).hexdigest()
        (self.work / f"echo-use-{sha}.zip").write_bytes(data)
        return dict(
            request_id=request_id,
            package="echo-use",
            version=version,
            exports=exports,
            action="echo",
            sample=dict(input={"text": "sample"}, expected={"message": "sample"}),
            sha256=sha,
        )

    def cmd(self, verb, *params):
        return command(self.db, [verb, "test", "r1", *params])

    def test_secondary_publications_are_part_of_approval(self):
        targets = [dict(platform="windows", arch="amd64")]
        self.config["also_publish"] = {"1.0.0": targets}
        self.write_site()
        row = self.cmd("review")
        self.assertEqual(row["also_publish"], targets)
        targets[0]["arch"] = "arm64"
        self.write_site()
        with self.assertRaisesRegex(Refusal, "site_changed"):
            self.cmd("approve", row["fingerprint"])
        targets.append(dict(platform="linux", arch="amd64"))
        self.write_site()
        with self.assertRaisesRegex(Refusal, "duplicate_platform"):
            self.cmd("review")

    def test_prior_site_wide_approval_is_not_accepted(self):
        # Even without optional targets the old whole-site digest must fail.
        plan = self.cmd("review")
        plan["scope"] = digest({k: v for k, v in self.config.items() if k != "probes"})
        plan["fingerprint"] = digest({
            k: v for k, v in plan.items() if k not in ("fingerprint", "status", "history")
        })
        self.db.put("iteration", plan["key"], plan)
        with self.assertRaisesRegex(Refusal, "site_changed"):
            self.cmd("approve", plan["fingerprint"])
        plan["status"] = "approved"
        self.db.put("iteration", plan["key"], plan)
        self.db.put("iteration_slot", "test", dict(pending=plan["key"]))
        with self.assertRaisesRegex(Refusal, "site_changed"):
            self.cmd("run")
        self.assertFalse((self.db.path / "artifacts").exists())

    def test_later_platforms_leave_baseline_usable_and_revocable(self):
        self.config["ra"] = dict(
            url="http://127.0.0.1:12000", token_env="RA", owner="qa", agent="tester"
        )
        self.write_site()
        first = self.cmd("review")
        first.update(status="active")
        self.db.put("iteration", first["key"], first)
        slot = dict(current=first["key"], generation=1, member="tools.inst-speaker.echo",
                    choice=dict(ref="speaker", actions=["echo"]), granted=True)
        self.db.put("iteration_slot", "test", slot)

        # Windows becomes an approved destination only after the Linux release.
        self.config["probes"]["2.0.0"] = self.config["probes"]["1.0.0"]
        self.config["also_publish"] = {"2.0.0": [dict(platform="windows", arch="amd64")]}
        self.write_site()
        self.assertEqual(self.cmd("review")["fingerprint"], first["fingerprint"])
        with patch.object(ra, "revoke") as revoke:
            self.assertEqual(self.cmd("revoke")["status"], "revoked")
            revoke.assert_called_once()

        def second(verb, *proof):
            return command(self.db, [verb, "test", "r2", *proof])

        package = self.package(version="2.0.0", request_id="r2")
        (self.work / "request-r2.json").write_text(compact(package))
        plan = second("review")
        second("approve", plan["fingerprint"])
        self.config["also_publish"]["2.0.0"][0]["arch"] = "arm64"
        self.write_site()
        with self.assertRaisesRegex(Refusal, "site_changed"):
            second("run")
        self.config["also_publish"]["2.0.0"][0]["arch"] = "amd64"
        self.write_site()
        # Stop at the first external effect. The manager must accept the
        # previous release without extending its approval to Windows.
        with (
            patch.dict(os.environ, dict(CONTROL="c", USE="u", PUBLISH="p", READ="r", RA="a")),
            patch("manager.iteration.dist.publish", side_effect=Refusal("registry_offline")) as publish,
            self.assertRaisesRegex(Refusal, "registry_offline"),
        ):
            second("run")
        publish.assert_called_once()
        self.assertEqual(self.cmd("status")["request"]["also_publish"], [])

    def test_reject_changed_coordinates_but_keep_owner_bound(self):
        plan = self.cmd("review")
        self.cmd("approve", plan["fingerprint"])
        self.config["also_publish"] = {"1.0.0": [dict(platform="windows", arch="amd64")]}
        self.config["owner"] = "another"
        self.write_site()
        with self.assertRaisesRegex(Refusal, "site_changed"):
            self.cmd("reject", plan["fingerprint"])
        self.config["owner"] = "lab"
        self.write_site()
        with self.assertRaisesRegex(Refusal, "site_changed"):
            self.cmd("run")
        self.assertEqual(self.cmd("reject", plan["fingerprint"])["status"], "rejected")
        self.assertIsNone(self.cmd("status")["slot"]["pending"])

    def test_admission_and_immutable_source(self):
        row = self.cmd("review")
        self.assertEqual(self.cmd("review"), row)
        with self.assertRaisesRegex(Refusal, "approval_required"):
            self.cmd("run")
        with self.assertRaisesRegex(Refusal, "wrong_fingerprint"):
            self.cmd("approve", self.proposal["sha256"])
        proposal = self.proposal.copy()
        proposal["sample"] = {"input": {}, "expected": {}}
        self.path.write_text(compact(proposal))
        with self.assertRaisesRegex(Refusal, "request_conflict"):
            self.cmd("review")
        for p in self.work.iterdir():
            p.unlink()
        self.assertIn("Review must never execute", self.cmd("source")["worker.py"])
        self.cmd("approve", row["fingerprint"])
        again = self.cmd("approve", row["fingerprint"])
        self.assertEqual(
            [e["event"] for e in again["history"]], ["received", "approved"]
        )
        self.assertFalse((self.db.path / "artifacts").exists())
        self.cmd("reject", row["fingerprint"])
        with self.assertRaisesRegex(Refusal, "rejected"):
            self.cmd("approve", row["fingerprint"])
        receipt = json.loads(
            (self.db.path / "receipts/test/request-r1.json").read_text()
        )
        self.assertEqual(receipt["state"], "rejected")
        self.assertFalse(
            {"target", "proposal", "probe", "sample", "fingerprint"} & receipt.keys()
        )

    def test_unknown_authority_and_package_changes(self):
        for change in (
            dict(owner="other"),
            dict(approved=True),
            dict(action="admin"),
            dict(package="../other"),
            dict(sha256="a" * 64),
            dict(request_id="other"),
        ):
            self.path.write_text(compact({**self.proposal, **change}))
            with self.assertRaises(Refusal):
                self.cmd("review")
        self.path.write_text(compact(self.package(extra=True)))
        with self.assertRaisesRegex(Refusal, "invalid_archive"):
            self.cmd("review")
        self.assertFalse(self.db.all("iteration"))

    def test_binding_and_revocation(self):
        row = self.cmd("review")
        self.config["target"]["host"] = "unreviewed"
        self.write_site()
        with self.assertRaisesRegex(Refusal, "site_changed"):
            self.cmd("approve", row["fingerprint"])
        self.config["target"]["host"] = "work"
        self.write_site()
        self.cmd("approve", row["fingerprint"])
        with patch.dict(
            os.environ, dict(CONTROL="same", USE="same", PUBLISH="x", READ="y")
        ):
            with self.assertRaisesRegex(Refusal, "separate_credentials_required"):
                self.cmd("run")
        self.assertEqual(
            self.cmd("status")["request"]["history"][-1]["reason"],
            "separate_credentials_required",
        )
        self.config["probes"]["1.0.0"]["expected"] = {}
        self.write_site()
        with self.assertRaisesRegex(Refusal, "probe_changed"):
            self.cmd("run")

    def test_discovery_pins_one_instance_among_matching_package_names(self):
        self.config["ra"] = dict(agent="tester", owner="qa")
        candidates, tools = [], []
        for host, name in [("desk", "speaker"), ("work", "other"), ("work", "speaker")]:
            ref = ra.oic.instance_ref("work", host, name, "echo-use")
            action = dict(id="echo", name="echo", model_name="echo_use_echo")
            candidates.append(dict(ref="tools:" + ref, instance_ref=ref, instance="tools",
                                   kind="app", app="echo-use", channel="work", name=name,
                                   host=host, ready=True, actions=[action]))
            binding = dict(instance_ref=ref, package="echo-use", app_instance=name,
                           host=host, member="echo", source=dict(channel="work", app=name, action="echo"),
                           equivalence=["ois-lab", host, name, "echo", "execution", "access"])
            tools.append(dict(source="oi", instance="tools", model_name="echo_use_echo", binding=binding))
        docs = {
            "plugins": [dict(id="tools", package="internal-tools", oi_onboarding_id="ois-lab", enabled=True)],
            "plugins/tools/refresh": dict(id="tools"),
            "agents/tester/capabilities?all=true": candidates,
            "catalog/tools": tools,
        }
        with patch.object(ra, "api", lambda conf, path, *args: docs[path]):
            tool, choice = ra.discover(self.config)
            self.assertEqual(tool, tools[-1])
            self.assertEqual(choice, dict(ref=candidates[-1]["ref"], actions=["echo"]))
            tools.pop()
            with self.assertRaisesRegex(Refusal, "ra_binding_mismatch"):
                ra.discover(self.config)

    def test_grant_changes_only_selected_instance_action_and_session(self):
        self.config["ra"] = dict(agent="tester", owner="qa", session="sid")
        choice = dict(ref="tools:one", actions=["echo"])
        tool = dict(id="tools.inst-speaker.echo", revision="v1", model_name="echo_use_echo")
        other = dict(ref="tools:two")
        original = [other, dict(ref="tools:one", actions=["read"])]
        updated = [other, dict(ref="tools:one", actions=["read", "echo"])]
        docs = {
            "agents/tester": dict(id="tester", owner="qa", revision="a", allowed_selection=original,
                                  default_selection=[other], tools=[dict(tool="clock")]),
            "sessions/sid": dict(id="sid", agent_id="tester", revision="s", selection=original),
        }

        def api(conf, path, data=None):
            doc = docs[path]
            if data:
                self.assertEqual(data["expected_revision"], doc["revision"])
                field = "selection" if path.startswith("sessions/") else "allowed_selection"
                self.assertEqual(set(data), {"expected_revision", field})
                doc.update({field: data[field], "revision": doc["revision"] + "1"})
            return doc

        slot, row = {}, {}
        with patch.object(ra, "discover", return_value=(tool, choice)), patch.object(ra, "api", api):
            ra.grant(self.db, slot, row, self.config, lambda *a, **kw: None)
            self.assertEqual(docs["agents/tester"]["allowed_selection"], updated)
            self.assertEqual(docs["sessions/sid"]["selection"], updated)
            self.assertEqual(row["grant_intent"]["choice"], choice)
            ra.revoke(slot, self.config)
            self.assertEqual(docs["agents/tester"]["allowed_selection"], original)
            self.assertEqual(docs["agents/tester"]["default_selection"], [other])
            self.assertEqual(docs["agents/tester"]["tools"], [dict(tool="clock")])
            docs["agents/tester"]["allowed_selection"] = [dict(ref=choice["ref"])]
            with self.assertRaisesRegex(Refusal, "ra_shared_grant"):
                ra.revoke(slot, self.config)

    def test_original_probe_and_authorized_receipt(self):
        self.config["ra"] = dict(
            url="http://127.0.0.1:12000", token_env="RA", owner="qa", agent="tester"
        )
        self.write_site()
        row = self.cmd("review")
        row["activated_at"] = 1000
        choice = dict(ref="tools:one", actions=["echo"])
        slot = dict(member="tools.inst-speaker.echo", choice=choice, granted=True)
        binding = dict(
            instance_ref=ra.instance_ref(self.config),
            package="echo-use",
            app_instance="speaker",
            member="echo",
            host="work",
            source=dict(channel="work", app="speaker", action="echo"),
            equivalence=["ois-lab", "work", "speaker", "echo", "access", "execution"],
        )
        proof = dict(
            tool_id=slot["member"],
            id="call",
            step=3,
            run_id="run",
            session_id="sid",
            status="completed",
            oi_call_id="oi",
            binding=binding,
            arguments=row["probe"]["input"],
            result=dict(structuredContent=row["probe"]["expected"]),
        )
        refresh = dict(
            tool_id="refresh_context",
            status="completed",
            step=1,
            id="refresh",
            result=dict(scopes=["tools"]),
        )
        docs = {
            "agents/tester": dict(
                owner="qa",
                id="tester",
                allowed_selection=[choice],
            ),
            "sessions/sid": dict(
                id="sid", agent_id="tester", selection=[choice]
            ),
            "runs/run": dict(
                id="run",
                session_id="sid",
                agent_id="tester",
                status="completed",
                admitted_us=1000001,
            ),
            "runs/run/tool-calls": [refresh, proof],
        }
        with (
            patch.object(ra, "api", lambda c, path: docs[path]),
            patch.object(ra.oic, "reconcile"),
        ):
            self.assertEqual(ra.verify(row, slot, self.config, "run")["oi_call"], "oi")
            for obj, change in [
                (proof, dict(run_id="other")),
                (proof, dict(oi_call_id=None)),
                (proof, dict(result={"structuredContent": {"message": "wrong"}})),
                (binding, dict(host="other")),
                (binding, dict(instance_ref="inst-other")),
                (binding, dict(package="other")),
                (binding, dict(app_instance="other")),
                (refresh, dict(step=4)),
                (docs["runs/run"], dict(admitted_us=999999)),
                (docs["agents/tester"], dict(allowed_selection=[])),
                (docs["sessions/sid"], dict(selection=[dict(ref="tools:one", actions=["read"])])),
            ]:
                with patch.dict(obj, change), self.assertRaises(Refusal):
                    ra.verify(row, slot, self.config, "run")
