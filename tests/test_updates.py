"""check_updates per-component contract: read-only, no Docker or daemon."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from manager.api import call
from manager.updates import CandidateError, candidate_units, revision_digest
from sdk.contract import Refusal
from sdk.manifest import sha, snapshot

APP = "a" * 64
OTHER = "b" * 64
IMAGE = "sha256:" + "c" * 64
OTHER_IMAGE = "sha256:" + "d" * 64
PROJECT = "demo"
SOURCE = "source"


class FakeDB:
    def __init__(self, site, deployment, release, projects, pending=None, monitor=None):
        self.path = Path(".")
        self._site = site
        self._pending = pending or {}
        self.deployment = deployment
        self.release = release
        self.projects = projects
        self.monitor = monitor or {}

    def site(self):
        return self._site

    def get(self, kind, key, must=True):
        if kind == "deployment":
            return dict(self.deployment, deployment=key)
        if kind == "project":
            return self.projects[key]
        if kind == "release":
            return self.release
        if kind == "monitor":
            return self.monitor
        raise AssertionError(kind)

    def all(self, kind):
        assert kind == "deployment"
        return {self.deployment["deployment"]: dict(self.deployment)}

    def pending(self):
        return dict(self._pending)

    def atomic(self):
        import contextlib

        return contextlib.nullcontext()


class ComponentUpdates(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.candidate_root = self.root / "candidate"
        self.current_root = self.root / "current"
        self.current_root.mkdir()
        self.candidate_root.mkdir()
        self.current_manifest = self.current_root / "deploy/deployment.yaml"
        self.candidate_manifest = self.candidate_root / "deploy/deployment.yaml"
        self.current_manifest.parent.mkdir()
        self.candidate_manifest.parent.mkdir()
        self.current_manifest.write_text(json.dumps(self.document(APP)))
        self.candidate_manifest.write_text(json.dumps(self.document(OTHER)))
        self.current_app = self.current_root / "app.json"
        self.current_app.write_text(json.dumps({"version": 1, "app": {"version": "1.0.0"}}))
        (self.candidate_root / "app.json").write_text(json.dumps(self.document("e" * 64)))
        self.current_digest = snapshot(self.current_root)
        self.candidate_digest = snapshot(self.candidate_root)
        self.deployment = dict(
            project=PROJECT, deployment="dep-1", state="running",
            release_id="rel-1", version="r1", environment="team", name="primary",
        )
        self.release = {
            "project": PROJECT,
            "spec": {
                "sequence": ["server"],
                "document": {
                    "artifacts": {
                        "app": {
                            "kind": "oiapp",
                            "source": "offline",
                            "package": "app",
                            "version": APP,
                        }
                    },
                    "units": {"server": {"provider": "oic", "artifact": "app"}},
                },
            },
        }
        self.units = {
            PROJECT: dict(project=PROJECT, source=SOURCE, manifest="deploy/deployment.yaml")
        }
        self.site = {
            "version": 1,
            "grants": {
                "operator": {
                    "actions": ["check_updates"],
                    "projects": [PROJECT],
                    "environments": ["team"],
                    "deployments": ["*"],
                    "audit": ["*"],
                }
            },
            "sources": {
                SOURCE: {
                    "project": PROJECT,
                    "current": "r2",
                    "revisions": {
                        "r1": {"digest": self.current_digest, "path": str(self.current_root)},
                        "r2": {"digest": self.candidate_digest, "path": str(self.candidate_root)},
                    },
                }
            },
            "environments": {
                "team": {
                    "slots": {
                        "primary": {
                            "project": PROJECT,
                            "units": {
                                "server": {
                                    "releases": {APP: str(self.current_app)}
                                }
                            },
                        }
                    }
                }
            },
        }
        self.db = FakeDB(self.site, self.deployment, self.release, self.units)

    @staticmethod
    def document(version):
        return {
            "version": 1,
            "project": PROJECT,
            "artifacts": {
                "app": {
                    "kind": "oiapp",
                    "source": "offline",
                    "package": "app",
                    "version": version,
                }
            },
            "units": {"server": {"provider": "oic", "artifact": "app"}},
        }

    def refresh_candidate(self):
        self.site["sources"][SOURCE]["revisions"]["r2"]["digest"] = snapshot(self.candidate_root)

    def configure_registry(self, *, read=True, approved=()):
        conf = self.site["environments"]["team"]["slots"]["primary"]["units"]["server"]
        origin = dict(
            name="registry-demo",
            package="app",
            publisher="team",
            endpoint="https://registry.example",
            instance_ref="inst-registry",
            instance_id="ois-1",
        )
        conf["registry_releases"] = {APP: origin}
        if read:
            conf["registry_read"] = dict(
                url=origin["endpoint"],
                token_env="REGISTRY_READ_TOKEN",
                channel="studio",
            )
        for digest in approved:
            conf["releases"][digest] = "/approved/" + digest + ".zip"
        return conf, origin

    @staticmethod
    def registry_item(origin, sha, version="1.0.0", deprecated=False, **changes):
        return dict(
            source=origin["name"],
            name=origin["package"],
            publisher=origin["publisher"],
            kind="app",
            platform="linux",
            arch="amd64",
            sha256=sha,
            size_bytes=123,
            version=version,
            deprecated=deprecated,
            **changes,
        )

    def ask(self, component=None, site=None, pending=None, monitor=None):
        db = FakeDB(
            site or self.site, self.deployment, self.release, self.units,
            pending=pending, monitor=monitor,
        )
        args = dict(deployment="dep-1")
        if component is not None:
            args["component"] = component
        return call(db, "operator", "check_updates", args)

    def test_revision_digest_comes_from_the_site_registry_only(self):
        self.assertEqual(
            revision_digest(self.site, self.units[PROJECT], "r2"), self.candidate_digest
        )
        self.assertIsNone(revision_digest(self.site, self.units[PROJECT], "missing"))
        self.assertIsNone(revision_digest({}, None, "r2"))

    def test_candidate_units_resolve_the_registered_manifest_path(self):
        resolved = candidate_units(self.site, self.units[PROJECT], "r2")
        self.assertEqual(resolved["server"]["kind"], "oiapp")
        self.assertEqual(resolved["server"]["digest"], OTHER)
        with self.assertRaises(CandidateError) as missing:
            candidate_units(self.site, self.units[PROJECT], "missing")
        self.assertEqual(missing.exception.code, "candidate_revision_missing")
        self.site["sources"][SOURCE]["revisions"]["r2"]["path"] = str(self.root / "gone")
        with self.assertRaises(CandidateError) as gone:
            candidate_units(self.site, self.units[PROJECT], "r2")
        self.assertEqual(gone.exception.code, "candidate_unavailable")

    def test_compose_candidate_uses_the_pinned_image_of_each_service(self):
        self.site["sources"][SOURCE]["format"] = "compose"
        compose = self.candidate_root / "compose.yaml"
        compose.write_text("services: {}\n")
        (self.candidate_root / "rollout.json").write_text(json.dumps({
            "project": "demo-rollout",
            "compose_sha256": sha(compose),
            "steps": [
                {"service": "web", "image": IMAGE},
                {"service": "api", "image": OTHER_IMAGE},
            ],
        }))
        self.refresh_candidate()
        self.release["spec"] = {"compose": {"steps": [
            {"service": "web", "image": IMAGE}, {"service": "api", "image": OTHER_IMAGE}]}}
        self.release["artifacts"] = {"web": IMAGE, "api": OTHER_IMAGE}
        resolved = candidate_units(self.site, self.units[PROJECT], "r2")
        self.assertEqual(resolved["web"]["kind"], "compose")
        self.assertEqual(resolved["api"]["digest"], OTHER_IMAGE)

    def test_compose_candidate_requires_the_compose_source_format(self):
        compose = self.candidate_root / "compose.yaml"
        compose.write_text("services: {}\n")
        (self.candidate_root / "rollout.json").write_text(json.dumps({
            "project": "demo-rollout",
            "compose_sha256": sha(compose),
            "steps": [{"service": "web", "image": OTHER_IMAGE}],
        }))
        self.refresh_candidate()
        resolved = candidate_units(self.site, self.units[PROJECT], "r2")
        self.assertEqual(resolved["server"]["kind"], "oiapp")
        self.assertEqual(resolved["server"]["digest"], OTHER)

    def test_compose_candidate_requires_a_valid_rollout_project(self):
        self.site["sources"][SOURCE]["format"] = "compose"
        compose = self.candidate_root / "compose.yaml"
        compose.write_text("services: {}\n")
        (self.candidate_root / "rollout.json").write_text(json.dumps({
            "project": "invalid project",
            "compose_sha256": sha(compose),
            "steps": [{"service": "web", "image": OTHER_IMAGE}],
        }))
        self.refresh_candidate()
        with self.assertRaises(CandidateError) as caught:
            candidate_units(self.site, self.units[PROJECT], "r2")
        self.assertEqual(caught.exception.code, "candidate_unavailable")

    def test_source_bound_to_another_project_fails_closed(self):
        self.site["sources"][SOURCE]["project"] = "other"
        with self.assertRaises(CandidateError) as caught:
            candidate_units(self.site, self.units[PROJECT], "r2")
        self.assertEqual(caught.exception.code, "candidate_unavailable")
        row = self.ask()["components"][0]
        self.assertIn("candidate_unavailable", {c["code"] for c in row["conditions"]})

    def test_rows_follow_managed_units_and_keep_the_project_shape(self):
        answer = self.ask()
        self.assertEqual(answer["current"], "r1")
        self.assertEqual(answer["candidate"], "r2")
        self.assertEqual(answer["source"], SOURCE)
        self.assertTrue(answer["change"])
        self.assertEqual([row["component"] for row in answer["components"]], ["server"])
        row = answer["components"][0]
        self.assertEqual(row["kind"], "oiapp")
        self.assertEqual(row["digest"], APP)
        self.assertEqual(row["candidate"], OTHER)
        self.assertTrue(row["change"])
        self.assertIn("candidate_not_approved_for_unit", {c["code"] for c in row["conditions"]})
        self.assertFalse(row["stable"])

    def test_compose_rows_compare_images_not_revision_digests(self):
        self.site["sources"][SOURCE]["format"] = "compose"
        compose = self.candidate_root / "compose.yaml"
        compose.write_text("services: {}\n")
        (self.candidate_root / "rollout.json").write_text(json.dumps({
            "project": "demo-rollout",
            "compose_sha256": sha(compose),
            "steps": [{"service": "web", "image": OTHER_IMAGE}],
        }))
        self.refresh_candidate()
        self.release["spec"] = {"compose": {"steps": [{"service": "web", "image": IMAGE}]}}
        self.release["artifacts"] = {"web": IMAGE}
        answer = self.ask()
        row = answer["components"][0]
        self.assertEqual(row["kind"], "compose")
        self.assertEqual(row["digest"], IMAGE)
        self.assertEqual(row["candidate"], OTHER_IMAGE)
        self.assertTrue(row["change"])
        self.assertNotIn("candidate_image_unresolved", {c["code"] for c in row["conditions"]})
        self.assertNotIn("candidate_not_approved_for_unit", {c["code"] for c in row["conditions"]})
        self.assertTrue(row["stable"])

    def test_candidate_equal_to_current_is_stable(self):
        self.site["sources"][SOURCE]["current"] = "r1"
        answer = self.ask()
        self.assertFalse(answer["change"])
        row = answer["components"][0]
        self.assertFalse(row["change"])
        self.assertIn("candidate_matches_current", {c["code"] for c in row["conditions"]})
        self.assertTrue(row["stable"])

    def test_component_filter_and_unknown_component(self):
        answer = self.ask(component="server")
        self.assertEqual(answer["component"], "server")
        self.assertEqual(answer["current"], "1.0.0")
        self.assertEqual(answer["candidate"], OTHER)
        self.assertNotIn("components", answer)
        with self.assertRaises(Refusal) as caught:
            self.ask(component="desktop")
        self.assertEqual(caught.exception.code, "unknown_component")

    def test_project_component_keeps_the_deployment_shape(self):
        answer = self.ask(component="project")
        self.assertEqual(answer["current"], "r1")
        self.assertEqual(answer["candidate"], "r2")
        self.assertIn("components", answer)

    def test_adopt_only_slot_blocks_the_component(self):
        self.site["environments"]["team"]["slots"]["primary"]["adopt_only"] = True
        row = self.ask()["components"][0]
        self.assertIn("slot_adopt_only", {c["code"] for c in row["conditions"]})
        self.assertFalse(row["stable"])

    def test_pending_operations_block_every_component(self):
        row = self.ask(pending={"op-1": {"deployment": "dep-1"}})["components"][0]
        self.assertIn("deployment_busy", {c["code"] for c in row["conditions"]})
        self.assertFalse(row["stable"])

    def test_quarantined_candidate_is_reported_not_retried(self):
        row = self.ask(monitor={"revision": "rel-x", "quarantine": ["r2"]})["components"][0]
        self.assertIn("candidate_quarantined", {c["code"] for c in row["conditions"]})

    def test_window_condition_does_not_leak_the_window_name(self):
        self.deployment["policy"] = {"window": "internal-night"}
        self.site["windows"] = {"internal-night": []}
        row = self.ask()["components"][0]
        condition = next(
            c for c in row["conditions"] if c["code"] == "outside_maintenance_window"
        )
        self.assertEqual(condition, {"code": "outside_maintenance_window"})

    def test_missing_candidate_revision_is_explicit(self):
        self.site["sources"][SOURCE]["current"] = "missing"
        answer = self.ask()
        self.assertEqual(answer["candidate"], "missing")
        self.assertTrue(answer["change"])
        row = answer["components"][0]
        self.assertFalse(row["change"])
        self.assertIn("candidate_revision_missing", {c["code"] for c in row["conditions"]})
        self.assertIsNone(row["candidate"])
        self.assertFalse(row["stable"])

    def test_unreadable_candidate_reports_a_condition_instead_of_failing(self):
        self.site["sources"][SOURCE]["revisions"]["r2"]["path"] = str(self.root / "gone")
        row = self.ask()["components"][0]
        self.assertIn("candidate_unavailable", {c["code"] for c in row["conditions"]})

    def test_changed_candidate_snapshot_is_explicit(self):
        self.candidate_manifest.write_text(json.dumps(self.document("f" * 64)))
        row = self.ask()["components"][0]
        self.assertIn("candidate_snapshot_changed", {c["code"] for c in row["conditions"]})
        self.assertIsNone(row["candidate"])
        self.assertFalse(row["stable"])

    def test_bad_candidate_yaml_is_a_condition_not_a_query_failure(self):
        self.candidate_manifest.write_text("version: [unterminated\n")
        self.refresh_candidate()
        row = self.ask()["components"][0]
        self.assertIn("candidate_unavailable", {c["code"] for c in row["conditions"]})

    def test_unknown_component_name_never_leaks_paths(self):
        rendered = json.dumps(self.ask())
        self.assertNotIn(str(self.root), rendered)

    def test_registry_candidates_are_informational_and_excluded_from_approval(self):
        _, origin = self.configure_registry(approved=("c" * 64, OTHER))
        host = dict(platform="linux", arch="amd64")
        result = dict(items=[
            self.registry_item(origin, APP, "0.9.0"),
            self.registry_item(origin, "c" * 64, "1.5.0"),
            self.registry_item(origin, OTHER, "2.0.0"),
            self.registry_item(origin, "e" * 64, "3.0.0"),
        ])
        with patch("manager.updates.oic.invoke", return_value=host) as get_host, \
                patch("manager.updates.oic.instance_call", return_value=result) as query:
            answer = self.ask()
        row = answer["components"][0]
        self.assertEqual(answer["candidate"], "r2")
        self.assertTrue(answer["change"])
        self.assertEqual(row["candidate"], OTHER)
        self.assertTrue(row["change"])
        self.assertTrue(row["stable"])
        self.assertEqual(row["registry"]["candidates"], [dict(
            version="3.0.0",
            digest="e" * 64,
            publisher="team",
            platform="linux",
            arch="amd64",
        )])
        self.assertEqual(row["registry"]["conditions"], [])
        self.assertNotIn("registry_no_candidates", {
            item["code"] for item in row["conditions"]
        })
        get_host.assert_called_once()
        query.assert_called_once()
        self.assertEqual(query.call_args.args[2:4], ("registry", "list_versions"))
        self.assertEqual(query.call_args.args[4]["kind"], "app")
        self.assertEqual(query.call_args.args[4]["limit"], 100)

    def test_registry_excludes_current_digest_even_without_release_approval(self):
        conf, origin = self.configure_registry()
        conf["releases"].pop(APP)
        result = dict(items=[
            self.registry_item(origin, APP, "0.9.0"),
            self.registry_item(origin, "e" * 64, "3.0.0"),
        ])
        with patch("manager.updates.oic.invoke", return_value=dict(
            platform="linux", arch="amd64"
        )), patch("manager.updates.oic.instance_call", return_value=result):
            row = self.ask()["components"][0]
        self.assertEqual(
            [item["digest"] for item in row["registry"]["candidates"]],
            ["e" * 64],
        )

    def test_registry_truncates_and_reports_the_visible_matching_total(self):
        _, origin = self.configure_registry()
        items = [
            self.registry_item(origin, format(index + 16, "064x"), f"2.{index}.0")
            for index in range(25)
        ]
        with patch("manager.updates.oic.invoke", return_value=dict(
            platform="linux", arch="amd64"
        )), patch("manager.updates.oic.instance_call", return_value=dict(
            items=items, next_cursor="next"
        )):
            registry = self.ask()["components"][0]["registry"]
        self.assertEqual(len(registry["candidates"]), 20)
        self.assertEqual(registry["total"], 25)
        self.assertTrue(registry["truncated"])
        self.assertEqual(
            registry["conditions"],
            [dict(code="registry_candidates_truncated")],
        )

    def test_registry_read_failure_conditions_are_explicit_and_read_only(self):
        _, origin = self.configure_registry()
        cases = (
            ("management_rejected", "registry_rejected"),
            ("management_not_connected", "registry_not_connected"),
            ("outcome_unknown", "registry_unavailable"),
        )
        for code, expected in cases:
            with self.subTest(code=code), patch(
                "manager.updates.oic.invoke",
                return_value=dict(platform="linux", arch="amd64"),
            ), patch(
                "manager.updates.oic.instance_call", side_effect=Refusal(code)
            ) as query:
                row = self.ask()["components"][0]
            self.assertEqual(row["registry"]["conditions"], [dict(code=expected)])
            self.assertEqual(row["candidate"], OTHER)
            self.assertTrue(row["change"])
            self.assertFalse(row["stable"])
            query.assert_called_once()

    def test_registry_missing_read_config_does_not_call_oic(self):
        self.configure_registry(read=False)
        with patch("manager.updates.oic.invoke") as get_host, patch(
            "manager.updates.oic.instance_call"
        ) as query:
            row = self.ask()["components"][0]
        self.assertEqual(
            row["registry"]["conditions"],
            [dict(code="registry_read_not_configured")],
        )
        get_host.assert_not_called()
        query.assert_not_called()

    def test_registry_source_mismatch_and_invalid_origin_fail_before_query(self):
        conf, origin = self.configure_registry()
        conf["registry_read"]["url"] = "https://other.example"
        with patch("manager.updates.oic.invoke") as get_host:
            row = self.ask()["components"][0]
        self.assertEqual(
            row["registry"]["conditions"], [dict(code="registry_source_mismatch")]
        )
        get_host.assert_not_called()
        conf["registry_read"]["url"] = origin["endpoint"]
        conf["registry_releases"][APP].pop("publisher")
        with patch("manager.updates.oic.invoke") as get_host:
            row = self.ask()["components"][0]
        self.assertEqual(
            row["registry"]["conditions"], [dict(code="registry_origin_invalid")]
        )
        get_host.assert_not_called()

    def test_registry_invalid_response_and_target_are_explicit(self):
        _, origin = self.configure_registry()
        for host, result, expected in (
            (dict(platform="linux", arch="amd64"), {"items": {}}, "registry_invalid_response"),
            (dict(platform="linux", arch="amd64"), [], "registry_invalid_response"),
            ({"platform": "linux"}, {"items": []}, "registry_target_unavailable"),
        ):
            with self.subTest(expected=expected, result=result), patch(
                "manager.updates.oic.invoke", return_value=host
            ), patch("manager.updates.oic.instance_call", return_value=result):
                row = self.ask()["components"][0]
            self.assertEqual(
                row["registry"]["conditions"], [dict(code=expected)]
            )

    def test_registry_deprecated_and_incomplete_versions_are_not_candidates(self):
        _, origin = self.configure_registry()
        for item, expected in (
            (self.registry_item(origin, "f" * 64, deprecated=True),
             "registry_candidate_deprecated"),
            ({key: value for key, value in self.registry_item(
                origin, "f" * 64
            ).items() if key != "sha256"}, "registry_invalid_metadata"),
        ):
            with self.subTest(expected=expected), patch(
                "manager.updates.oic.invoke",
                return_value=dict(platform="linux", arch="amd64"),
            ), patch("manager.updates.oic.instance_call", return_value=dict(items=[item])):
                row = self.ask()["components"][0]
            self.assertEqual(row["registry"]["candidates"], [])
            self.assertEqual(
                row["registry"]["conditions"], [dict(code=expected)]
            )

    def test_registry_reports_deprecated_metadata_alongside_valid_candidates(self):
        _, origin = self.configure_registry()
        result = dict(items=[
            self.registry_item(origin, "f" * 64, deprecated=True),
            self.registry_item(origin, "e" * 64, "3.0.0"),
        ])
        with patch("manager.updates.oic.invoke", return_value=dict(
            platform="linux", arch="amd64"
        )), patch("manager.updates.oic.instance_call", return_value=result):
            row = self.ask()["components"][0]
        self.assertEqual(
            [item["digest"] for item in row["registry"]["candidates"]],
            ["e" * 64],
        )
        self.assertEqual(
            row["registry"]["conditions"],
            [dict(code="registry_candidate_deprecated")],
        )


if __name__ == "__main__":
    unittest.main()
