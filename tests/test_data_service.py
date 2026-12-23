"""Offline checks for the two opt-in Docker data services."""

import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from providers import data_service, runtime as rt
from sdk.contract import Refusal, compact, loads


IMAGE = "sha256:" + "a" * 64
NEXT = "sha256:" + "b" * 64


class DataService(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.data = self.root / "data"
        self.data.mkdir()
        self.secret = self.root / "password"
        self.secret.write_text("test-only-private-content", encoding="utf8")
        self.dep = dict(deployment="dep-test", project="store", environment="lab", name="primary")
        self.row, self.calls = None, []
        self.network = "true bridge lab-db"
        for method, callback in (("docker", self.docker), ("current", lambda name: self.row)):
            replacement = patch.object(rt, method, side_effect=callback)
            replacement.start()
            self.addCleanup(replacement.stop)

    def docker(self, *args, **kwargs):
        self.calls.append(args)
        op = args[0]
        if op == "image":
            return self.tagged.get(args[-1], args[-1])
        if op == "network":
            return self.network
        if op == "run":
            self.assertIsNone(self.row)
            labels = dict(args[i + 1].split("=", 1) for i, x in enumerate(args) if x == "--label")
            mounts = []
            for i, value in enumerate(args):
                if value == "--mount":
                    parts = args[i + 1].split(",")
                    mounts.append(dict(Type="bind", Source=parts[1].split("=", 1)[1],
                                       Destination=parts[2].split("=", 1)[1], RW="readonly" not in parts))
            self.row = dict(
                Name="/" + args[args.index("--name") + 1], Image=labels["loom.image"],
                Id=("%064x" % len(self.calls)), Config=dict(Labels=labels), Mounts=mounts,
                State=dict(Running=True), NetworkSettings=dict(Networks={"lab-db": {}}),
                HostConfig=dict(NetworkMode="lab-db", PortBindings={}),
            )
            return self.row["Id"]
        self.assertIn(op, ("exec", "stop", "rm", "restart", "start"))
        self.assertIn(self.row["Id"], args)
        if op == "rm":
            self.assertFalse(self.row["State"]["Running"])
            self.assertNotIn("-f", args)
            self.row = None
        elif op == "exec":
            self.assertTrue(self.row["State"]["Running"])
        else:
            self.row["State"]["Running"] = op != "stop"
        return ""

    def generate(self, engine="postgres", tag=None, image=IMAGE):
        tag = tag or ("17-alpine" if engine == "postgres" else "7.4-alpine")
        out = self.root / tag
        result = subprocess.run(
            [sys.executable, "-B", "-m", "providers.data_service", engine,
             "--environment", "lab", "--slot", "primary", "--network", "lab-db",
             "--secret-file", str(self.secret), "--data-dir", str(self.data),
             "--tag", tag, "--image-id", image, "--out", str(out),
             "--source", "approved", "--project", "store"],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, check=True,
        )
        self.assertEqual(result.stdout + result.stderr, "")
        site = loads((out / "site.patch.json").read_text(encoding="utf8"))
        self.assertNotIn("test-only-private-content", compact(site))
        self.assertNotIn("grants", site)
        self.assertEqual(site["sources"]["approved"]["official"], engine)
        return site

    def prepare(self, engine="postgres", tag=None, image=IMAGE):
        self.engine = engine
        self.site = self.generate(engine, tag, image)
        self.tagged = dict(self.site["pins"])
        self.env = self.site["environments"]["lab"]
        record = dict(project="store", source="approved", manifest="deploy/deployment.yaml")
        self.release = rt.resolve(self.site, record, self.site["sources"]["approved"]["current"])
        self.slot = rt.config_for(self.env, "primary", self.release)
        self.release["artifacts"] = rt.build(self.site, self.release)
        self.assertEqual(self.release["artifacts"], {engine: image})
        self.assertNotIn(str(self.root), compact(self.release))
        self.assertNotIn("test-only-private-content", compact(self.release))

    def action(self, op, release=None):
        rt.action(self.site, self.slot, self.dep, release or self.release, self.engine, op, "key")

    def test_generated_templates_publish_probe_stop_and_reuse_storage(self):
        marker = self.data / "marker"
        marker.write_text("retained", encoding="utf8")
        for engine in ("postgres", "redis"):
            with self.subTest(engine=engine):
                self.prepare(engine)
                self.calls.clear()
                for op in ("apply", "apply", "probe", "restart", "stop", "start"):
                    self.action(op)
                run, = [args for args in self.calls if args[0] == "run"]
                self.assertNotIn("-p", run)
                self.assertIn(IMAGE, run)
                self.assertEqual(run[run.index("--pull") + 1], "never")
                self.assertEqual(run[run.index("--network") + 1], "lab-db")
                self.assertEqual(run[run.index("--network-alias") + 1], engine)
                self.assertEqual(self.row["Mounts"], [
                    dict(Type="bind", Source=str(self.data), Destination=data_service.DATA[engine], RW=True),
                    dict(Type="bind", Source=str(self.secret), Destination=data_service.SECRET[engine], RW=False),
                ])
                probes = [args for args in self.calls if args[0] == "exec"]
                self.assertEqual(len(probes), 5)
                if engine == "postgres":
                    self.assertIn("POSTGRES_PASSWORD_FILE=/run/pg-password", run)
                    self.assertIn("pg_isready", probes[0])
                else:
                    self.assertIn("redis-server", run)
                    self.assertIn("--appendonly", run)
                    self.assertIn("redis-cli", probes[0][-1])
                    self.assertIn("PONG", probes[0][-1])
                self.action("undeploy")
                self.assertIsNone(self.row)
                self.assertEqual(marker.read_text(encoding="utf8"), "retained")
                self.assertNotIn("test-only-private-content", compact(self.calls))

    def test_owned_container_replaced_only_on_apply_and_recoverable(self):
        self.prepare()
        self.action("apply")
        before = self.release
        self.prepare(tag="17.12-alpine", image=NEXT)
        self.site["pins"]["postgres:17-alpine"] = IMAGE
        with self.assertRaisesRegex(Refusal, "wrong_image"):
            self.action("restart")
        self.assertEqual(self.row["Image"], IMAGE)
        self.action("apply")
        self.assertEqual(self.row["Image"], NEXT)
        self.action("apply", before)
        self.assertEqual(self.row["Image"], IMAGE)
        self.assertEqual([c[0] for c in self.calls if c[0] in ("stop", "rm", "run")],
                         ["run", "stop", "rm", "run", "stop", "rm", "run"])

    def test_explicit_approval_fixed_image_and_manifest_only(self):
        self.prepare()
        with self.assertRaisesRegex(Refusal, "data_source_mismatch"):
            rt.config_for(self.env, "primary", dict(self.release, official="redis"))
        for change in (dict(github=True), dict(official="other")):
            with patch.dict(self.site["sources"]["approved"], change):
                with self.assertRaisesRegex(Refusal, "data_source_mismatch"):
                    self.action("apply")
        item = self.release["spec"]["document"]["artifacts"]["postgres"]
        for change in (dict(image="other"), dict(source="project")):
            with patch.dict(item, change), self.assertRaisesRegex(Refusal, "invalid_data_manifest"):
                rt.config_for(self.env, "primary", self.release)
        with self.assertRaisesRegex(Refusal, "unsupported_database_version"):
            data_service.document("postgres", "store", "18-alpine")
        self.tagged["postgres:17-alpine"] = NEXT
        with self.assertRaisesRegex(Refusal, "image_changed"):
            rt.build(self.site, self.release)
        self.site["pins"].clear()
        with self.assertRaisesRegex(Refusal, "image_changed"):
            self.action("apply")
        self.assertFalse(any(c[0] == "run" for c in self.calls))

    def test_database_can_be_pinned_by_repository_digest_without_tagging(self):
        self.prepare()
        revision = self.site["sources"]["approved"]["revisions"]["17-alpine"]
        ref = "postgres@sha256:" + "b" * 64
        self.tagged = {ref: IMAGE}
        record = dict(project="store", source="approved", manifest="deploy/deployment.yaml")
        revision["image_ref"] = ref
        release = rt.resolve(self.site, record, "17-alpine")
        self.assertEqual(rt.build(self.site, release), {"postgres": IMAGE})
        self.tagged[ref] = NEXT
        with self.assertRaisesRegex(Refusal, "image_changed"):
            rt.build(self.site, release)
        revision["image_ref"] = "redis@sha256:" + "b" * 64
        with self.assertRaisesRegex(Refusal, "bad_image"):
            rt.resolve(self.site, record, "17-alpine")

    def test_unsafe_paths_and_networks_refused_before_run(self):
        self.prepare()
        conf = self.slot["units"]["postgres"]
        nested = self.data / "nested"
        nested.touch()
        for path in (str(nested), "relative", str(self.root / "missing"), str(self.secret) + ",rw"):
            with patch.dict(conf, secret_file=path), self.assertRaisesRegex(Refusal, "invalid_data_path"):
                rt.config_for(self.env, "primary", self.release)
        for network in ("false bridge lab-db", "true bridge other", "true host lab-db"):
            self.network = network
            with self.assertRaisesRegex(Refusal, "invalid_data_network"):
                self.action("apply")
        peer = deepcopy(self.slot)
        peer["units"]["postgres"]["network"] = "other"
        with patch.dict(self.env["slots"], extra=peer), self.assertRaisesRegex(
            Refusal, "overlapping_data_paths"
        ):
            self.action("apply")
        self.site["github"] = dict(lab=dict(slots=[dict(network="lab-db")]))
        with self.assertRaisesRegex(Refusal, "shared_data_network"):
            self.action("apply")
        self.assertFalse(any(c[0] == "run" for c in self.calls))

    def test_drift_never_touches_foreign_container_or_exposes_a_port(self):
        self.prepare("redis")
        self.action("apply")
        self.calls.clear()
        for target, change, reason in [
            (self.row["Config"]["Labels"], {"loom.owner": "other"}, "foreign_container"),
            (self.row["HostConfig"], dict(PublishAllPorts=True), "data_network_changed"),
            (self.row["NetworkSettings"]["Networks"], dict(other={}), "data_network_changed"),
            (self.row["Mounts"][1], dict(RW=True), "data_mount_changed"),
        ]:
            with patch.dict(target, change), self.assertRaisesRegex(Refusal, reason):
                self.action("undeploy")
        self.assertFalse(self.calls)

    def test_probe_timeout_and_unknown_outcomes(self):
        for failure, code in (("provider_failed", "health_failed"), ("outcome_unknown", "outcome_unknown")):
            with patch.object(rt, "docker", side_effect=Refusal(failure)) as docker, \
                 patch.object(data_service.time, "monotonic", side_effect=[0, 61]), \
                 self.assertRaisesRegex(Refusal, code):
                data_service._probe("redis", "container")
            docker.assert_called_once()
