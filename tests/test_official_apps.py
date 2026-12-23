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

    def args(self, kind):
        if kind == "chat":
            (self.payload / "oiapp").mkdir()
            for path in ("chat.py", "server.py", "core_db.py", "schema.sql", "oiapp/worker.py"):
                (self.payload / path).touch()
            (self.payload / "oiapp/app.yaml").write_text(
                "runtime: {command: [python, -B, -X, utf8, worker.py]}")
            (self.payload / "private.sqlite").write_text("not part of a release")
        else:
            (self.payload / "runtime").mkdir()
            exe = "runtime/oiapp-registry" + (".exe" if os.name == "nt" else "")
            (self.payload / exe).touch()
            (self.payload / "app.yaml").write_text("runtime: {command: [./" + exe + "]}")
        return Namespace(service=kind, environment="lab", revision="v1", project="project", slot="slot",
                         channel="lab", host="host", instance=None, service_name=None,
                         credential_env=None, out=self.root / "release", data_dir=self.root / "data",
                         receipt_dir=self.root / "private", oic=self.root / "oic",
                         config=self.root / "oic.yaml", user=None, ois="https://ois.example.org",
                         ca_file=None, payload=self.payload, port=7841, chat_token_file=self.token,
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
        self.assertNotIn(secret, compact([site, release]))
        payload = a.out / "source/package"
        self.assertFalse((payload / "private.sqlite").exists())
        self.assertIn("chat_runner.py", (payload / "app.yaml").read_text())
        self.assertTrue((payload / "chat_runner.py").is_file())
        svc = loads((a.out / "ois.patch.json").read_text())["services"]["chat"]
        self.assertTrue(svc["access"]["require_https"])
        self.assertEqual(len(svc["actions"]), 11)
        self.assertEqual(svc["events"][0]["source"]["app"], "loom-chat")
        slot["units"]["chat"]["config"]["operator"] = "consumer:other:READ"
        with self.assertRaisesRegex(Refusal, "official_site_mismatch"):
            runtime.config_for(site["environments"]["lab"], "slot", release)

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
        svc = loads((a.out / "ois.patch.json").read_text())["services"]
        self.assertEqual(slot["units"]["registry"]["config"]["publishers"],
                         {"consumer:registry-publish:PUB": "team"})
        self.assertEqual(len(svc["registry"]["actions"]), 6)
        self.assertEqual(len(svc["registry-publish"]["actions"]), 3)

    def test_registry_checks_live_ois_response(self):
        a = self.args("registry")
        _, slot, _ = self.setup_slot(a)
        self.assertEqual(list(loads((a.out / "ois.patch.json").read_text())["services"]), ["registry"])
        with patch.object(apps.oic, "service_call", return_value={"items": [], "source": "wrong"}):
            with self.assertRaisesRegex(Refusal, "official_site_mismatch"):
                apps.check_ready(slot)
        with patch.object(apps.oic, "service_call", side_effect=Refusal("management_rejected")), \
                patch.object(apps.time, "monotonic", side_effect=[0, 11]):
            with self.assertRaisesRegex(Refusal, "official_service_unavailable"):
                apps.check_ready(slot)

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

    def test_token_outside_release_and_data(self):
        a = self.args("chat")
        for path in (a.out, a.data_dir, a.receipt_dir):
            a.chat_token_file = path / "bad"
            with self.assertRaisesRegex(Refusal, "invalid_data_path"):
                apps.generate(a)
        self.assertFalse(a.out.exists())
