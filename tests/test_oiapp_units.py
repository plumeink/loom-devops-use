import json
import tempfile
import unittest
from pathlib import Path

from manager.api import deployment_units

OIS = "sha256:" + "1" * 64
RA = "sha256:" + "2" * 64
APP = "0" * 64
BUNDLE = "3" * 64
PROJECT = "polaris-a-ra"
APPS = "polaris-a-oiapps"


class FakeDB:
    def __init__(self, release):
        self.release = release

    def get(self, kind, key, must=True):
        assert kind == "release"
        return self.release


def compose_release():
    return dict(
        project=PROJECT,
        artifacts={"ois": OIS, "ra": RA},
        spec=dict(
            compose=dict(steps=[dict(service="ois", image=OIS), dict(service="ra", image=RA)])
        ),
    )


class ComposeUnits(unittest.TestCase):
    def test_children_carry_their_own_image_not_the_deployment_revision(self):
        services, versions = deployment_units(
            FakeDB(compose_release()),
            {},
            dict(project=PROJECT, release_id="rel-1", version="deployment-revision"),
        )
        self.assertEqual(services, ["ois", "ra"])
        self.assertEqual(versions["ois"]["kind"], "compose")
        self.assertEqual(versions["ois"]["digest"], OIS)
        self.assertEqual(versions["ra"]["digest"], RA)
        self.assertNotIn("version", versions["ois"])
        self.assertEqual(versions["ois"]["provenance_status"], "unverified")

    def test_registered_source_is_bound_to_the_exact_digest(self):
        site = {
            "sources": {
                PROJECT: {
                    "project": PROJECT,
                    "provenance": {
                        OIS: dict(
                            digest=OIS,
                            repository="https://github.com/wyw-ai/loom-remote-agent",
                            commit="a" * 40,
                            version="606d175",
                        )
                    },
                }
            }
        }
        _, versions = deployment_units(
            FakeDB(compose_release()), site, dict(project=PROJECT, release_id="rel-1")
        )
        self.assertEqual(versions["ois"]["provenance_status"], "verified")
        self.assertEqual(versions["ois"]["commit"], "a" * 40)
        self.assertEqual(versions["ois"]["version"], "606d175")
        self.assertEqual(
            versions["ois"]["repository"], "https://github.com/wyw-ai/loom-remote-agent"
        )
        self.assertEqual(versions["ra"]["provenance_status"], "unverified")

    def test_repository_without_commit_is_partial_and_mismatch_is_unverified(self):
        site = {
            "sources": {
                PROJECT: {
                    "project": PROJECT,
                    "provenance": {
                        OIS: dict(
                            digest=OIS, repository="https://github.com/yetone/magpie"
                        ),
                        RA: dict(
                            digest="sha256:" + "f" * 64,
                            repository="https://github.com/x/y",
                            commit="b" * 40,
                        ),
                    },
                }
            }
        }
        _, versions = deployment_units(
            FakeDB(compose_release()), site, dict(project=PROJECT, release_id="rel-1")
        )
        self.assertEqual(versions["ois"]["provenance_status"], "partial")
        self.assertNotIn("commit", versions["ois"])
        self.assertEqual(versions["ra"]["provenance_status"], "unverified")
        self.assertNotIn("repository", versions["ra"])


class OIAppUnits(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        app_release = self.root / "apps" / "app.yaml"
        bundle_release = self.root / "bundles" / "bundle.yaml"
        app_release.parent.mkdir()
        bundle_release.parent.mkdir()
        app_release.write_text(json.dumps({"version": 1, "app": {"version": "1.2.3"}}))
        bundle_release.write_text(json.dumps({"version": 1, "bundle": {"version": "2.0.0"}}))
        self.release = {
            "project": APPS,
            "spec": {
                "sequence": ["app", "bundle"],
                "document": {
                    "artifacts": {
                        "app": {
                            "kind": "oiapp",
                            "source": "offline",
                            "package": "app",
                            "version": APP,
                        },
                        "bundle": {
                            "kind": "oiapp",
                            "source": "offline",
                            "package": "bundle:workspace",
                            "version": BUNDLE,
                        },
                    },
                    "units": {
                        "app": {"provider": "oic", "artifact": "app"},
                        "bundle": {"provider": "oic", "artifact": "bundle"},
                    },
                },
            },
        }
        self.site = {
            "environments": {
                "polaris-a": {
                    "slots": {
                        "all": {
                            "units": {
                                "app": {"releases": {APP: str(app_release)}},
                                "bundle": {
                                    "releases": {BUNDLE: str(bundle_release)},
                                    "bundle_packages": ["filesystem", "shell", "skills", "workspace"],
                                },
                            }
                        }
                    }
                }
            }
        }
        self.deployment = {"environment": "polaris-a", "name": "all", "release_id": "rel-1"}

    def units(self):
        return deployment_units(FakeDB(self.release), self.site, self.deployment)

    def test_exposes_oic_units_and_manifest_versions(self):
        services, versions = self.units()
        self.assertEqual(services, ["app", "bundle"])
        self.assertEqual(versions["app"]["kind"], "oiapp")
        self.assertEqual(versions["app"]["version"], "1.2.3")
        self.assertEqual(versions["app"]["digest"], APP)
        self.assertEqual(versions["app"]["provenance_status"], "unverified")
        self.assertEqual(versions["bundle"]["kind"], "bundle")
        self.assertEqual(versions["bundle"]["version"], "2.0.0")
        self.assertEqual(versions["bundle"]["digest"], BUNDLE)
        self.assertEqual(
            versions["bundle"]["members"], ["filesystem", "shell", "skills", "workspace"]
        )

    def test_registered_source_is_bound_to_the_package_digest(self):
        self.site["sources"] = {
            "oiapps": {
                "project": APPS,
                "provenance": {
                    APP: dict(
                        digest=APP,
                        repository="https://github.com/wyw-ai/loom-oi",
                        commit="c" * 40,
                    )
                },
            }
        }
        _, versions = self.units()
        self.assertEqual(versions["app"]["provenance_status"], "verified")
        self.assertEqual(versions["app"]["commit"], "c" * 40)
        self.assertEqual(versions["app"]["version"], "1.2.3")
        self.assertEqual(versions["bundle"]["provenance_status"], "unverified")

    def test_unreadable_manifest_never_turns_the_digest_into_a_version(self):
        units = self.site["environments"]["polaris-a"]["slots"]["all"]["units"]
        units["app"]["releases"][APP] = str(self.root / "missing.yaml")
        _, versions = self.units()
        self.assertEqual(versions["app"]["digest"], APP)
        self.assertNotIn("version", versions["app"])


if __name__ == "__main__":
    unittest.main()
