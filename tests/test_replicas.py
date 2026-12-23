import unittest
from contextlib import contextmanager
from copy import deepcopy
from unittest.mock import patch

from providers import gateway, replicas
from sdk.contract import Refusal


A = "sha256:" + "a" * 64
B = "sha256:" + "b" * 64


class Replicas(unittest.TestCase):
    def setUp(self):
        self.site = {"network": {"namespace": "polaris-b", "gateway": {"container": "polaris-b-gw"}}}
        self.dep = dict(deployment="dep-test", environment="testing", project="example")
        self.conf = dict(network="polaris-b-apps",
                         members=[dict(name="blue", port=18901), dict(name="green", port=18902)])
        self.shape = dict(unit="web", protocol="http", port=80, health="/ready")
        self.rows, self.calls, self.seq = {}, [], 0
        self.fail = None
        for module, action, stub in [
            (replicas.rt, "docker", self.docker), (replicas.rt, "probe", self.probe),
            (replicas.rt, "current", lambda name: deepcopy(self.rows.get(name))),
            (gateway, "drain", self.drain),
        ]:
            patcher = patch.object(module, action, stub)
            patcher.start()
            self.addCleanup(patcher.stop)

    def docker(self, op, *args):
        if op == "run":
            self.assertEqual(args[args.index("--network") + 1], self.conf["network"])
            self.assertEqual(args[args.index("--pull") + 1], "never")
            name = args[args.index("--name") + 1]
            host, port, target = args[args.index("-p") + 1].split(":")
            self.assertEqual(host, "127.0.0.1")
            self.assertNotIn(name, self.rows)
            labels = dict(args[i + 1].split("=") for i, arg in enumerate(args) if arg == "--label")
            self.assertEqual(labels["loom.deployment"], name)
            self.seq += 1
            row = dict(
                Id=f"{self.seq:064x}", Name="/" + name, Config=dict(Labels=labels),
                Image=args[-1], State=dict(Running=True),
                HostConfig=dict(NetworkMode=self.conf["network"],
                                PortBindings={target + "/tcp": [dict(HostIp=host, HostPort=port)]}),
            )
            self.rows[name] = row
        else:
            row = next(r for r in self.rows.values() if r["Id"] == args[-1])
            name = row["Name"][1:]
            self.assertIn(op, ("rm", "start", "stop", "restart"))
            if op == "rm":
                del self.rows[name]
            else:
                row["State"]["Running"] = op != "stop"
        self.calls.append((op, name.split("-")[-1]))
        return row["Id"]

    def probe(self, url, wait):
        self.assertEqual(wait, 12)
        member = {"http://127.0.0.1:18901/ready": "blue",
                  "http://127.0.0.1:18902/ready": "green"}[url]
        self.calls.append(("probe", member))
        if member == self.fail:
            self.fail = None
            raise Refusal("health_failed")

    @contextmanager
    def drain(self, config, address):
        self.assertEqual(config, self.site["network"]["gateway"])
        member = address.split("-")[-1].split(":")[0]
        self.calls.append(("drain", member))
        try:
            yield
        finally:
            self.calls.append(("restore", member))

    def action(self, op, image=A):
        replicas.action(self.site, self.dep, "web", self.conf, op, image, self.shape)

    def backends(self):
        return replicas.backends(self.site, self.dep, "web", self.conf, self.shape)

    def test_roll_restart_stop_resume_scale_probe_undeploy(self):
        records = self.backends()
        self.assertEqual(list(records), ["blue", "green"])
        self.assertTrue(all(s.startswith("polaris-b-") and s.endswith(":80") for s in records.values()))
        self.action("apply")
        self.assertEqual(len(self.rows), 2)
        self.calls.clear()
        self.action("apply", B)
        cycle = ("drain", "rm", "run", "probe", "restore")
        self.assertEqual(self.calls, [(op, slot) for slot in records for op in cycle])
        self.assertEqual(records, self.backends())
        self.calls.clear()
        self.action("restart", B)
        cycle = ("drain", "restart", "probe", "restore")
        self.assertEqual(self.calls, [(op, slot) for slot in records for op in cycle])
        self.calls.clear()
        self.action("probe", B)
        replicas.verify(self.site, self.dep, "web", self.conf, self.shape)
        self.assertEqual(self.calls, [("probe", slot) for slot in records] * 2)
        self.dep["replicas"] = 1
        self.action("scale", B)
        self.assertEqual(list(self.backends()), ["blue"])
        self.assertEqual(len(self.rows), 1)
        self.dep["replicas"] = 2
        self.action("scale", B)
        self.assertEqual(len(self.rows), 2)
        self.action("stop", B)
        with self.assertRaisesRegex(Refusal, "health_failed"):
            self.action("probe", B)
        self.action("start", B)
        self.action("probe", B)
        self.action("undeploy", B)
        self.assertFalse(self.rows)

    def test_failed_roll_restores_old_member_and_leaves_peer_running(self):
        self.action("apply")
        before = deepcopy(self.rows)
        self.calls.clear()
        self.fail = "blue"
        with self.assertRaisesRegex(Refusal, "health_failed"):
            self.action("apply", B)
        self.assertEqual(self.calls, [(op, "blue") for op in (
            "drain", "rm", "run", "probe", "rm", "run", "probe", "restore")])
        green = self.backends()["green"].split(":")[0]
        self.assertEqual(self.rows[green], before[green])
        self.action("probe", A)

    def test_foreign_peer_is_rejected_before_any_write(self):
        self.action("apply")
        self.calls.clear()
        green = self.backends()["green"].split(":")[0]
        self.rows[green]["Config"]["Labels"]["loom.namespace"] = "polaris-a"
        for op in ("apply", "stop", "undeploy", "restart"):
            with self.assertRaisesRegex(Refusal, "foreign_container"):
                self.action(op, B)
            self.assertFalse(self.calls)

    def test_preflight(self):
        for bad in [
            dict(network="polaris-a-apps"), dict(container_port=1234),
            dict(members=[{"name": "a", "port": 123}] * 2),
            dict(members=[{"name": "a", "port": 0}]),
            dict(members=[{"name": "evil;whoami", "port": 123}]),
            dict(members=[]),
        ]:
            with self.subTest(bad=bad), self.assertRaises(Refusal):
                replicas.action(self.site, self.dep, "web", dict(self.conf, **bad),
                                "apply", A, self.shape)
        self.dep["replicas"] = 3
        with self.assertRaisesRegex(Refusal, "scale_unsupported"):
            self.action("scale")
        self.assertFalse(self.calls)
