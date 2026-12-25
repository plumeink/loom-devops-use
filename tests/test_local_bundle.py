import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from providers import local_bundle
from sdk.contract import Refusal, digest
from sdk.manifest import snapshot


class LocalBundle(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "bundle"
        self.source.mkdir()
        (self.source / "bundle.yaml").write_text("bundle")
        self.version = snapshot(self.source)
        self.path = str(self.source / "bundle.yaml")
        self.local = dict(binary=str(self.root / "oic"), config=str(self.root / "oic.yaml"),
                          host="lab", channel="lab", state_dir=str(self.root / "receipts"))
        self.service = dict(name="workspace-manager", actions=["list_workspaces"])
        self.manager = dict(instance_id="workspace-manager", package="workspace", owner="local",
                            revision="", service=self.service, ready=True, registered=True,
                            published=True, autostart=True)
        self.manager["revision"] = local_bundle._transition_revision(self.manager, {}, "")
        self.view = dict(host="lab", channel="lab", bundle="workspace", sha256=digest("tree1"),
                         packages=[dict(name=name, source=self.path)
                                   for name in ("workspace", "filesystem", "shell", "skills")],
                         instances=[self.manager])
        self.conf = dict(provider="oic", local=self.local, package="bundle:workspace",
                         instance="workspace-manager", service=self.service,
                         bundle_packages=["workspace", "filesystem", "shell", "skills"],
                         releases={self.version: self.path}, inputs={},
                         adoption=dict(sha256=self.view["sha256"], revision=self.manager["revision"]))
        self.effects = []
        self.lost = ""
        self.installed = True
        self.package_queries = 0
        cli = patch.object(local_bundle, "_cli", side_effect=self.command)
        self.cli = cli.start()
        self.addCleanup(cli.stop)

    def command(self, local, *args, settings=None):
        cmd = args[0]
        if cmd == "status":
            return dict(service="oic", running=True,
                        status=dict(host_id="lab", channel_id="lab"))
        if cmd == "packages":
            self.package_queries += 1
            return dict(bundles=[])
        if cmd == "inspect":
            if not self.installed:
                return None
            return dict(self.view, instances=[dict(self.manager)])
        if cmd == "install":
            self.installed = True
            return dict(installed=True, sha256=self.view["sha256"])
        if cmd == "app":
            action = args[1]
            self.effects.append(action)
            running = action == "start"
            previous = self.manager["revision"]
            self.manager.update(autostart=running, ready=running, registered=running,
                                published=running)
            self.manager["revision"] = local_bundle._transition_revision(
                self.manager, {}, previous)
            if self.lost == action:
                self.lost = ""
                raise Refusal("outcome_unknown")
            return dict(self.manager)
        raise AssertionError(args)

    def test_adopt_and_probe_do_not_mutate_bundle(self):
        local_bundle.reconcile(self.conf, "apply", "bundle:workspace", self.version)
        local_bundle.reconcile(self.conf, "probe", "bundle:workspace", self.version)
        self.assertEqual(self.effects, [])
        self.assertEqual(len(list(Path(self.local["state_dir"]).glob("*.json"))), 1)

    def test_install_uses_exact_inspect_absence_without_package_listing(self):
        self.installed = False
        self.conf.pop("adoption")
        local_bundle.reconcile(self.conf, "apply", "bundle:workspace", self.version)
        self.assertEqual(self.effects, [])
        self.assertEqual(self.package_queries, 0)
        self.assertEqual(len(list(Path(self.local["state_dir"]).glob("*.json"))), 1)

    def test_adoption_rejects_revision_mismatch(self):
        self.conf["adoption"]["revision"] = "0" * 64
        with self.assertRaisesRegex(Refusal, "unexpected_instance"):
            local_bundle.reconcile(self.conf, "apply", "bundle:workspace", self.version)
        self.assertEqual(self.effects, [])

    def test_restart_changes_only_manager_instance(self):
        local_bundle.reconcile(self.conf, "apply", "bundle:workspace", self.version)
        local_bundle.reconcile(self.conf, "restart", "bundle:workspace", self.version)
        self.assertEqual(self.effects, ["stop", "start"])

    def test_retry_unknown_stop_and_start_preserves_committed_revision(self):
        local_bundle.reconcile(self.conf, "apply", "bundle:workspace", self.version)
        for action, running in (("stop", False), ("start", True)):
            self.lost = action
            with self.assertRaisesRegex(Refusal, "outcome_unknown"):
                local_bundle.reconcile(self.conf, action, "bundle:workspace", self.version)
            self.assertEqual(self.manager["autostart"], running)
            local_bundle.reconcile(self.conf, action, "bundle:workspace", self.version)
            self.assertEqual(self.manager["ready"], running)
            self.assertEqual(self.effects.count(action), 1)


if __name__ == "__main__":
    unittest.main()
