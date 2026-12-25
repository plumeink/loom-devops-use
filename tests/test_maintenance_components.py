"""Periodic component maintenance remains an approved, scoped publish."""

import contextlib
import unittest
from unittest.mock import patch

from manager import maintenance


class FakeDB:
    def __init__(self, site, dep, watch, job_status="succeeded"):
        self.site_value = site
        self.dep = dep
        self.watch = watch
        self.job_status = job_status

    def site(self):
        return self.site_value

    def get(self, kind, key, must=True):
        if kind == "monitor":
            return dict(self.watch)
        if kind == "deployment":
            return dict(self.dep)
        if kind == "operation":
            return dict(status=self.job_status)
        raise AssertionError(kind)

    def put(self, kind, key, value):
        assert kind == "monitor"
        self.watch = dict(value)

    def pending(self):
        return {}

    def atomic(self):
        return contextlib.nullcontext()


class ComponentMaintenance(unittest.TestCase):
    def observe(self, update, auto_update, *, quarantine=(), job_status="succeeded"):
        dep = dict(
            deployment="dep-1",
            release_id="rel-1",
            version="r1",
            state="running",
            policy=dict(auto_update=auto_update, window="test"),
        )
        watch = dict(
            revision="rel-1",
            failures=0,
            quarantine=list(quarantine),
            slot=-1,
        )
        db = FakeDB(
            dict(windows=dict(test=list(range(24)))),
            dep,
            watch,
            job_status,
        )
        checked = []

        def call(_db, _actor, action, _args, *_extra):
            if action == "healthcheck":
                return dict(operation_id="probe-1")
            if action == "get_operation":
                return dict(status="succeeded")
            if action == "check_updates":
                checked.append(action)
                return update
            raise AssertionError(action)

        with patch("manager.maintenance.now", return_value=10000), patch(
            "manager.maintenance.Grant"
        ), patch("manager.maintenance.call", side_effect=call), patch(
            "manager.maintenance.submit", return_value=dict(operation_id="job-1")
        ) as submit, patch("manager.maintenance.drain"):
            maintenance.observe(db, dep, dict(
                actor="operator", seconds=10, update=True, rollback=True
            ))
        self.assertEqual(checked, ["check_updates"])
        return submit, db

    @staticmethod
    def row(component, *, change=True, stable=True):
        return dict(component=component, change=change, stable=stable)

    def test_only_changed_stable_listed_components_are_published(self):
        update = dict(candidate="r2", change=True, components=[
            self.row("alpha"),
            self.row("beta"),
            self.row("gamma", change=False),
            self.row("delta", stable=False),
        ])
        submit, _ = self.observe(update, ["alpha", "gamma", "delta"])
        submit.assert_called_once()
        params = submit.call_args.kwargs
        self.assertEqual(params["components"], ["alpha"])
        self.assertEqual(params["revision"], "r2")

    def test_project_sentinel_keeps_legacy_full_deployment_publish(self):
        update = dict(candidate="r2", change=True, components=[])
        submit, _ = self.observe(update, ["project", "alpha"])
        submit.assert_called_once()
        params = submit.call_args.kwargs
        self.assertNotIn("components", params)
        self.assertEqual(params["revision"], "r2")

    def test_unstable_or_blocked_components_are_not_submitted(self):
        update = dict(candidate="r2", change=True, components=[
            self.row("alpha", stable=False),
            self.row("beta", change=False),
            self.row("gamma", stable=False),
        ])
        submit, _ = self.observe(update, ["alpha", "beta", "gamma"])
        submit.assert_not_called()

    def test_unlisted_component_is_not_rebuilt(self):
        update = dict(candidate="r2", change=True, components=[
            self.row("alpha", change=False),
            self.row("beta"),
        ])
        submit, _ = self.observe(update, ["alpha"])
        submit.assert_not_called()

    def test_registry_candidate_does_not_create_an_install_plan(self):
        update = dict(candidate="r2", change=True, components=[
            self.row("alpha", change=False, stable=True),
        ])
        update["components"][0]["registry"] = dict(
            candidates=[dict(version="9.0.0", digest="f" * 64)],
            conditions=[],
        )
        submit, _ = self.observe(update, ["alpha"])
        submit.assert_not_called()

    def test_quarantine_and_failed_job_preserve_backoff(self):
        update = dict(candidate="r2", change=True, components=[self.row("alpha")])
        submit, _ = self.observe(update, ["alpha"], quarantine=["r2"])
        submit.assert_not_called()
        submit, db = self.observe(update, ["alpha"], job_status="failed")
        submit.assert_called_once()
        self.assertEqual(db.watch["quarantine"], ["r2"])


if __name__ == "__main__":
    unittest.main()
