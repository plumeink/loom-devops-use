"""Offline tests for local package ownership and the OIC command boundary."""

import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from providers import local_oic
from sdk.contract import Refusal, compact, digest, loads
from sdk.manifest import snapshot


class LocalOIC(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.local = dict(binary=str(self.root / "oic"), config=str(self.root / "oic.yaml"),
                          host="lab", channel="lab", state_dir=str(self.root / "receipts"))
        self.conf = dict(provider="oic", local=self.local, package="registry", instance="reader",
                         releases={}, config=dict(source="private-config", state_dir=str(self.root / "data")))
        self.version = self.release("1")
        self.view, self.row, self.effects = None, None, []
        self.host = dict(host_id="lab", channel_id="lab", connected=True)
        self.override = {}
        self.exact_absence = True
        self.package_queries = 0
        self.status_identity = "service"
        self.lost = ""
        self.failed_run = False
        self.service_changes = False
        self.preview_instances = False
        self.preview_revision = ""
        cli = patch.object(local_oic.subprocess, "run", side_effect=self.command)
        self.cli = cli.start()
        self.addCleanup(cli.stop)

    def release(self, version):
        folder = self.root / version
        folder.mkdir()
        path = folder / "app.yaml"
        path.write_text(version)
        key = snapshot(folder)
        self.conf["releases"][key] = str(path)
        return key

    def command(self, argv, *, input, timeout, capture_output, env, cwd, **kw):
        self.assertEqual(argv[:5], [self.local["binary"], "--config", self.local["config"],
                                    "--json", "--non-interactive"])
        self.assertEqual(cwd, self.root)
        self.assertNotIn("private-config", str(argv))
        self.assertNotIn("LOOM_DEVOPS_DATABASE_URL", env)
        self.assertNotIn("SERVICE_TOKEN", env)
        self.assertLessEqual(timeout, 60)
        self.assertTrue(capture_output)
        cmd, *args = argv[5:]
        if cmd != "run":
            self.assertEqual(input, b"")
        if cmd == "status":
            out = dict({self.status_identity: "oic"}, running=True, status=self.host)
        elif cmd == "packages":
            self.package_queries += 1
            out = dict(apps=[], bundles=[])
        elif cmd == "inspect":
            if self.view is None:
                message = ("NOT_FOUND: package not installed" if self.exact_absence
                           else "provider unavailable")
                error = dict(code="OIC_CLI_ERROR", message=f'local control: {{"error":"{message}"}}')
                return subprocess.CompletedProcess(
                    argv, 1, stderr=compact(dict(error=error)).encode())
            out = dict(self.view, instances=[self.row] if self.row else [],
                       references=["reader"] if self.row else [])
            out.update(self.override)
        elif cmd == "app" and args[0] == "inspect":
            if not self.row:
                error = dict(code="OIC_CLI_ERROR", message='local control: {"error":"instance not found"}')
                return subprocess.CompletedProcess(argv, 1, stderr=compact(dict(error=error)).encode())
            out = self.row
        elif cmd in ("install", "upgrade"):
            if cmd == "upgrade":
                self.assertEqual(args.pop(0), "registry")
            path = args[0]
            sha = digest(["oic-tree", path])
            pkg = dict(name="registry", source=path, sha256=sha)
            out = dict(host="lab", channel="lab", bundle="", sha256=sha,
                       packages=[pkg], instances=[], installed=False)
            if args[1:] == ["--dry-run"]:
                if self.preview_instances and self.row:
                    out["instances"] = [dict(
                        self.row, revision=self.preview_revision or self.row["revision"],
                    )]
            else:
                self.assertEqual(args[1:], ["--sha256", sha])
                self.assertFalse(self.row and self.row["autostart"])
                self.view, out["installed"] = pkg, True
                if self.service_changes:
                    self.view["service"] = dict(name="registry", actions=["two"], auto_publish=False)
                self.effects.append(cmd)
        elif cmd == "uninstall":
            self.assertIsNone(self.row)
            self.effects.append(cmd)
            self.view, out = None, dict(uninstalled="registry")
        elif cmd == "app" and args == ["remove", "reader"]:
            self.assertFalse(self.row["autostart"])
            self.effects.append("remove")
            self.row, out = None, dict(removed="reader")
        else:
            if cmd == "run":
                self.assertEqual(args, ["registry", "--name", "reader", "--input", "-"])
                self.assertEqual(loads(input), self.conf["config"])
                self.row = dict(package="registry", instance_id="reader", owner="local",
                                service=self.view.get("service"))
            else:
                self.assertEqual(cmd, "app")
                cmd, name = args
                self.assertEqual(name, "reader")
                self.assertIn(cmd, ("start", "stop"))
            self.effects.append(cmd)
            active = cmd != "stop"
            self.row.update(revision=digest(self.effects), autostart=active,
                            ready=active, registered=active, published=False)
            if cmd == "run" and self.failed_run:
                # Captured with the Registry package and an invalid relative state_dir.
                names = "search_packages get_package list_versions resolve_package search_bundles get_bundle publish_package publish_bundle"
                self.row.update(
                    ready=False, registered=False,
                    exports=dict(actions=names.split()),
                    revision="f0bc6c1a18a3317507fb72cbc089f5785f4ebd4f3c9fb05e0a8b606394de750c",
                )
                return subprocess.CompletedProcess(argv, 1, stderr=b"worker failed")
            out = self.row
        if self.lost == cmd and "--dry-run" not in args:
            self.lost = ""
            raise subprocess.TimeoutExpired(argv, 35)
        return subprocess.CompletedProcess(argv, 0, stdout=compact(out).encode())

    def action(self, intent="apply", version=None):
        local_oic.reconcile(self.conf, intent, "registry", version or self.version)

    def test_install_probe_restart_upgrade_rollback_and_remove(self):
        with patch.dict(os.environ, SERVICE_TOKEN="s", LOOM_DEVOPS_DATABASE_URL="private"):
            for intent in ("apply", "apply", "probe", "stop", "stop", "start", "restart"):
                self.action(intent)
        self.assertEqual(self.effects, ["install", "run", "stop", "start", "stop", "start"])
        receipt, = Path(self.local["state_dir"]).glob("*.json")
        self.assertNotIn("private-config", receipt.read_text())
        new = self.release("2")
        with self.assertRaisesRegex(Refusal, "package_changed"):
            self.action("start", new)
        self.action("apply", new)
        self.action()
        self.assertEqual(self.effects[-6:], ["stop", "upgrade", "start"] * 2)
        self.action("undeploy")
        self.action("undeploy")
        self.assertEqual(self.effects[-3:], ["stop", "remove", "uninstall"])
        self.assertEqual(self.package_queries, 0)
        self.assertFalse(receipt.exists())

    def test_missing_package_requires_the_exact_cli_negative(self):
        self.exact_absence = False
        with self.assertRaisesRegex(Refusal, "^provider_failed$"):
            self.action()
        self.assertEqual(self.effects, [])
        self.assertEqual(self.package_queries, 0)

    def test_exact_negative_lookups_distinguish_packages_from_bundles(self):
        package = compact(dict(error=dict(
            code="OIC_CLI_ERROR",
            message='local control: {"error":"NOT_FOUND: package not installed"}',
        ))).encode()
        bundle = compact(dict(error=dict(
            code="OIC_CLI_ERROR",
            message='local control: {"error":"NOT_FOUND: bundle not installed"}',
        ))).encode()
        self.assertTrue(local_oic._not_installed(package, "registry"))
        self.assertTrue(local_oic._not_installed(bundle, "bundle:workspace"))
        self.assertFalse(local_oic._not_installed(package, "bundle:workspace"))
        self.assertFalse(local_oic._not_installed(bundle, "registry"))
        self.assertFalse(local_oic._not_installed(b"diagnostic", "registry"))

    def test_foreign_or_modified_instance_denies_even_stop(self):
        self.action()
        before = list(self.effects)
        for target, key, value in (
            (self.conf["config"], "source", "new-value"),
            (self.row, "owner", "manager:other"),
            (self.row, "revision", "0" * 64),
            (self.row, "package", "unrelated"),
            (self.row, "instance_id", "other"),
            (self.host, "host_id", "other"),
            (self.host, "channel_id", "other"),
            (self.view, "sha256", "3" * 64),
            (self.view, "source", "unrelated"),
            (self.override, "references", ["reader", "another"]),
            (self.override, "instances", [self.row, self.row]),
        ):
            with self.subTest(key=key), patch.dict(target, {key: value}), self.assertRaises(Refusal):
                self.action("undeploy")
        with patch.dict(self.local, state_dir=str(self.root / "other")), self.assertRaisesRegex(
            Refusal, "explicit_adoption_required"
        ):
            self.action()
        self.assertEqual(self.effects, before)

    def test_invalid_path_or_changed_source_is_never_installed(self):
        with patch.dict(self.local, binary="relative"), self.assertRaises(Refusal):
            self.action()
        self.cli.assert_not_called()
        Path(self.conf["releases"][self.version]).write_text("changed")
        with self.assertRaisesRegex(Refusal, "source_changed"):
            self.action()
        self.assertEqual(self.effects, [])

    def test_rejects_legacy_status_identity(self):
        self.status_identity = "instance_ref"
        with self.assertRaisesRegex(Refusal, "provider_offline"):
            self.action()
        self.assertEqual(self.effects, [])

    def test_instance_name_must_be_free_before_install(self):
        self.row = dict(instance_id="reader", package="other", autostart=False)
        with self.assertRaisesRegex(Refusal, "unexpected_instance"):
            self.action()
        self.assertEqual(self.effects, [])

    def test_retry_unknown_install_and_upgrade(self):
        for cmd, version in (("install", self.version), ("upgrade", self.release("2"))):
            self.lost = cmd
            with self.assertRaisesRegex(Refusal, "outcome_unknown"):
                self.action("apply", version)
            self.action("apply", version)
            self.assertTrue(self.row["ready"])
            self.assertEqual(self.effects.count(cmd), 1)

    def test_upgrade_refreshes_a_changed_service_surface(self):
        self.action()
        self.preview_instances = True
        old_service = dict(name="registry", actions=["one"], auto_publish=False)
        self.row["service"] = old_service
        self.view["service"] = old_service
        self.service_changes = True
        self.action("apply", self.release("2"))
        self.assertEqual(self.effects[-4:], ["stop", "upgrade", "remove", "run"])
        self.assertNotEqual(self.row["service"], old_service)
        self.assertTrue(self.row["ready"] and self.row["registered"])

    def test_upgrade_accepts_a_matching_populated_preview(self):
        self.action()
        self.preview_instances = True
        self.action("apply", self.release("2"))
        self.assertEqual(self.effects[-3:], ["stop", "upgrade", "start"])
        self.assertTrue(self.row["ready"] and self.row["registered"])

    def test_upgrade_rejects_a_changed_preview_revision_before_stopping(self):
        self.action()
        self.preview_instances = True
        self.preview_revision = "0" * 64
        before = list(self.effects)
        with self.assertRaisesRegex(Refusal, "unexpected_plan"):
            self.action("apply", self.release("2"))
        self.assertEqual(self.effects, before)

    def test_failed_initial_worker_cleans_just_its_instance_and_allows_retry(self):
        self.conf["config"]["state_dir"] = "relative"
        self.failed_run = True
        with self.assertRaisesRegex(Refusal, "provider_failed"):
            self.action()
        self.assertEqual(self.effects, ["install", "run", "stop", "remove"])
        self.assertIsNone(self.row)
        self.failed_run = False
        self.action()
        self.assertTrue(self.row["ready"])
        self.assertEqual(self.effects.count("install"), 1)

    def test_failed_start_with_foreign_config_never_claims_or_cleans_it(self):
        self.failed_run = True
        with self.assertRaisesRegex(Refusal, "unexpected_instance"):
            self.action()
        with self.assertRaisesRegex(Refusal, "unexpected_instance"):
            self.action("undeploy")
        self.assertEqual(self.effects, ["install", "run"])

    def test_probe_checks_registration_without_starting(self):
        self.action()
        self.row["registered"] = False
        with patch.object(local_oic.time, "monotonic", side_effect=[0, 20]), self.assertRaisesRegex(
            Refusal, "service_not_registered"
        ):
            self.action("probe")
        self.assertEqual(self.effects, ["install", "run"])

    def test_exact_existing_instance_can_be_adopted_without_mutation(self):
        self.action()
        receipt, = Path(self.local["state_dir"]).glob("*.json")
        receipt.unlink()
        self.effects.clear()
        self.conf["adoption"] = dict(sha256=self.view["sha256"], revision=self.row["revision"])
        self.action()
        self.assertEqual(self.effects, [])
        self.assertTrue(receipt.exists())

    def test_adoption_requires_exact_live_fingerprint(self):
        self.action()
        receipt, = Path(self.local["state_dir"]).glob("*.json")
        receipt.unlink()
        self.effects.clear()
        self.conf["adoption"] = dict(sha256=self.view["sha256"], revision="0" * 64)
        with self.assertRaisesRegex(Refusal, "unexpected_instance"):
            self.action()
        self.assertEqual(self.effects, [])
        self.assertFalse(receipt.exists())

    def externally_install(self, version):
        release_digest = self.release(version)
        path = Path(self.conf["releases"][release_digest])
        sha = digest(["oic-tree", str(path)])
        self.view = dict(
            name="registry",
            source=str(path),
            sha256=sha,
            instances=[],
            references=[],
        )
        self.row = dict(
            package="registry",
            instance_id="reader",
            owner="local",
            revision=digest(["external", version]),
            autostart=True,
            ready=True,
            registered=True,
            service=self.view.get("service"),
        )
        self.effects.clear()
        return release_digest, sha, self.row["revision"]

    def test_existing_record_can_forward_adopt_an_external_package(self):
        self.action()
        receipt, = Path(self.local["state_dir"]).glob("*.json")
        old = loads(receipt.read_bytes())
        new, sha, revision = self.externally_install("2")
        self.conf["adoption"] = dict(sha256=sha, revision=revision)
        self.action("apply", new)
        self.assertEqual(self.effects, [])
        record = loads(receipt.read_bytes())
        self.assertEqual(record["binding"], old["binding"])
        self.assertEqual(record["packages"], [dict(digest=new, sha256=sha)])
        self.assertEqual(record["revision"], revision)

    def test_forward_adoption_requires_adoption_metadata(self):
        self.action()
        receipt, = Path(self.local["state_dir"]).glob("*.json")
        old = loads(receipt.read_bytes())
        new, _, _ = self.externally_install("2")
        with self.assertRaisesRegex(Refusal, "unexpected_package"):
            self.action("apply", new)
        self.assertEqual(self.effects, [])
        self.assertEqual(loads(receipt.read_bytes()), old)

    def test_forward_adoption_requires_the_exact_revision(self):
        self.action()
        receipt, = Path(self.local["state_dir"]).glob("*.json")
        old = loads(receipt.read_bytes())
        new, sha, _ = self.externally_install("2")
        self.conf["adoption"] = dict(sha256=sha, revision="0" * 64)
        with self.assertRaisesRegex(Refusal, "unexpected_instance"):
            self.action("apply", new)
        self.assertEqual(self.effects, [])
        self.assertEqual(loads(receipt.read_bytes()), old)

    def test_forward_adoption_requires_an_unchanged_binding(self):
        self.action()
        receipt, = Path(self.local["state_dir"]).glob("*.json")
        old = loads(receipt.read_bytes())
        new, sha, revision = self.externally_install("2")
        self.conf["config"]["state_dir"] = "changed"
        self.conf["adoption"] = dict(sha256=sha, revision=revision)
        with self.assertRaisesRegex(Refusal, "unexpected_instance"):
            self.action("apply", new)
        self.assertEqual(self.effects, [])
        self.assertEqual(loads(receipt.read_bytes()), old)

    def test_forward_adoption_requires_the_immutable_source_tree(self):
        self.action()
        receipt, = Path(self.local["state_dir"]).glob("*.json")
        old = loads(receipt.read_bytes())
        new, sha, revision = self.externally_install("2")
        self.conf["adoption"] = dict(sha256=sha, revision=revision)
        Path(self.conf["releases"][new]).write_text("changed")
        with self.assertRaisesRegex(Refusal, "unexpected_package"):
            self.action("apply", new)
        self.assertEqual(self.effects, [])
        self.assertEqual(loads(receipt.read_bytes()), old)

    def test_forward_adoption_repairs_a_timed_out_upgrade_receipt(self):
        self.action()
        receipt, = Path(self.local["state_dir"]).glob("*.json")
        old = loads(receipt.read_bytes())
        new, sha, revision = self.externally_install("2")
        receipt.write_text(compact(dict(
            old,
            packages=[dict(digest=new, sha256=sha)],
            revision=old["revision"],
        )))
        self.conf["adoption"] = dict(sha256=sha, revision=revision)
        self.action("apply", new)
        self.assertEqual(self.effects, [])
        record = loads(receipt.read_bytes())
        self.assertEqual(record["binding"], old["binding"])
        self.assertEqual(record["packages"], [dict(digest=new, sha256=sha)])
        self.assertEqual(record["revision"], revision)

    def test_redacted_failure(self):
        self.cli.side_effect = None
        self.cli.return_value = subprocess.CompletedProcess([], 1, stderr=b"secret diagnostic")
        with self.assertRaisesRegex(Refusal, "^provider_failed$") as problem:
            self.action()
        self.assertEqual(problem.exception.details, {})

    def test_explicit_service_account_drops_root_and_supplementary_groups(self):
        account = SimpleNamespace(pw_uid=501, pw_gid=502, pw_dir="/home/oic")
        pwd = Mock(getpwnam=Mock(return_value=account))
        with patch.dict("sys.modules", pwd=pwd), patch.object(local_oic, "os") as system:
            system.name, system.environ = "posix", {}
            system.geteuid.return_value = 0
            options = local_oic._execution(dict(self.local, user="oic"))
            self.assertEqual((options["user"], options["group"], options["extra_groups"]), (501, 502, []))
            self.assertEqual(options["env"], {"HOME": "/home/oic", "PATH": "/usr/bin:/bin"})
            account.pw_uid = 0
            with self.assertRaisesRegex(Refusal, "invalid_oic_user"):
                local_oic._execution(dict(self.local, user="oic"))
