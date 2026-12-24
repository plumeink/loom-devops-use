"""Scheduling and restart boundaries; never connect to the configured site."""

from contextlib import ExitStack
import json
import os
import unittest
from unittest.mock import patch

from manager import supervision
from manager.state import Store
from providers import ra
from sdk.contract import Refusal
from tests import test_iteration


class Supervision(unittest.TestCase):
    def setUp(self):
        trial = test_iteration.Iteration()
        self.addCleanup(trial.doCleanups)
        trial.setUp()
        self.db, self.cmd, self.config, self.write_site = (
            trial.db,
            trial.cmd,
            trial.config,
            trial.write_site,
        )
        self.policy = dict(interval_seconds=5, failures=2, on_failure="rollback")
        self.config["supervision"] = {"1.0.0": self.policy}
        self.write_site()
        self.clock = 1000
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(
            patch.dict(os.environ, dict(CONTROL="c", USE="u", PUBLISH="p", READ="r"))
        )
        stack.enter_context(
            patch("manager.state.time.time", side_effect=lambda: self.clock)
        )
        self.publish = stack.enter_context(
            patch("manager.iteration.dist.publish", return_value={})
        )
        self.probe = stack.enter_context(
            patch("manager.iteration.dist.probe", return_value={})
        )
        stack.enter_context(patch("manager.iteration.dist.verify_host"))
        stack.enter_context(
            patch("manager.iteration.oic.invoke", return_value={"apps": []})
        )
        stack.enter_context(patch("manager.iteration.oic.reconcile"))

    def schedule(self):
        proof = self.cmd("review")["fingerprint"]
        self.cmd("schedule", proof)
        return proof

    def step(self, elapsed=0):
        self.clock += elapsed
        process = Store(self.db.path)
        try:
            return supervision.tick(process)
        finally:
            process.close()

    def test_manual_approval_is_not_a_schedule(self):
        row = self.cmd("review")
        self.assertEqual(self.step(), [])
        self.cmd("approve", row["fingerprint"])
        with self.assertRaisesRegex(Refusal, "already_manual"):
            self.cmd("schedule", row["fingerprint"])
        self.assertEqual(self.step(), [])
        self.publish.assert_not_called()

    def test_changed_policy_before_and_after_schedule(self):
        row = self.cmd("review")
        self.policy["failures"] = 4
        self.write_site()
        with self.assertRaisesRegex(Refusal, "supervision_not_approved"):
            self.cmd("schedule", row["fingerprint"])
        self.policy["failures"] = 2
        self.write_site()
        self.cmd("schedule", row["fingerprint"])
        self.policy["on_failure"] = "pause"
        self.write_site()
        self.assertEqual(self.step()[0]["reason"], "supervision_changed")
        self.publish.assert_not_called()

    def test_digest_and_target_are_still_required(self):
        self.schedule()
        (blob,) = (self.db.path / "review").glob("*.zip")
        blob.write_bytes(b"tampered")
        self.assertEqual(self.step()[0]["reason"], "digest_mismatch")
        self.assertEqual(self.step(60), [])
        self.publish.assert_not_called()

    def test_no_replay_after_an_ambiguous_mutation(self):
        proof = self.schedule()
        self.publish.side_effect = Refusal("outcome_unknown")
        self.assertEqual(self.step()[0]["reason"], "outcome_unknown")
        self.cmd("schedule", proof)
        with self.assertRaisesRegex(Refusal, "disarm_first"):
            self.cmd("run")
        self.assertEqual(self.step(60), [])
        self.publish.assert_called_once()

    def test_missing_baseline_requires_attention_and_keeps_last_evidence(self):
        self.schedule()
        self.step()
        self.probe.side_effect = Refusal("probe_mismatch")
        self.assertEqual(self.step(5)[0]["phase"], "monitoring")
        self.assertEqual(self.step(5)[0]["reason"], "regression")
        state = self.cmd("status")
        self.assertEqual(state["request"]["watch"]["failures"], 2)
        self.assertEqual(state["slot"]["current"], "test/r1")
        self.assertEqual(self.step(5), [])

    def test_crash_claim_is_never_reissued(self):
        self.schedule()
        self.publish.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.step()
        self.assertEqual(self.step()[0]["reason"], "outcome_unknown")
        self.assertEqual(self.step(60), [])
        self.publish.assert_called_once()

    def test_disarm_and_reject_before_start(self):
        proof = self.schedule()
        with self.assertRaisesRegex(Refusal, "disarm_first"):
            self.cmd("run")
        with self.assertRaisesRegex(Refusal, "wrong_fingerprint"):
            self.cmd("disarm", "invalid")
        self.cmd("disarm", proof)
        self.cmd("reject", proof)
        self.assertEqual(self.step(60), [])
        self.publish.assert_not_called()

    def test_only_consecutive_business_mismatches_count(self):
        proof = self.schedule()
        self.assertEqual(self.step()[0]["phase"], "monitoring")
        self.assertEqual(self.step(4), [])
        self.probe.side_effect = [
            Refusal("probe_mismatch"),
            {},
            Refusal("probe_mismatch"),
            Refusal("outcome_unknown"),
        ]
        for expected in [1, 0, 1]:
            self.assertEqual(self.step(5)[0]["phase"], "monitoring")
            self.assertEqual(
                self.cmd("status")["request"]["watch"]["failures"], expected
            )
        self.assertEqual(self.step(5)[0]["reason"], "outcome_unknown")
        doc = json.loads((self.db.path / "receipts/test/request-r1.json").read_bytes())
        self.assertEqual(doc["supervision"]["phase"], "paused")
        self.assertNotIn(proof, str(doc))
        self.assertEqual(self.step(30), [])
        self.publish.assert_called_once()

    def test_drift_halts_checks_and_removing_config_allows_disarm(self):
        proof = self.schedule()
        self.step()
        self.config["target"]["host"] = "unreviewed"
        self.write_site()
        self.assertEqual(self.step(5)[0]["reason"], "site_changed")
        self.probe.assert_called_once()
        (self.db.path / "site.json").unlink()
        self.assertEqual(self.cmd("disarm", proof)["watch"]["phase"], "disarmed")

    def test_verification_run_is_polled_not_relaunched(self):
        self.config["ra"] = dict(
            url="http://127.0.0.1:1", agent="qa", owner="qa", token_env="RA"
        )
        self.policy["run_timeout_seconds"] = 10
        self.write_site()
        self.schedule()
        proof = dict(
            event_id="evt", delivery_id="delivery", session_id="new", run_id="run"
        )
        state = dict(
            agent_id="qa",
            id="run",
            status="running",
            delivery_id="delivery",
            session_id="new",
            input=dict(id="evt"),
        )
        with (
            patch.dict(os.environ, dict(RA="t")),
            patch.object(ra, "grant"),
            patch.object(ra, "start_check", return_value=proof) as start,
            patch.object(ra, "check_consumer"),
            patch.object(ra, "api", return_value=state) as observe,
        ):
            self.assertEqual(self.step()[0]["phase"], "verifying")
            self.assertEqual(self.step(3)[0]["phase"], "verifying")
            self.assertEqual(self.step(10)[0]["reason"], "verification_timeout")
            self.assertEqual(self.step(10), [])
            start.assert_called_once()
            observe.assert_called_once()

    def test_session_and_member_are_narrow(self):
        choice = dict(ref="one", actions=["echo"])
        slot = dict(member="one.echo", choice=choice, model_name="echo_use_echo", granted=True)
        agent = dict(
            id="a", grants={}, tools=[], allowed_selection=[choice]
        )
        self.config["ra"] = dict(agent="a", owner="qa")
        with (
            patch.object(ra, "agent", return_value=agent),
            patch.object(ra, "api") as api,
        ):
            agent["allowed_selection"].append(dict(ref="other"))
            with self.assertRaisesRegex(Refusal, "isolated_agent_required"):
                ra.start_check({}, slot, self.config)
            api.assert_not_called()
            agent["allowed_selection"].pop()
            api.side_effect = [
                dict(id="old"),
                dict(id="old", agent_id="a", selection=[dict(ref="other")]),
            ]
            with self.assertRaisesRegex(Refusal, "different_verification_scope"):
                ra.start_check({}, slot, self.config)
            self.assertEqual(api.call_count, 2)
            self.assertEqual(api.call_args_list[0].args[2], dict(agent_id="a", selection=[choice]))
