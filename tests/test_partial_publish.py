"""Isolated two-unit proof that component publish never touches its peers."""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

from executor.jobs import drain
from manager.api import call
from manager.state import Store
from sdk.contract import ACTION_GROUP, compact
from sdk.manifest import snapshot


ADAPTER = """
import hashlib,json,pathlib,sys
payload=json.load(sys.stdin)
root=pathlib.Path(sys.argv[1])
if payload['action']=='build':
    value=payload['revision']+':'+payload['artifact']
    print(json.dumps(dict(ok=True,digest=hashlib.sha256(value.encode()).hexdigest())))
else:
    if payload['action']=='apply':
        (root/(payload['unit']+'.current')).write_text(payload['artifact'])
    print(json.dumps(dict(ok=True)))
with (root/'events').open('a') as stream:
    stream.write(json.dumps(payload)+chr(10))
"""


def artifact(revision, name):
    return hashlib.sha256((revision + ":" + name).encode()).hexdigest()


class PartialPublish(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = Store(self.root / "state")
        self.addCleanup(self.db.close)
        self.argv = [sys.executable, "-c", ADAPTER, str(self.root)]
        revisions = {}
        for revision, version in (("one", "1"), ("two", "2")):
            folder = self.root / revision
            folder.mkdir()
            document = dict(
                version=1,
                project="demo",
                artifacts={
                    name: dict(
                        kind="binary",
                        source="offline",
                        binary="sample",
                        version=version,
                    )
                    for name in ("alpha", "beta")
                },
                units={
                    name: dict(provider="native", artifact=name)
                    for name in ("alpha", "beta")
                },
                maintenance=dict(on_failure="rollback"),
            )
            (folder / "app.json").write_text(compact(document))
            (folder / "version").write_text(revision)
            revisions[revision] = dict(path=str(folder), digest=snapshot(folder))
        units = {
            name: dict(provider="native", argv=self.argv)
            for name in ("alpha", "beta")
        }
        grant = dict(
            actions=list(ACTION_GROUP),
            approvals=["*"],
            projects=["demo"],
            environments=["team"],
            deployments=["*"],
            intents=["*"],
            data=[],
            sources=["source"],
            audit=["*"],
        )
        self.site = dict(
            version=1,
            sources=dict(source=dict(
                project="demo",
                current="two",
                revisions=revisions,
                builder=dict(argv=self.argv),
            )),
            environments=dict(team=dict(slots=dict(primary=dict(
                project="demo",
                units=units,
                compatible=True,
            )))),
            grants=dict(operator=grant),
        )
        (self.db.path / "site.json").write_text(compact(self.site))
        self.change("save_project", mode="create", project="demo", source="source",
                    manifest="app.json")
        self.first = self.change(
            "publish", project="demo", environment="team", name="primary", revision="one"
        )
        self.target = dict(deployment=self.first["deployment"])
        self.assertEqual(self.current("alpha"), artifact("one", "alpha"))
        self.assertEqual(self.current("beta"), artifact("one", "beta"))

    def current(self, unit):
        return (self.root / (unit + ".current")).read_text()

    def events(self):
        path = self.root / "events"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    def ask(self, action, params):
        return call(self.db, "operator", action, params)

    def change(self, action, **params):
        preview = self.ask("preflight", dict(action=action, input=params))
        self.assertEqual(preview["state"], "ready", preview)
        args = dict(plan_ref=preview["plan_ref"], confirm=True)
        self.ask(action, args)
        drain(self.db)
        result = self.ask(action, args)
        self.assertEqual(result["status"], "succeeded", result)
        return result

    def test_selected_component_builds_and_applies_only_its_artifact(self):
        before = len(self.events())
        result = self.change(
            "publish", revision="two", components=["alpha"], **self.target
        )
        events = self.events()[before:]
        self.assertEqual(
            [event["artifact"] for event in events if event["action"] == "build"],
            ["alpha"],
        )
        self.assertEqual(
            [event["unit"] for event in events if event["action"] == "apply"],
            ["alpha"],
        )
        self.assertEqual(self.current("alpha"), artifact("two", "alpha"))
        self.assertEqual(self.current("beta"), artifact("one", "beta"))
        release = self.db.get("release", result["release_id"])
        self.assertEqual(release["artifacts"], dict(
            alpha=artifact("two", "alpha"),
            beta=artifact("one", "beta"),
        ))
        self.assertEqual(release["spec"]["document"]["artifacts"]["beta"]["version"], "1")
        self.assertEqual(release["selection"], dict(
            components=["alpha"], base_release_id=self.first["release_id"]
        ))
        self.assertEqual(self.db.get("operation", result["operation_id"])["components"],
                         ["alpha"])

        before = len(self.events())
        second = self.change(
            "publish", revision="two", components=["beta"], **self.target
        )
        events = self.events()[before:]
        self.assertEqual(
            [event["artifact"] for event in events if event["action"] == "build"],
            ["beta"],
        )
        self.assertEqual(
            [event["unit"] for event in events if event["action"] == "apply"],
            ["beta"],
        )
        self.assertEqual(self.current("alpha"), artifact("two", "alpha"))
        self.assertEqual(self.current("beta"), artifact("two", "beta"))
        release = self.db.get("release", second["release_id"])
        self.assertEqual(release["artifacts"], dict(
            alpha=artifact("two", "alpha"),
            beta=artifact("two", "beta"),
        ))


if __name__ == "__main__":
    unittest.main()
