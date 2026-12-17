import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import subprocess
import sys
from zipfile import ZipFile

from bundle import maintenance_delta
from release import build
from providers.oic import approved
from sdk.contract import Refusal


class Delivery(unittest.TestCase):
    def test_install_without_checkout(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            hashes = build(base / "out")
            self.assertEqual(hashes, build(base / "again"))
            self.assertEqual(
                (base / "out" / "SHA256SUMS").read_bytes(),
                b"".join(f"{digest}  {name}\n".encode("ascii") for name, digest in hashes.items()),
            )
            with ZipFile(base / "out" / "manager.zip") as z:
                self.assertNotIn("site.json", z.namelist())
                z.extractall(base / "package")
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "devops.py",
                    "--state",
                    str(base / "state"),
                    "init",
                ],
                cwd=base / "package",
                check=True,
            )
            result = subprocess.check_output(
                [
                    sys.executable,
                    "-B",
                    "devops.py",
                    "--state",
                    str(base / "state"),
                    "call",
                    "discover",
                    "{}",
                ],
                cwd=base / "package",
            )
            self.assertEqual(json.loads(result), {"items": []})
            self.assertEqual(
                json.loads(subprocess.check_output(
                    [sys.executable, "-B", "devops.py", "--state", str(base / "state"), "supervise"],
                    cwd=base / "package",
                )), []
            )
            with ZipFile(base / "out" / "loom-devops.zip") as z:
                self.assertEqual(
                    set(z.namelist()), {"app.yaml", "worker.py", "services.json"}
                )
                self.assertEqual(len(json.loads(z.read("app.yaml"))["actions"]), 20)
                self.assertEqual(len(json.loads(z.read("services.json"))), 5)

    def test_offline_epoch(self):
        old = {
            "services": {
                "writer": dict(image="a", volumes=["one"]),
                "replica": dict(image="r"),
            }
        }
        changed = {
            "services": {
                "writer": dict(image="b", volumes=["one"]),
                "replica": dict(image="r"),
            }
        }
        maintenance_delta(old, changed, ["writer"], ["replica"])
        for key in ("replica", "unverified"):
            with self.assertRaises(Refusal):
                maintenance_delta(old, changed, [key], ["replica"])
        changed["services"]["writer"]["volumes"] = ["two"]
        with self.assertRaises(Refusal):
            maintenance_delta(old, changed, ["writer"], ["replica"])

    def test_app_package_scope(self):
        digest = "a" * 64
        target = dict(
            url="http://127.0.0.1:9999",
            host="lab",
            channel="lab",
            token_env="MANAGE",
            instance="instance",
            package="app",
            releases={digest: "/reviewed/app.zip"},
            service={"name": "count", "actions": ["count"]},
        )
        approved(target, "app", digest)
        for conf, name, sha in [
            (target, "other", digest),
            (target, "app", "f" * 64),
            (dict(target, url="http://outside.example"), "app", digest),
        ]:
            with self.assertRaises(Refusal):
                approved(conf, name, sha)
