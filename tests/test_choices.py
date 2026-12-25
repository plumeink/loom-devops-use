"""Discover form options from an in-memory site without running any providers."""

import unittest
from contextlib import nullcontext
from unittest.mock import Mock

from manager.api import call
from manager.plan import deployment_ref
from sdk.contract import Refusal, ACTION_GROUP


class DeploymentChoices(unittest.TestCase):
    def setUp(self):
        self.grant = dict(
            actions=["discover", "status", "preflight", "change_runtime", "unknown"],
            intents=["restart", "unknown"],
            projects=["demo", "new"],
            sources=["main", "pending", "foreign"],
            environments=["test", "offline", "busy"],
            deployments=["*"],
        )
        self.source = dict(
            project="demo",
            current="r2",
            revisions={
                "r1": {"path": "/private/old"},
                "r2": {"path": "/private/current", "digest": "secret"},
                "r3": {"path": "/private/other"},
                "/private/path": {},
            },
            retired=["r1"],
            builder={"token_env": "PRIVATE_TOKEN"},
        )
        slot = dict(project="demo", data={"db": "/private/db"})
        self.site = dict(
            grants={"user": self.grant},
            sources=dict(
                main=self.source,
                pending=dict(self.source, project="new"),
                foreign=dict(self.source, project="hidden"),
                restricted=dict(self.source),
            ),
            environments=dict(
                test=dict(
                    slots=dict(
                        open=slot,
                        occupied=slot,
                        adopted=dict(slot, adopt_only=True),
                        future=dict(project="new"),
                        foreign=dict(project="hidden"),
                    )
                ),
                offline=dict(offline=True, slots={"off": slot}),
                busy=dict(taken_over=True, slots={"busy": slot}),
                other=dict(slots={"other": slot}),
            ),
        )
        self.projects = dict(
            demo=dict(project="demo", source="main"),
            hidden=dict(project="hidden", source="foreign"),
        )
        self.deployments = {
            deployment_ref("test", "occupied"): dict(
                environment="test", project="demo", name="occupied", state="stopped"
            )
        }
        self.db = Mock()
        self.db.site.return_value = self.site
        self.db.atomic.side_effect = nullcontext
        tables = {"project": self.projects, "deployment": self.deployments}
        self.db.all.side_effect = tables.__getitem__

    def discover(self, **args):
        return call(self.db, "user", "discover", dict(include_choices=True, **args))

    def test_options_are_explicit(self):
        for args in ({}, {"include_choices": False}):
            self.assertNotIn("choices", call(self.db, "user", "discover", args))
        with self.assertRaises(Refusal):
            call(self.db, "user", "discover", {"include_choices": "true"})

    def test_only_allowed_references_and_known_actions(self):
        main = dict(
            source="main",
            project="demo",
            registered=True,
            current="r2",
            revisions=["r2", "r3"],
        )
        self.assertEqual(
            self.discover()["choices"],
            dict(
                sources=[main],
                slots=[dict(environment="test", project="demo", name="open")],
                actions=["discover", "status", "preflight", "change_runtime"],
                intents=["restart"],
            ),
        )
        self.grant["actions"] = self.grant["intents"] = ["*"]
        choices = self.discover()["choices"]
        self.assertCountEqual(choices["actions"], ACTION_GROUP)
        self.assertCountEqual(choices["intents"], ["start", "stop", "restart", "scale"])
        self.assertEqual([s["source"] for s in choices["sources"]], ["main", "pending"])
        self.assertEqual([s["name"] for s in choices["slots"]], ["open", "future"])

    def test_official_metadata_is_explicit_scoped_and_approval_aware(self):
        self.grant.update(actions=["*"], approvals=["publish"])
        self.source["official"] = "ra"
        self.site["sources"]["pending"]["official"] = "redis"

        def sources():
            return {s["source"]: s for s in self.discover()["choices"]["sources"]}

        result = sources()
        self.assertEqual(set(result), {"main", "pending"})
        self.assertEqual(result["main"]["official"], "ra")
        self.assertTrue(result["main"]["can_launch"])
        self.assertFalse(result["pending"]["can_launch"])
        self.assertNotIn("secret", str(result))
        self.assertNotIn("path", str(result))
        self.grant["approvals"].append("save_project")
        self.assertTrue(sources()["pending"]["can_launch"])
        self.source["approve_digest"] = True
        self.assertFalse(sources()["main"]["can_launch"])
        self.source["official"] = "unknown-product"
        self.assertNotIn("official", sources()["main"])
        self.source.update(official="ra", github=True)
        self.assertNotIn("official", sources()["main"])

    def test_switching_source_requires_registration_rights(self):
        self.grant["sources"] = ["main", "restricted"]
        self.assertEqual(
            [s["source"] for s in self.discover()["choices"]["sources"]], ["main"]
        )
        self.grant["actions"].append("save_project")
        sources = self.discover()["choices"]["sources"]
        self.assertEqual(
            {s["source"]: s["registered"] for s in sources},
            {"main": True, "restricted": False},
        )

    def test_only_unfiltered_first_page_with_status_and_preflight(self):
        first = self.discover(limit=1)
        self.assertEqual(len(first["items"]), 1)
        self.assertIn("choices", first)
        for args in (
            dict(limit=1, cursor=first["cursor"]),
            dict(kind="project"),
            dict(query="demo"),
            dict(project="demo"),
            dict(environment="test"),
        ):
            with self.subTest(args=args):
                self.assertNotIn("choices", self.discover(**args))
        for single in ("status", "preflight"):
            self.grant["actions"] = ["discover", single]
            self.assertNotIn("choices", self.discover())

    def test_removed_project_requires_registration_and_retired_current_is_omitted(self):
        self.projects["demo"]["removed"] = True
        self.assertEqual(self.discover()["choices"]["sources"], [])
        self.grant["actions"].append("save_project")
        self.source["current"] = "r1"
        main = self.discover()["choices"]["sources"][0]
        self.assertEqual(
            main,
            dict(source="main", project="demo", registered=False, revisions=["r2", "r3"]),
        )

    def test_slot_requires_exact_deployment_scope_and_release_of_ownership(self):
        key = deployment_ref("test", "occupied")
        self.grant["deployments"] = [key]
        self.assertEqual(self.discover()["choices"]["slots"], [])
        self.deployments[key]["state"] = "removed"
        self.assertEqual(
            self.discover()["choices"]["slots"],
            [dict(project="demo", environment="test", name="occupied")],
        )
