import shutil
import ssl
import subprocess
import tempfile
import threading
import unittest
from contextlib import contextmanager
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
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
            mounts = []
            for index, item in enumerate(args):
                if item == "--mount":
                    parts = args[index + 1].split(",")
                    opts = dict(p.split("=", 1) for p in parts if "=" in p)
                    mounts.append(dict(Type=opts["type"], Source=opts["source"],
                                       Destination=opts["target"], RW="readonly" not in parts))
            self.seq += 1
            row = dict(
                Id=f"{self.seq:064x}", Name="/" + name, Config=dict(Labels=labels),
                Image=args[-1], State=dict(Running=True), Mounts=mounts,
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

    def test_internal_network_without_host_bindings(self):
        self.conf.update(internal=True, restricted=True, members=[dict(name="blue")])
        slot, = replicas._slots(self.site, self.dep, "web", self.conf, self.shape)
        with patch.object(replicas.rt, "docker", return_value="true bridge team-other"):
            with self.assertRaisesRegex(Refusal, "invalid_replica_network"):
                replicas._create(slot, A)
        with patch.object(replicas.rt, "docker", side_effect=["true bridge polaris-b-apps", "id"]) as run:
            self.assertEqual(replicas._create(slot, A), "id")
            self.assertNotIn("-p", run.call_args.args)
            self.assertIn("--memory", run.call_args.args)
        network = dict(IPAddress="172.28.0.3")
        row = dict(NetworkSettings=dict(Networks={self.conf["network"]: network}))
        with patch("providers.replicas.http.client.HTTPConnection") as client:
            client.return_value.getresponse.return_value.status = 200
            replicas._internal_probe(row, slot)
            client.assert_called_once_with("172.28.0.3", 80, timeout=1)
            client.return_value.request.assert_called_once_with("GET", "/ready")
            for ip in ("127.0.0.1", "169.254.169.254", "example.com"):
                network["IPAddress"] = ip
                with self.assertRaisesRegex(Refusal, "invalid_probe"):
                    replicas._internal_probe(row, slot)
            self.assertEqual(client.call_count, 1)
            row["NetworkSettings"]["Networks"]["other"] = {}
            with self.assertRaisesRegex(Refusal, "replica_slot_changed"):
                replicas._internal_probe(row, slot)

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

    def test_site_mounts_member_overrides_and_rollback(self):
        with tempfile.TemporaryDirectory() as root:
            cfg, other, data = (Path(root) / name for name in ("shared", "green", "state"))
            for folder in (cfg, other, data):
                folder.mkdir()
            self.conf["config_dir"] = str(cfg)
            self.conf["members"][1].update(config_dir=str(other), data_dir=str(data))
            self.action("apply")
            blue, green = self.rows.values()
            self.assertEqual(blue["Mounts"], [
                dict(Type="bind", Source=str(cfg), Destination="/run/loom", RW=False)])
            self.assertEqual(green["Mounts"], [
                dict(Type="bind", Source=str(other), Destination="/run/loom", RW=False),
                dict(Type="bind", Source=str(data), Destination="/var/lib/loom", RW=True)])
            self.fail = "green"
            with self.assertRaisesRegex(Refusal, "health_failed"):
                self.action("apply", B)
            restored = self.rows[green["Name"][1:]]
            self.assertEqual(restored["Image"], A)
            self.assertEqual(restored["Mounts"], green["Mounts"])

    def test_mount_changes_refused_before_any_write(self):
        with tempfile.TemporaryDirectory() as root:
            self.conf["config_dir"] = root
            self.action("apply")
            self.calls.clear()
            green = self.rows[self.backends()["green"].split(":")[0]]
            bind = green["Mounts"][0]
            for actual in ([], [dict(bind, RW=True)], [dict(bind, Source="/other")],
                           [dict(bind, Type="volume")], [bind, dict(bind, Destination="/other")]):
                green["Mounts"] = actual
                for op in ("apply", "stop", "undeploy", "restart"):
                    with self.assertRaisesRegex(Refusal, "replica_mount_changed"):
                        self.action(op, B)
                    self.assertFalse(self.calls)

    def test_invalid_mounts_and_tls_refused_before_any_write(self):
        with tempfile.TemporaryDirectory() as root:
            sub = Path(root) / "state"
            sub.mkdir()
            bad = Path(root) / "bad.pem"
            bad.write_text("invalid")
            for value in ("relative", root + ",readonly", str(Path(root) / "missing"), str(bad)):
                self.conf["members"][1]["config_dir"] = value
                with self.assertRaisesRegex(Refusal, "invalid_replica_directory"):
                    self.action("apply")
            self.conf["members"][1].update(config_dir=str(sub), data_dir=root)
            with self.assertRaisesRegex(Refusal, "overlapping_replica_directories"):
                self.action("apply")
            self.conf["members"][1].pop("config_dir")
            self.conf["members"][0]["data_dir"] = root
            with self.assertRaisesRegex(Refusal, "overlapping_replica_directories"):
                self.action("apply")
            self.shape["protocol"] = "https"
            for value in (None, "relative", str(bad)):
                self.conf["probe_ca"] = value
                with self.assertRaisesRegex(Refusal, "invalid_probe_ca"):
                    self.action("apply")
            self.assertFalse(self.calls)

    def test_https_slots_require_site_ca(self):
        ca = str(Path.cwd() / "test-ca.pem")
        self.conf["probe_ca"] = ca
        self.shape["protocol"] = "https"
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with patch.object(ssl, "create_default_context", return_value=tls) as load, \
             patch.object(replicas.rt, "probe") as probe:
            self.action("apply")
            load.assert_called_once_with(cafile=ca)
            self.assertEqual(probe.call_count, 2)
            for port in (18901, 18902):
                probe.assert_any_call(f"https://127.0.0.1:{port}/ready", 12, tls=tls)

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


@unittest.skipUnless(shutil.which("openssl"), "local openssl needed for ephemeral certificates")
class ReplicaTLS(unittest.TestCase):
    def test_https_verify_ip_and_ca(self):
        class Health(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass

        with tempfile.TemporaryDirectory() as root, HTTPServer(("127.0.0.1", 0), Health) as server:
            def cert(name, addr):
                pem, key = Path(root) / (name + ".pem"), Path(root) / (name + ".key")
                subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                                "-days", "1", "-keyout", key, "-out", pem, "-subj", "/CN=test",
                                "-addext", "subjectAltName=IP:" + addr], capture_output=True, check=True)
                return pem, key

            trusted, key = cert("trusted", "127.0.0.1")
            wrong_ip, other = cert("wrong-ip", "127.0.0.2")
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(trusted, key)
            server.socket = ctx.wrap_socket(server.socket, server_side=True)
            url = f"https://127.0.0.1:{server.server_port}/ready"
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                good = replicas._probe_tls({"probe_ca": str(trusted)})
                bad = replicas._probe_tls({"probe_ca": str(wrong_ip)})
                replicas.rt.probe(url, 0, tls=good)
                with self.assertRaisesRegex(Refusal, "health_failed"):
                    replicas.rt.probe(url, 0, tls=bad)
                ctx.load_cert_chain(wrong_ip, other)
                with self.assertRaisesRegex(Refusal, "health_failed"):
                    replicas.rt.probe(url, 0, tls=bad)
            finally:
                server.shutdown()
                worker.join()
