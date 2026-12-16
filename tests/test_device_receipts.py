"""Local operator journal and a synthetic paired OIC. Never open a device."""

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from sdk.contract import Refusal, compact, digest
from tests import test_iteration, travel_device


class DeviceReceipt(unittest.TestCase):
    def setUp(self):
        trial = test_iteration.Iteration()
        self.addCleanup(trial.doCleanups)
        trial.setUp()
        self.trial = trial
        self.cmd = trial.cmd
        self.probe = dict(input={"text": "other sample"}, expected={"count": 1})
        self.remote = dict(platform="windows", arch="amd64", device="travel", probe=self.probe)
        trial.config["also_publish"] = {"1.0.0": [self.remote]}
        trial.write_site()
        self.plan = self.cmd("review")

    def activate(self):
        self.cmd("approve", self.plan["fingerprint"])

        def publish(db, config, row):
            return dict(name=config["package"], version=row["proposal"]["version"],
                        publisher=row["publisher"], platform=config["platform"], arch=config["arch"])

        with (
            patch.dict(os.environ, dict(CONTROL="c", USE="u", PUBLISH="p", READ="r")),
            patch("manager.iteration.dist.publish", side_effect=publish),
            patch("manager.iteration.dist.verify_host"),
            patch("manager.iteration.oic.invoke", return_value={"apps": []}),
            patch("manager.iteration.oic.reconcile"),
            patch("manager.iteration.dist.probe", return_value={"message": "independent"}),
        ):
            self.assertEqual(self.cmd("run")["status"], "active")
        return self.cmd("status")

    def test_record_from_stdin_once_after_reopen_preserves_primary(self):
        before = self.activate()
        view = self.trial.db.path / "receipts/test/request-r1.json"
        primary = view.read_bytes()
        plan = self.cmd("device-check", "travel")
        self.assertEqual(plan, self.cmd("device-check", "travel"))
        self.assertEqual(plan["input"], self.probe["input"])
        self.assertNotIn("expected", plan)
        self.assertEqual(plan["fingerprint"], self.plan["fingerprint"])
        measurement = dict(plan, result=self.probe["expected"])
        raw = compact(measurement)
        cli = [sys.executable, "-B", str(Path(__file__).resolve().parents[1] / "devops.py"),
               "--state", str(self.trial.db.path), "iteration", "record-device", "test", "r1", "-"]
        saved = json.loads(subprocess.check_output(cli, input=raw.encode(), timeout=10))
        self.assertEqual(saved["actor"], "@local")
        self.assertEqual(saved["event"], "operator_device_receipt")
        self.assertEqual(saved["measurement"], measurement)
        self.assertEqual(saved["receipt_sha256"], digest(measurement))
        self.assertEqual(saved, self.cmd("record-device", raw))
        after = self.cmd("status")
        tail = after["request"]["history"][-2:]
        self.assertEqual(tail[0]["event"], "device_check_opened")
        self.assertEqual(tail[1], saved)
        del after["request"]["history"][-2:]
        self.assertEqual(before, after)
        self.assertEqual(view.read_bytes(), primary)

    def test_wrong_input_release_identity_or_extra_fields_cannot_be_recorded(self):
        self.activate()
        with self.assertRaisesRegex(Refusal, "device_check_required"):
            self.cmd("record-device", compact(dict(device="travel")))
        with self.assertRaisesRegex(Refusal, "device_not_approved"):
            self.cmd("device-check", "unpaired")
        plan = self.cmd("device-check", "travel")
        valid = dict(plan, result=self.probe["expected"])
        before = self.cmd("status")
        for field, value in valid.items():
            if field == "registry":
                invalid = [dict(valid, registry=dict(value, **{k: "wrong"})) for k in value]
            else:
                invalid = [dict(valid, **{field: "wrong"})]
            for bad in invalid:
                with self.subTest(field=field), self.assertRaises(Refusal):
                    self.cmd("record-device", compact(bad))
        for raw in (
            compact(dict(valid, result={"count": True})),
            compact(dict(valid, result={"count": 1.0})),
            compact(dict(valid, input=self.plan["probe"]["input"])),
            compact(dict(valid, extra="unapproved")),
            '{"device":"travel","device":"travel"}',
            "verified",
            "x" * 65537,
        ):
            with self.assertRaises(Refusal):
                self.cmd("record-device", raw)
        self.assertEqual(before, self.cmd("status"))

    def test_plan_requires_active_generation_and_verified_publication(self):
        with self.assertRaisesRegex(Refusal, "not_current"):
            self.cmd("device-check", "travel")
        state = self.activate()
        row, slot = state["request"], state["slot"]
        db = self.trial.db
        for current in ("awaiting_run", "revoked", "rolled_back"):
            db.put("iteration", row["key"], dict(row, status=current))
            with self.assertRaisesRegex(Refusal, "not_current"):
                self.cmd("device-check", "travel")
        incomplete = [e for e in row["history"] if e["event"] != "registry_verified"]
        db.put("iteration", row["key"], dict(row, history=incomplete))
        with self.assertRaisesRegex(Refusal, "device_release_unverified"):
            self.cmd("device-check", "travel")
        db.put("iteration", row["key"], row)
        plan = self.cmd("device-check", "travel")
        delayed = compact(dict(plan, result=self.probe["expected"]))
        db.put("iteration_slot", "test", dict(slot, pending="test/r2"))
        with self.assertRaisesRegex(Refusal, "not_current"):
            self.cmd("record-device", delayed)
        db.put("iteration_slot", "test", dict(slot, generation=slot["generation"] + 2))
        current = self.cmd("device-check", "travel")
        self.assertNotEqual(current["check_id"], plan["check_id"])
        with self.assertRaisesRegex(Refusal, "measurement_mismatch"):
            self.cmd("record-device", delayed)

    def test_operator_probe_is_bound_to_approval(self):
        self.probe["input"]["text"] = "different sample"
        self.trial.write_site()
        with self.assertRaisesRegex(Refusal, "site_changed"):
            self.cmd("approve", self.plan["fingerprint"])
        self.remote["device"] = self.trial.config["target"]["host"]
        self.trial.write_site()
        with self.assertRaisesRegex(Refusal, "duplicate_device"):
            self.cmd("review")


class WindowsMeasurement(unittest.TestCase):
    def test_independent_inspection_and_local_action_match(self):
        sha = "a" * 64
        registry = dict(name="lab", instance_id="test", endpoint=travel_device.REGISTRY,
                        service="registry", publisher="team", package="rhythm-use",
                        kind="app", version="2.0.0", size_bytes=1234)
        plan = dict(check_id="b" * 32, fingerprint="f" * 64, request="music/r2",
                    device="travel-win", platform="windows", arch="amd64", registry=registry,
                    source=travel_device.ARCHIVES + sha + ".zip", sha256=sha, package="rhythm-use",
                    version="2.0.0", action="measure", input=travel_device.SAMPLE)
        travel_device.approve_plan(plan, sha)
        with self.assertRaises(ValueError):
            travel_device.approve_plan(dict(plan, input={"timestamps": [1, 2]}), sha)
        pkg = dict(name="rhythm-use", source=plan["source"], sha256=sha, version="2.0.0",
                   registry=dict(registry, binding="device-local"))
        calls = []

        def call(*parts):
            calls.append(parts)
            data = dict(doctor=dict(status=dict(host_id="travel-win", running=True)), inspect=pkg,
                        run={}, test=dict(local=True, instance="rhythm-use", action="measure",
                                          result=travel_device.EXPECTED))
            return compact(data[parts[0]])

        with (
            patch.object(travel_device.platform, "system", return_value="Windows"),
            patch.object(travel_device.platform, "machine", return_value="AMD64"),
        ):
            report = travel_device.measure(plan, call)
            self.assertEqual(report, dict(plan, result=travel_device.EXPECTED))
            self.assertEqual(calls[-1], ("test", "rhythm-use.measure", "--input", compact(plan["input"])))
            pkg["registry"]["instance_id"] = "other"
            calls.clear()
            with self.assertRaises(ValueError):
                travel_device.measure(plan, call)
            self.assertEqual([c[0] for c in calls], ["doctor", "inspect"])
