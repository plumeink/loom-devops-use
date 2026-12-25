import unittest
from unittest import mock

from providers import oic
from sdk.contract import Refusal


OLD = "a" * 64
NEW = "b" * 64
PACKAGES = ["filesystem", "shell", "skills", "workspace"]
SERVICE = {"name": "workspace-manager", "actions": ["list_workspaces"]}


def conf(**changes):
    value = dict(
        url="http://127.0.0.1:9999",
        host="lab",
        channel="lab",
        token_env="MANAGE",
        instance="workspace-manager",
        package="bundle:workspace",
        bundle_packages=PACKAGES,
        inputs={"root": "/approved/root", "apps": ["filesystem"]},
        upgrade_instances=["workspace-manager", "project-filesystem"],
        releases={OLD: "/reviewed/old.zip", NEW: "/reviewed/new.zip"},
        service=SERVICE,
    )
    value.update(changes)
    return value


def instance(ready=True, autostart=True, name="workspace-manager", package="workspace"):
    return dict(
        instance_id=name,
        package=package,
        ready=ready,
        autostart=autostart,
        registered=ready,
        published=ready,
        service=SERVICE if name == "workspace-manager" else None,
    )


def view(sha, state=None):
    return dict(
        host="lab",
        channel="lab",
        bundle="workspace",
        sha256=sha,
        packages=[{"name": name} for name in PACKAGES],
        instances=[state or instance()],
    )


class FakeOic:
    def __init__(self, sha=OLD, installed=True):
        self.sha = sha
        self.installed = installed
        self.state = instance()
        self.calls = []
        self.extra_upgrade_instance = False

    def __call__(self, conf, action, **args):
        self.calls.append((action, args))
        if action == "list_apps":
            return {"apps": [], "bundles": [{"name": "bundle:workspace"}] if self.installed else []}
        if action == "inspect_app":
            return view(self.sha, self.state)
        if action == "plan_install":
            return dict(view(NEW), instances=[dict(name="workspace-manager", package="workspace", service=SERVICE)], plan_id="plan-new", installed=False)
        if action == "install_app":
            self.installed = True
            self.sha = NEW
            return {"installed": True, "sha256": NEW}
        if action == "upgrade_app" and args.get("dry_run"):
            rows = [instance()]
            if self.extra_upgrade_instance:
                rows.append(instance(name="unapproved", package="shell"))
            else:
                rows.append(instance(name="project-filesystem", package="filesystem"))
            return dict(view(NEW), instances=rows, dry_run=True)
        if action == "upgrade_app":
            self.sha = NEW
            return view(NEW)
        if action == "stop_instance":
            if args["instance_id"] == "workspace-manager":
                self.state = instance(ready=False, autostart=False)
            return {}
        if action == "start_instance":
            self.state = instance()
            return {}
        if action == "remove_instance":
            return {}
        if action == "uninstall_app":
            self.installed = False
            return {"uninstalled": args["name"], "retained_packages": PACKAGES}
        raise AssertionError(action)


class BundleTests(unittest.TestCase):
    def test_bundle_scope_is_explicit(self):
        oic.approved(conf(), "bundle:workspace", OLD)
        for changed in (
            conf(bundle_packages=[]),
            conf(bundle_packages=PACKAGES + ["filesystem"]),
            conf(registry_releases={OLD: {"name": "registry"}}),
            conf(inputs=[]),
        ):
            with self.assertRaises(Refusal):
                oic.approved(changed, "bundle:workspace", OLD)

    def test_install_uses_bundle_inputs_not_single_instance_fields(self):
        fake = FakeOic(installed=False)
        with mock.patch("providers.oic.invoke", side_effect=fake):
            oic.reconcile(conf(), "apply", "bundle:workspace", NEW)
        plan = next(args for action, args in fake.calls if action == "plan_install")
        self.assertEqual(plan["inputs"], conf()["inputs"])
        self.assertNotIn("instance", plan)
        self.assertNotIn("service", plan)

    def test_upgrade_stops_only_reviewed_plan_instances(self):
        fake = FakeOic()
        with mock.patch("providers.oic.invoke", side_effect=fake):
            oic.reconcile(conf(), "apply", "bundle:workspace", NEW)
        stopped = [args["instance_id"] for action, args in fake.calls if action == "stop_instance"]
        self.assertEqual(stopped, ["workspace-manager", "project-filesystem"])
        self.assertIn(("upgrade_app", {"name": "bundle:workspace", "source": "/reviewed/new.zip", "sha256": NEW}), fake.calls)

    def test_upgrade_refuses_an_unreviewed_delegated_instance_before_stopping(self):
        fake = FakeOic()
        fake.extra_upgrade_instance = True
        with mock.patch("providers.oic.invoke", side_effect=fake):
            with self.assertRaises(Refusal) as caught:
                oic.reconcile(conf(), "apply", "bundle:workspace", NEW)
        self.assertEqual(caught.exception.code, "unapproved_bundle_instances")
        self.assertFalse(any(action in ("stop_instance", "upgrade_app") and not args.get("dry_run") for action, args in fake.calls))

    def test_upgrade_refuses_malformed_manager_rows_before_stopping(self):
        cases = (
            ("service", None, "unexpected_plan"),
            ("ready", "false", "unapproved_bundle_instances"),
            ("autostart", 1, "unapproved_bundle_instances"),
        )
        for field, value, code in cases:
            with self.subTest(field=field):
                fake = FakeOic()
                original = fake.__call__

                def malformed(conf, action, **args):
                    result = original(conf, action, **args)
                    if action == "upgrade_app" and args.get("dry_run"):
                        result["instances"][0][field] = value
                    return result

                with mock.patch("providers.oic.invoke", side_effect=malformed):
                    with self.assertRaises(Refusal) as caught:
                        oic.reconcile(conf(), "apply", "bundle:workspace", NEW)
                self.assertEqual(caught.exception.code, code)
                self.assertFalse(any(
                    action in ("stop_instance", "upgrade_app") and not args.get("dry_run")
                    for action, args in fake.calls
                ))

    def test_undeploy_withdraws_bundle_and_retains_member_packages(self):
        fake = FakeOic(sha=NEW)
        with mock.patch("providers.oic.invoke", side_effect=fake):
            oic.reconcile(conf(), "undeploy", "bundle:workspace", NEW)
        uninstalls = [args for action, args in fake.calls if action == "uninstall_app"]
        self.assertEqual(uninstalls, [{"name": "bundle:workspace"}])

    def test_malformed_install_plan_is_refused_before_commit(self):
        fake = FakeOic(installed=False)
        original = fake.__call__

        def malformed(conf, action, **args):
            if action == "plan_install":
                return dict(view(NEW), instances=[dict(name="workspace-manager", package="workspace", service=None)], plan_id="bad-plan")
            return original(conf, action, **args)

        with mock.patch("providers.oic.invoke", side_effect=malformed):
            with self.assertRaises(Refusal) as caught:
                oic.reconcile(conf(), "apply", "bundle:workspace", NEW)
        self.assertEqual(caught.exception.code, "unexpected_plan")
        self.assertFalse(any(action == "install_app" for action, _ in fake.calls))


if __name__ == "__main__":
    unittest.main()
