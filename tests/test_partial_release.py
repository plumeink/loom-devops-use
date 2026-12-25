import unittest
from copy import deepcopy

from manager.releases import (
    merge_release_artifacts,
    partial_release,
    selected_artifacts,
    selected_sequence,
)
from sdk.contract import Refusal, check


def manifest_release(version_a, version_b, *, release_id="rel-old", revision="r1"):
    return dict(
        project="demo",
        source="source",
        release_id=release_id,
        revision=revision,
        digest="a" * 64,
        spec=dict(
            sequence=["alpha", "beta"],
            document=dict(
                artifacts={
                    "a": dict(kind="oiapp", source="offline", package="alpha", version=version_a),
                    "b": dict(kind="oiapp", source="offline", package="beta", version=version_b),
                },
                units={
                    "alpha": dict(provider="oic", artifact="a"),
                    "beta": dict(provider="oic", artifact="b"),
                },
                maintenance=dict(on_failure="rollback"),
            ),
        ),
    )


def compose_release(image_a, image_b, *, release_id="rel-old", revision="r1"):
    return dict(
        project="demo",
        source="source",
        release_id=release_id,
        revision=revision,
        digest="b" * 64,
        spec=dict(
            sequence=["alpha", "beta"],
            compose=dict(
                project="demo",
                endpoints={},
                steps=[
                    dict(service="alpha", image=image_a, url="http://127.0.0.1:8001/"),
                    dict(service="beta", image=image_b, url="http://127.0.0.1:8002/"),
                ],
            ),
        ),
    )


class PartialRelease(unittest.TestCase):
    def test_manifest_keeps_unselected_artifacts_and_records_selection(self):
        previous = manifest_release("1" * 64, "2" * 64)
        candidate = manifest_release("3" * 64, "4" * 64, release_id="rel-new", revision="r2")
        before = deepcopy((previous, candidate))
        hybrid = partial_release(previous, candidate, ["alpha"])
        artifacts = hybrid["spec"]["document"]["artifacts"]
        self.assertEqual(artifacts["a"]["version"], "3" * 64)
        self.assertEqual(artifacts["b"]["version"], "2" * 64)
        self.assertEqual(hybrid["selection"], dict(components=["alpha"], base_release_id="rel-old"))
        self.assertEqual(hybrid["revision"], "r2")
        self.assertEqual((previous, candidate), before)

    def test_manifest_keeps_unreferenced_artifacts_immutable(self):
        previous = manifest_release("1" * 64, "2" * 64)
        candidate = manifest_release("3" * 64, "4" * 64)
        for release in (previous, candidate):
            release["spec"]["document"]["artifacts"]["unused"] = dict(
                kind="oiapp", source="offline", package="unused", version="5" * 64
            )
        candidate["spec"]["document"]["artifacts"]["unused"]["version"] = "6" * 64
        hybrid = partial_release(previous, candidate, ["alpha"])
        self.assertEqual(
            hybrid["spec"]["document"]["artifacts"]["unused"]["version"], "5" * 64
        )

    def test_compose_keeps_unselected_images(self):
        previous = compose_release("sha256:" + "1" * 64, "sha256:" + "2" * 64)
        candidate = compose_release("sha256:" + "3" * 64, "sha256:" + "4" * 64)
        hybrid = partial_release(previous, candidate, ["beta"])
        steps = {step["service"]: step for step in hybrid["spec"]["compose"]["steps"]}
        self.assertEqual(steps["alpha"]["image"], "sha256:" + "1" * 64)
        self.assertEqual(steps["beta"]["image"], "sha256:" + "4" * 64)
        self.assertEqual(hybrid["selection"]["components"], ["beta"])

    def test_selected_sequence_follows_release_order(self):
        self.assertEqual(selected_sequence(dict(sequence=["a", "b", "c"]), ["c", "a"]), ["a", "c"])
        self.assertEqual(selected_sequence(dict(sequence=["a"]), None), ["a"])
        previous = manifest_release("1" * 64, "2" * 64)
        self.assertEqual(selected_artifacts(previous["spec"], ["beta"]), {"b"})
        self.assertEqual(
            selected_artifacts(compose_release("one", "two")["spec"], ["alpha"]),
            {"alpha"},
        )

    def test_rejects_unknown_duplicate_and_topology_changes(self):
        previous = manifest_release("1" * 64, "2" * 64)
        candidate = manifest_release("3" * 64, "4" * 64)
        with self.assertRaisesRegex(Refusal, "unknown_component"):
            partial_release(previous, candidate, ["missing"])
        with self.assertRaisesRegex(Refusal, "duplicate_component"):
            partial_release(previous, candidate, ["alpha", "alpha"])
        changed = deepcopy(candidate)
        changed["spec"]["sequence"] = ["alpha", "beta", "gamma"]
        with self.assertRaisesRegex(Refusal, "topology_change_requires_handoff"):
            partial_release(previous, changed, ["alpha"])

    def test_rejects_source_or_unit_changes(self):
        previous = manifest_release("1" * 64, "2" * 64)
        candidate = manifest_release("3" * 64, "4" * 64)
        candidate["source"] = "other"
        with self.assertRaisesRegex(Refusal, "partial_update_requires_full_publish"):
            partial_release(previous, candidate, ["alpha"])
        candidate = manifest_release("3" * 64, "4" * 64)
        candidate["spec"]["document"]["units"]["beta"]["ready"] = ["check"]
        with self.assertRaisesRegex(Refusal, "partial_update_requires_full_publish"):
            partial_release(previous, candidate, ["alpha"])

    def test_rejects_shared_artifact_version_conflict(self):
        previous = manifest_release("1" * 64, "2" * 64)
        candidate = manifest_release("3" * 64, "4" * 64)
        candidate["spec"]["document"]["units"]["beta"]["artifact"] = "a"
        candidate["spec"]["document"]["artifacts"].pop("b")
        previous["spec"]["document"]["units"]["beta"]["artifact"] = "a"
        previous["spec"]["document"]["artifacts"].pop("b")
        with self.assertRaisesRegex(Refusal, "partial_update_requires_full_publish"):
            partial_release(previous, candidate, ["alpha"])

    def test_rejects_compose_endpoint_change(self):
        previous = compose_release("sha256:" + "1" * 64, "sha256:" + "2" * 64)
        candidate = compose_release("sha256:" + "3" * 64, "sha256:" + "4" * 64)
        candidate["spec"]["compose"]["endpoints"] = {"new": {}}
        with self.assertRaisesRegex(Refusal, "partial_update_requires_full_publish"):
            partial_release(previous, candidate, ["alpha"])


class PartialArtifacts(unittest.TestCase):
    def test_selected_outputs_inherit_all_unselected_artifacts(self):
        previous = manifest_release("1" * 64, "2" * 64)
        previous["artifacts"] = dict(a="old-a", b="old-b")
        candidate = manifest_release("3" * 64, "2" * 64)
        candidate["artifacts"] = dict(a="new-a")
        self.assertEqual(
            merge_release_artifacts(previous, candidate, ["alpha"]),
            dict(a="new-a", b="old-b"),
        )

    def test_shared_artifact_cannot_fork_its_runtime_digest(self):
        previous = manifest_release("1" * 64, "2" * 64)
        previous["spec"]["document"]["units"]["beta"]["artifact"] = "a"
        previous["spec"]["document"]["artifacts"].pop("b")
        previous["artifacts"] = dict(a="old-a")
        candidate = deepcopy(previous)
        candidate["artifacts"] = dict(a="new-a")
        with self.assertRaisesRegex(Refusal, "partial_update_requires_full_publish"):
            merge_release_artifacts(previous, candidate, ["alpha"])
        candidate["artifacts"] = dict(a="old-a")
        self.assertEqual(
            merge_release_artifacts(previous, candidate, ["alpha"]),
            dict(a="old-a"),
        )

    def test_incomplete_peer_artifact_set_requires_full_publish(self):
        previous = manifest_release("1" * 64, "2" * 64)
        previous["artifacts"] = dict(a="old-a")
        candidate = manifest_release("3" * 64, "2" * 64)
        candidate["artifacts"] = dict(a="new-a")
        with self.assertRaisesRegex(Refusal, "partial_update_requires_full_publish"):
            merge_release_artifacts(previous, candidate, ["alpha"])


class ComponentWireContract(unittest.TestCase):
    def test_publish_accepts_a_unique_component_subset(self):
        check("publish", dict(
            deployment="dep-1", revision="r2", components=["alpha", "beta"]
        ), True)

    def test_publish_rejects_empty_duplicate_and_invalid_components(self):
        for components in ([], ["alpha", "alpha"], [""], ["bad name"], ["a"] * 65, [1]):
            with self.subTest(components=components), self.assertRaises(Refusal):
                check("publish", dict(
                    deployment="dep-1", revision="r2", components=components
                ), True)

    def test_components_are_only_a_publish_preflight_field(self):
        with self.assertRaisesRegex(Refusal, "invalid_fields"):
            check("deploy", dict(
                deployment="dep-1", release_id="rel-1", components=["alpha"]
            ), True)
        with self.assertRaisesRegex(Refusal, "invalid_fields"):
            check("publish", dict(
                plan_ref="plan-1", confirm=True, components=["alpha"]
            ))


if __name__ == "__main__":
    unittest.main()
