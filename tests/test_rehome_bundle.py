import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bundle import rehome_bundle
from sdk.contract import Refusal
from sdk.manifest import sha


class FakeDB:
    site_id = "site"

    def __init__(self, root, site, deployments, release):
        self.path = root
        self.site_data = site
        self.deployments = deployments
        self.release = release
        self.operations = {}
        self.deleted = []
        self.db = SimpleNamespace(execute=self.execute)

    def pending(self):
        return {}

    def site(self):
        return copy.deepcopy(self.site_data)

    def all(self, kind):
        assert kind == "deployment"
        return copy.deepcopy(self.deployments)

    def get(self, kind, key, must=True):
        assert kind == "release" and key == "rel-1"
        return copy.deepcopy(self.release)

    def put(self, kind, key, value):
        if kind == "deployment":
            self.deployments[key] = copy.deepcopy(value)
        else:
            self.operations[key] = copy.deepcopy(value)

    def execute(self, statement, params):
        self.deleted.append(params)
        if statement.startswith("DELETE FROM loom_devops.documents"):
            self.deployments.pop(params[1], None)


class RehomeBundle(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bundle = self.root / "bundle"
        self.bundle.mkdir()
        self.roll = dict(
            project="polaris-a-ra",
            compose_sha256="0" * 64,
            steps=[dict(service="ois", image="sha256:" + "1" * 64, url="http://127.0.0.1/"),
                   dict(service="ra", image="sha256:" + "2" * 64, url="http://127.0.0.1/")],
            files={},
            state="adopted-v1",
        )
        self.write("compose.yaml", {"name": "polaris-a-ra", "services": {
            "ois": {}, "ra": {}, "db": {}
        }})
        self.write("release.lock.json", {"images": {}})
        self.roll["files"] = {
            name: sha(self.bundle / name)
            for name in ("compose.yaml", "release.lock.json")
        }
        self.roll["compose_sha256"] = self.roll["files"]["compose.yaml"]
        (self.bundle / "rollout.json").write_text(json.dumps(self.roll), encoding="utf8")
        self.expect = sha(self.bundle / "rollout.json")
        self.slot = dict(
            project="polaris-a-ra",
            compose="polaris-a-ra",
            services=["ois", "ra"],
            scope="scope",
            adopt_only=True,
            wait=30,
        )
        self.site = dict(
            version=1,
            sources={"polaris-a-ra": dict(
                project="polaris-a-ra", format="compose", current=self.expect
            )},
            environments={
                "host-polaris-a-ra": dict(slots={"application": self.slot}),
                "polaris-a": dict(slots={"all": dict(project="polaris-a-oiapps")}),
            },
            grants={},
        )
        self.old = dict(
            project="polaris-a-ra",
            deployment="dep-old",
            name="application",
            environment="host-polaris-a-ra",
            state="running",
            release_id="rel-1",
            revision=2,
            versions={},
            bindings={},
        )
        self.release = dict(spec=dict(compose=dict(
            project="polaris-a-ra", state="adopted-v1", steps=self.roll["steps"]
        )))
        self.db = FakeDB(self.root, self.site, {"dep-old": self.old}, self.release)
        (self.root / "site.json").write_text(json.dumps(self.site), encoding="utf8")

    def write(self, name, value):
        (self.bundle / name).write_text(json.dumps(value), encoding="utf8")

    def rehome(self):
        return rehome_bundle(
            self.db, self.bundle, self.expect, "polaris-a-ra", "polaris-a", "ra"
        )

    def test_moves_metadata_without_touching_containers(self):
        receipt = self.rehome()
        self.assertTrue(receipt["relocated"])
        self.assertNotIn("dep-old", self.db.deployments)
        deployed = self.db.deployments[receipt["deployment"]]
        self.assertEqual((deployed["environment"], deployed["name"]), ("polaris-a", "ra"))
        site = json.loads((self.root / "site.json").read_text(encoding="utf8"))
        self.assertNotIn("host-polaris-a-ra", site["environments"])
        self.assertEqual(site["environments"]["polaris-a"]["slots"]["ra"], self.slot)
        self.assertEqual(self.db.deleted, [("site", "dep-old")])
        self.assertEqual(len(self.db.operations), 1)

    def test_rejects_occupied_slot_and_changed_topology(self):
        self.site["environments"]["polaris-a"]["slots"]["ra"] = dict(project="other")
        with self.assertRaisesRegex(Refusal, "slot_unavailable"):
            self.rehome()
        self.site["environments"]["polaris-a"]["slots"].pop("ra")
        self.slot["services"] = ["ra", "ois"]
        with self.assertRaisesRegex(Refusal, "not_adopted"):
            self.rehome()


if __name__ == "__main__":
    unittest.main()
