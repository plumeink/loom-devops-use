"""Real PostgreSQL, API, native adapter, plans, journal and gateway files.

Only the external Docker, DNS, TLS and public business probes are simulated.
Every test has a private site and writes to its own temporary directory.
"""

import unittest
from contextlib import closing
from copy import deepcopy
from unittest.mock import patch

from executor.jobs import drain
from providers import gateway
from sdk.contract import Refusal, compact, loads
from sdk.manifest import snapshot
from tests import test_management


class IngressIntegration(unittest.TestCase):
    host = "music.apps.example.com"
    alias = "music.example.net"

    def setUp(self):
        trial = self.trial = test_management.Trial()
        self.addCleanup(trial.doCleanups)
        trial.setUp()
        self.db, self.ask, self.change = trial.db, trial.ask, trial.change

        # Declare an endpoint in two releases. The third deliberately removes it.
        site = trial.site
        doc = dict(
            trial.doc,
            endpoints=dict(
                web=dict(
                    unit="server",
                    port=8080,
                    protocol="http",
                    health="/health",
                    default=True,
                )
            ),
        )
        for rev in ("one", "two"):
            root = trial.root / rev
            (root / "app.json").write_text(compact(doc))
            site["sources"]["source"]["revisions"][rev]["digest"] = snapshot(root)
        trial.slot["units"]["server"]["upstreams"] = {
            "a": "music-a:8080",
            "b": "music-b:8080",
        }
        env = site["environments"]["team"]
        env["slots"]["secondary"] = deepcopy(trial.slot)
        policy = dict(
            domains=["*.apps.example.com", "*.example.net"],
            endpoints=["web"],
            endpoint_services={"web": "polaris-music"},
            default_access="public",
            probe=dict(contains="music"),
        )
        env["ingress"] = dict(allowed_edges=["bj"], projects=dict(demo=policy))
        site["grants"]["operator"].update(
            domains=policy["domains"], endpoints=["web"], edges=["bj"]
        )
        base = trial.root / "gateway"
        base.mkdir()
        conf = dict(directory=str(base), container="test-gateway")
        self.active = base / "nginx.conf"
        self.active.write_bytes(gateway.render([], conf).encode())
        site["network"] = dict(
            gateway=conf,
            zones=[
                dict(name=z, allowed_edges=["bj"], default_edge="bj")
                for z in ("example.com", "example.net")
            ],
            edges=dict(bj=dict(address="192.0.2.1")),
        )
        self.publish = dict(
            project="demo",
            name="primary",
            environment="team",
            revision="one",
            ingress=[dict(domain=self.host)],
        )
        trial.write()
        self.mock("providers.gateway._target", return_value=("test-id", "/gateway"))
        self.docker = self.mock("providers.gateway.docker", return_value="")
        self.dns = self.mock("providers.network._dns_ready", return_value=True)
        self.tls = self.mock("providers.network._tls", return_value={"verified": True})
        self.probe = self.mock("providers.checks._request", side_effect=self.request)

    def mock(self, name, **kwargs):
        obj = patch(name, **kwargs)
        self.addCleanup(obj.stop)
        return obj.start()

    def request(self, host, address, target):
        # Reply as the gateway that was actually activated, not the intended plan.
        self.assertEqual(address, "192.0.2.1")
        self.assertEqual(target, "/")
        rendered = self.active.read_text()
        section = rendered.split(f"server_name {host};", 1)[1].split("server_name ", 1)[
            0
        ]
        route = section.split("add_header X-Loom-Route ", 1)[1].split()[0]
        self.assertIn("proxy_pass", section)
        return 200, route, b"music online"

    def start(self):
        self.job = self.change("publish", **self.publish)
        self.target = dict(deployment=self.job["deployment"])
        return self.status()

    def status(self):
        return self.ask("status", dict(target=self.target))

    def matches(self, host):
        return self.ask("discover", dict(kind="deployment", query=host))["items"]

    def preflight(self, action, **inputs):
        return self.ask("preflight", dict(action=action, input=inputs))

    def test_publish_alias_stop_upgrade_and_withdraw(self):
        available = self.ask("status", dict(target=dict(environment="team")))
        self.assertIn("bj", available["network"]["edges"])
        self.assertEqual(available["network"]["services"], ["web → polaris-music"])
        baseline = self.active.read_bytes()
        plan = self.preflight("publish", **self.publish)
        self.assertEqual(plan["state"], "ready", plan)
        self.assertEqual(self.active.read_bytes(), baseline)
        self.docker.assert_not_called()
        self.probe.assert_not_called()
        initial = self.start()
        self.assertEqual(initial["ingress_revision"], 1)
        self.assertEqual(initial["ingress_status"], "verified")
        self.assertEqual(initial["public_checks"][0]["business"], "passed")
        self.assertEqual(initial["ingress"][0]["endpoint"], "web")
        self.assertEqual(initial["ingress"][0]["service"], "polaris-music")
        self.assertEqual(initial["routes"][0]["service"], "polaris-music")
        self.assertEqual(initial["public_checks"][0]["services"], ["polaris-music"])
        self.assertEqual(
            initial["public_checks"][0]["requests"][0]["service"], "polaris-music"
        )
        self.assertEqual(
            self.matches(self.host)[0]["route_services"], ["polaris-music"]
        )
        active = self.active.read_text()
        self.assertIn("# loom-service polaris-music", active)
        self.assertIn("$loom_service", active)
        self.assertIn("proxy_set_header X-Loom-Service polaris-music;", active)
        self.assertEqual(
            self.matches(self.host)[0]["deployment"], self.target["deployment"]
        )
        for name in ("music-a:8080", "music-b:8080"):
            self.assertIn(name, self.active.read_text())

        self.change("set_ingress", **self.target, add=[dict(domain=self.alias)])
        both = self.status()
        self.assertEqual(both["ingress_revision"], 2)
        self.assertEqual(both["release_id"], initial["release_id"])
        self.assertEqual(
            set(self.matches(self.alias)[0]["domains"]), {self.host, self.alias}
        )
        events = (self.trial.root / "events").read_text().splitlines()
        self.assertEqual(sum(loads(e)["action"] == "apply" for e in events), 1)
        repeated = self.preflight(
            "set_ingress", **self.target, add=[dict(domain=self.alias)]
        )
        self.assertEqual(repeated["state"], "no_change")

        self.change("change_runtime", **self.target, intent="stop")
        self.assertEqual(self.status()["ingress"], both["ingress"])
        self.assertNotIn("music-a:8080", self.active.read_text())
        self.change("change_runtime", **self.target, intent="start")
        self.assertIn("music-a:8080", self.active.read_text())
        self.change("publish", **self.target, revision="two")
        self.assertEqual(self.status()["ingress"], both["ingress"])
        missing = self.preflight("publish", **self.target, revision="three")
        self.assertEqual(missing["state"], "blocked", missing)
        self.assertEqual(missing["code"], "unknown_endpoint")

        old_id = initial["ingress"][0]["ingress_id"]
        self.change(
            "set_ingress",
            **self.target,
            expected_revision=2,
            remove=[dict(ingress_id=old_id)],
        )
        self.assertEqual(self.matches(self.host), [])
        self.assertEqual(self.status()["ingress_revision"], 3)
        self.change("rollback", **self.target, release_id=initial["release_id"])
        self.assertEqual([r["domain"] for r in self.status()["ingress"]], [self.alias])
        self.change("undeploy", **self.target)
        self.assertEqual(self.matches(self.alias), [])
        self.assertEqual(self.active.read_bytes(), baseline)

    def test_second_deployment_cannot_claim_an_address_after_preview(self):
        another = dict(self.publish, name="secondary")
        second = self.trial.plan("publish", **another)
        self.start()
        previous = self.active.read_bytes()
        with self.assertRaisesRegex(Refusal, "domain_conflict|stale_plan"):
            self.ask("publish", second)
        blocked = self.preflight("publish", **another)
        self.assertEqual(blocked["code"], "domain_conflict")
        self.assertEqual(self.active.read_bytes(), previous)
        self.assertEqual(len(self.db.all("deployment")), 1)

    def test_infrastructure_owner_is_not_a_managed_service(self):
        self.start()
        policy = self.trial.site["environments"]["team"]["ingress"]["projects"]["demo"]
        policy["infrastructure"] = True
        policy["display_name"] = "Site Ingress"
        self.trial.write()
        blocked = self.preflight("change_runtime", **self.target, intent="stop")
        self.assertEqual(blocked["code"], "infrastructure_managed")
        allowed = self.preflight(
            "set_ingress", **self.target, add=[dict(domain=self.alias)]
        )
        self.assertEqual(allowed["state"], "ready")
        item = self.matches(self.host)[0]
        self.assertTrue(item["infrastructure"])
        self.assertEqual(item["name"], "Site Ingress")

    def test_public_probe_retry_survives_restart_without_redeploy(self):
        from manager.routing import reconcile

        self.tls.side_effect = OSError("offline")
        initial = self.start()
        self.assertEqual(initial["ingress_status"], "pending")
        self.assertEqual(initial["ingress_error"], "tls_not_ready")
        self.assertEqual(initial["health"], "healthy")
        self.probe.assert_not_called()
        approved = self.trial.plan(
            "set_ingress", **self.target, add=[dict(domain=self.alias)]
        )
        previous = self.active.read_bytes()
        count = self.docker.call_count
        ref = self.target["deployment"]
        with self.db.atomic():
            dep = self.db.get("deployment", ref)
            dep["ingress_retry_at"] = 0
            self.db.put("deployment", ref, dep)
        self.tls.side_effect = None
        with closing(self.db.reopen()) as restarted:
            reconcile(restarted)
        current = self.status()
        self.assertEqual(current["ingress_status"], "verified")
        self.assertEqual(current["ingress_revision"], initial["ingress_revision"])
        self.assertEqual(current["public_checks"][0]["business"], "passed")
        self.assertEqual(self.docker.call_count, count)
        self.assertEqual(self.active.read_bytes(), previous)
        # Updating observations alone must not make an approved plan stale.
        self.ask("set_ingress", approved)
        drain(self.db)
        self.assertEqual(self.ask("set_ingress", approved)["status"], "succeeded")

    def test_gateway_restored_if_provider_refuses_dns_commit(self):
        initial = self.start()
        previous = self.active.read_bytes()
        approved = self.trial.plan(
            "set_ingress", **self.target, add=[dict(domain=self.alias)]
        )
        self.ask("set_ingress", approved)
        with patch("providers.network.commit", side_effect=Refusal("network_rejected")):
            drain(self.db)
        result = self.ask("set_ingress", approved)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["code"], "network_rejected")
        self.assertEqual(self.active.read_bytes(), previous)
        self.assertEqual(self.status()["ingress"], initial["ingress"])
        self.assertEqual(self.matches(self.alias), [])
        self.change("set_ingress", **self.target, add=[dict(domain=self.alias)])
        self.assertEqual(self.status()["ingress_revision"], 2)

    def test_manual_gateway_drift_blocks_activation(self):
        self.start()
        approved = self.trial.plan(
            "set_ingress", **self.target, add=[dict(domain=self.alias)]
        )
        edited = self.active.read_bytes() + b"# external edit\n"
        self.active.write_bytes(edited)
        with self.assertRaisesRegex(Refusal, "gateway_drift"):
            self.ask("set_ingress", approved)
        self.assertEqual(self.active.read_bytes(), edited)

    def test_plan_replay_does_not_reapply_gateway(self):
        approved = self.trial.plan("publish", **self.publish)
        queued = self.ask("publish", approved)
        self.assertEqual(self.ask("publish", approved), queued)
        drain(self.db)
        count = self.docker.call_count
        self.assertGreater(count, 0)
        result = self.ask("publish", approved)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["operation_id"], queued["operation_id"])
        self.assertEqual(self.docker.call_count, count)

    def test_offline_stop_no_remote_plan_and_no_restart_on_probe(self):
        self.start()
        with patch("providers.network.plan", side_effect=AssertionError("no network")):
            self.change("change_runtime", **self.target, intent="stop")
        with self.assertRaisesRegex(Refusal, "not_running"):
            self.ask("healthcheck", self.target)
        self.assertNotIn("music-a:8080", self.active.read_text())

    def test_failed_stop_never_reconnects_unconfirmed_members(self):
        self.start()
        args = self.trial.plan("change_runtime", **self.target, intent="stop")
        self.ask("change_runtime", args)
        with patch("providers.runtime.action", side_effect=Refusal("provider_failed")):
            drain(self.db)
        op = self.ask("change_runtime", args)
        self.assertEqual((op["status"], op["recovery"]), ("unknown", "kept_drained"))
        self.assertNotIn("music-a:8080", self.active.read_text())
        self.assertNotIn("url", self.status()["routes"][0])

    def test_edited_foreign_slot_must_not_ride_along_another_release(self):
        self.start()
        old = self.active.read_bytes()
        self.trial.slot["units"]["server"]["upstreams"]["a"] = "changed.internal:8080"
        self.trial.write()
        other = dict(self.publish, name="secondary", ingress=[dict(domain=self.alias)])
        result = self.preflight("publish", **other)
        self.assertEqual(result.get("code"), "gateway_drift", result)
        self.assertEqual(self.active.read_bytes(), old)

    def test_approved_urls_are_separate_from_desired_names(self):
        self.tls.side_effect = OSError("offline")
        d = self.start()
        self.assertNotIn("url", d["routes"][0])
        self.tls.side_effect = None
        job = self.ask("healthcheck", self.target)
        drain(self.db)
        info = self.ask("get_operation", {"operation_id": job["operation_id"]})
        self.assertEqual(info["ingress"][0]["url"], "https://" + self.host + "/")
        self.assertEqual(info["ingress"][0]["members"], ["a","b"])
        self.assertNotIn("network_tx", info)
