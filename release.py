"""Build redistributable, deterministic manager and OIApp archives without site data."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo

from sdk.contract import CALLS, GROUPS

ROOT = Path(__file__).resolve().parent


def archive(paths, out, prefix=""):
    with ZipFile(out, "x") as package:
        for path in sorted(paths):
            source = ROOT / path
            if source.is_symlink() or not source.resolve().is_relative_to(ROOT):
                raise ValueError("Invalid release input")
            info = ZipInfo(path.removeprefix(prefix))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            body = source.read_bytes()
            if source.suffix in {".py", ".txt", ".json", ".yaml", ".html", ".css", ".js", ".svg"}:
                body = body.replace(b"\r\n", b"\n")
            if path.endswith(".py"):
                compile(body, path, "exec")
            package.writestr(info, body)
    return hashlib.sha256(out.read_bytes()).hexdigest()


def build(output):
    actions = json.loads((ROOT / "app/app.yaml").read_text(encoding="utf-8"))["actions"]
    groups = json.loads((ROOT / "app/services.json").read_text(encoding="utf-8"))
    if set(actions) != set(CALLS) or groups != {
        k: v.split() for k, v in GROUPS.items()
    }:
        raise ValueError(
            "Run python -B -m sdk.generate and review the resulting contract"
        )
    names = [
        "devops.py",
        "bundle.py",
        "requirements.txt",
        "manager/api.py",
        "manager/intake.py",
        "manager/catalog.py",
        "manager/catalog_launch.py",
        "providers/data_service.py",
        "providers/official_apps.py",
        "providers/local_oic.py",
        "providers/local_bundle.py",
        "providers/chat_runner.py",
        "providers/github.py",
        "manager/ingress.py",
        "manager/routing.py",
        "providers/network.py",
        "providers/gateway.py",
        "providers/replicas.py",
        "providers/checks.py",
        "manager/import_sqlite.py",
        "manager/state.py",
        "manager/plan.py",
        "manager/maintenance.py",
        "manager/iteration.py",
        "manager/supervision.py",
        "providers/distribution.py",
        "providers/ra.py",
        "providers/runtime.py",
        "providers/oic.py",
        "web/index.html",
        "web/page.py",
        "web/theme.css",
        "web/app.js",
        "web/symbols.svg",
        "web/fonts/inter.woff2",
        "web/fonts/inter-OFL.txt",
        "web/server.py",
        "web/sessions.py",
        "sdk/manifest.py",
        "sdk/contract.py",
        "executor/jobs.py",
    ]
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as staging:
        scratch = Path(staging)
        digests = {
            "manager.zip": archive(names, scratch / "manager.zip"),
            "loom-devops.zip": archive(
                ["app/worker.py", "app/app.yaml", "app/services.json"],
                scratch / "loom-devops.zip",
                "app/",
            ),
        }
        # sha256sum on Linux treats a CR in a Windows line ending as part of the filename.
        (scratch / "SHA256SUMS").write_bytes(
            "".join(f"{v}  {k}\n" for k, v in digests.items()).encode("ascii")
        )
        output.mkdir()
        for filename in (*digests, "SHA256SUMS"):
            (scratch / filename).replace(output / filename)
    return digests


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(json.dumps(build(parser.parse_args().directory)))
