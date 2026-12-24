"""Template and runtime boundaries for the two official OIC-backed services."""

from argparse import Namespace
from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from providers import official_apps as apps, runtime
from sdk.contract import Refusal, compact, loads


class OfficialApps(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.payload = self.root / "payload"
        self.payload.mkdir()
        (self.root / "oic").touch()
        (self.root / "oic.yaml").touch()
        self.token = self.root / "chat.token"
        self.database = self.root / "postgres.url"
        self.redis = self.root / "redis.url"

    def args(self, kind):
        if kind == "chat":
            (self.payload / "oiapp").mkdir()
            for path in ("chat.py", "server.py", "event_bus.py", "schema.sql", "oiapp/worker.py", "requirements.txt"):
                (self.payload / path).touch()
            self.database.write_text("postgresql://example.invalid/test")
            self.redis.write_text("redis://example.invalid/0")
            self.database.chmod(0o600)
            self.redis.chmod(0o600)
            (self.payload / "oiapp/app.yaml").write_text(
                "runtime: {command: [python, -B, -X, utf8, worker.py]}")
            (self.payload / "private.sqlite").write_text("not part of a release")
        else:
            (self.payload / "runtime").mkdir()
            exe = "runtime/oiapp-registry" + (".exe" if os.name == "nt" else "")
            (self.payload / exe).touch()
            (self.payload / "app.yaml").write_text("runtime: {command: [./" + exe + "]}")
        return Namespace(service=kind, environment="lab", revision="v1", project="project", slot="slot",
                         channel="lab", host="host", instance=None,
                         credential_env=None, out=self.root / "release", data_dir=self.root / "data",
                         receipt_dir=self.root / "private", oic=self.root / "oic",
                         config=self.root / "oic.yaml", user=None, ois="https://ois.example.org",
                         ca_file=None, payload=self.payload, port=7841, chat_token_file=self.token,
                         database_url_file=self.database, redis_url_file=self.redis, redis_stream="loom:lab:events",
                         issuer=None, subject="one", publisher=None, publisher_env="PUB",
                         artifact_origin=None, registry_source=None)

    def setup_slot(self, args):
        site = apps.generate(args)
        release = runtime.resolve(site, dict(source="project-src", project="project",
                                              manifest="deploy/deployment.yaml"), "v1")
        release["artifacts"] = runtime.build(site, release)
        env = site["environments"]["lab"]
        slot = runtime.config_for(env, "slot", release)
        return site, slot, release

    def test_chat_package_contains_only_code_and_pinned_binding(self):
        a = self.args("chat")
        site, slot, release = self.setup_slot(a)
        secret = self.token.read_text().strip()
        self.assertEqual(len(secret), 64)
        cfg = slot["units"]["chat"]["config"]
        self.assertNotIn("db", cfg)
        self.assertEqual(cfg["database_url_file"], str(self.database))
        self.assertEqual(cfg["redis_url_file"], str(self.redis))
        self.assertEqual(cfg["redis_stream"], "loom:lab:events")
        payload = a.out / "source/package"
        self.assertEqual({file.name for file in payload.iterdir()},
                         {"app.yaml", "chat_runner.py", "server.py", "chat.py", "event_bus.py",
                          "schema.sql", "worker.py", "requirements.txt"})
        for value in (secret, self.database.read_text(), self.redis.read_text()):
            self.assertNotIn(value, compact([site, release]))
            for file in a.out.rglob("*"):
                if file.is_file():
                    self.assertNotIn(value, file.read_text(encoding="utf8"))
        self.assertIn("chat_runner.py", (payload / "app.yaml").read_text())
        self.assertTrue((payload / "chat_runner.py").is_file())
        svc = loads((a.out / "ois.patch.json").read_text())["instance_grants"][0]
        self.assertTrue(svc["access"]["require_https"])
        self.assertEqual(len(svc["actions"]), 11)
        self.assertEqual(svc["app"], "loom-chat")
        slot["units"]["chat"]["config"]["operator"] = "consumer:other:READ"
        with self.assertRaisesRegex(Refusal, "official_site_mismatch"):
            runtime.config_for(site["environments"]["lab"], "slot", release)

    def test_chat_requires_private_external_files_and_explicit_stream(self):
        a = self.args("chat")
        for key in ("chat_token_file", "database_url_file", "redis_url_file"):
            for bad in ("relative", a.out / "bad", a.data_dir / "bad", a.receipt_dir / "bad",
                        a.payload / "bad"):
                with patch.object(a, key, bad), self.assertRaisesRegex(Refusal, "invalid_data_path"):
                    apps.generate(a)
        with patch.object(a, "redis_url_file", self.database), self.assertRaisesRegex(Refusal, "invalid_data_path"):
            apps.generate(a)
        for bad in ("", " ", "redis://example.invalid"):
            with patch.object(a, "redis_stream", bad), self.assertRaisesRegex(Refusal, "invalid_redis_stream"):
                apps.generate(a)
        with patch.object(a, "redis_url_file", self.root / "missing"), self.assertRaisesRegex(Refusal, "official_secret_missing"):
            apps.generate(a)
        self.assertFalse(a.out.exists())
        site, slot, release = self.setup_slot(a)
        cfg = slot["units"]["chat"]["config"]
        with patch.dict(cfg, database_url="forbidden"), self.assertRaisesRegex(Refusal, "official_site_mismatch"):
            apps.validate(slot, release)
        with patch.dict(cfg, redis_url_file="relative"), self.assertRaisesRegex(Refusal, "invalid_data_path"):
            apps.validate(slot, release)
        self.database.unlink()
        dep = dict(environment="lab", name="slot")
        with patch.dict(os.environ, LOOM_CHAT_SERVICE="unit-test"), self.assertRaisesRegex(Refusal, "official_secret_missing"):
            apps.before_action(site, slot, dep, release, "restart")

    def test_old_chat_state_blocks_generation_and_launch_but_not_shutdown(self):
        a = self.args("chat")
        a.data_dir.mkdir()
        for name in ("chat.sqlite", "coverage.sqlite", "chat.sqlite-wal", "coverage.sqlite-shm"):
            old = a.data_dir / name
            old.write_bytes(b"keep me")
            with self.assertRaisesRegex(Refusal, "chat_migration_required"):
                apps.generate(a)
            self.assertEqual(old.read_bytes(), b"keep me")
            old.unlink()
        site, slot, release = self.setup_slot(a)
        dep = dict(environment="lab", name="slot")
        with patch.dict(os.environ, LOOM_CHAT_SERVICE="unit-test"):
            old = a.data_dir / "chat.sqlite"
            old.touch()
            for intent in ("apply", "start", "restart"):
                with self.assertRaisesRegex(Refusal, "chat_migration_required"):
                    apps.before_action(site, slot, dep, release, intent)
            old.unlink()
            apps.before_action(site, slot, dep, release, "start")
            cfg = slot["units"]["chat"]["config"]
            for key in ("database_url_file", "redis_url_file", "redis_stream"):
                del cfg[key]
            cfg["db"] = str(a.data_dir / "coverage.sqlite")
            for intent in ("stop", "undeploy"):
                apps.before_action(site, slot, dep, release, intent)
            with self.assertRaisesRegex(Refusal, "chat_migration_required"):
                apps.before_action(site, slot, dep, release, "start")

    def test_registry_write_access_is_separate(self):
        a = self.args("registry")
        a.publisher = "team"
        with self.assertRaisesRegex(Refusal, "publisher_origin_required"):
            apps.generate(a)
        a.artifact_origin = ["https://store.example.org"]
        a.publisher_env = "LOOM_REGISTRY_SERVICE"
        with self.assertRaisesRegex(Refusal, "invalid_token_env"):
            apps.generate(a)
        a.publisher_env = "PUB"
        _, slot, _ = self.setup_slot(a)
        svc = loads((a.out / "ois.patch.json").read_text())["instance_grants"]
        self.assertEqual(slot["units"]["registry"]["config"]["publishers"],
                         {f"consumer:{slot['consumer']['instance_ref']}:PUB": "team"})
        self.assertEqual(len(svc[0]["actions"]), 6)
        self.assertEqual(len(svc[1]["actions"]), 3)

    def test_registry_checks_live_ois_response(self):
        a = self.args("registry")
        _, slot, _ = self.setup_slot(a)
        self.assertEqual([g["app"] for g in loads((a.out / "ois.patch.json").read_text())["instance_grants"]], ["registry"])
        with patch.object(apps.oic, "instance_call", return_value={"items": [], "source": "wrong"}):
            with self.assertRaisesRegex(Refusal, "official_site_mismatch"):
                apps.check_ready(slot)
        with patch.object(apps.oic, "instance_call", side_effect=Refusal("management_rejected")), \
                patch.object(apps.time, "monotonic", side_effect=[0, 11]):
            with self.assertRaisesRegex(Refusal, "official_service_unavailable"):
                apps.check_ready(slot)

    def test_chat_requires_relay_health_as_well_as_ois(self):
        _, slot, _ = self.setup_slot(self.args("chat"))
        with patch.object(apps.oic, "instance_call", return_value={"scopes": []}) as call, \
                patch.object(runtime, "probe") as health:
            health.side_effect = Refusal("health_failed")
            with self.assertRaisesRegex(Refusal, "health_failed"):
                apps.check_ready(slot)
            call.assert_not_called()
            health.side_effect = None
            apps.check_ready(slot)
            health.assert_called_with("http://127.0.0.1:7841/health", wait=10)
            self.assertEqual(call.call_args.args[3], "list_scopes")

    def test_refuses_wrong_origin_missing_secret_and_shared_paths(self):
        a = self.args("chat")
        a.ois = "http://ois.example.org"
        with self.assertRaisesRegex(Refusal, "invalid_management_origin"):
            apps.generate(a)
        a.ois = "https://ois.example.org"
        site, slot, release = self.setup_slot(a)
        dep = dict(environment="lab", name="slot")
        with patch.dict(os.environ, {"LOOM_CHAT_SERVICE": "unit-test"}):
            other = deepcopy(slot)
            site["environments"]["lab"]["slots"]["other"] = other
            with self.assertRaisesRegex(Refusal, "overlapping_data_paths"):
                apps.before_action(site, slot, dep, release, "apply")
            other["data"] = {}
            with self.assertRaisesRegex(Refusal, "official_site_mismatch"):
                apps.before_action(site, slot, dep, release, "apply")
            self.token.unlink()
            with self.assertRaisesRegex(Refusal, "official_secret_missing"):
                apps.before_action(site, slot, dep, release, "apply")
            apps.before_action(site, slot, dep, release, "stop")
