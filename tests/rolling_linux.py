"""Run on a disposable Linux site with cached images. Uses only its own Compose project."""

import os
import socket
import sys
import tempfile
import threading
import urllib.request
import uuid
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from executor.jobs import drain
from manager.api import call
from manager.state import Store
from providers.runtime import docker, image_id
from sdk.contract import compact
from sdk.manifest import sha, snapshot


def trial(root, db):
    project = "one-trial-" + uuid.uuid4().hex[:10]
    ports = []
    for _ in range(2):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            ports.append(s.getsockname()[1])
    assert len(set(ports)) == 2
    revisions = {}
    nginx = image_id("nginx:1.28-alpine")
    python = image_id("python:3.11.14-slim-bookworm")
    for revision in ("first", "second", "bad"):
        directory = root / revision
        directory.mkdir()
        services = {}
        steps = []
        for i, name in enumerate(("web-a", "web-b")):
            image = nginx if revision == "first" else python
            services[name] = dict(
                image=image, pull_policy="never", ports=["127.0.0.1:%d:80" % ports[i]]
            )
            if image == python:
                services[name]["command"] = [
                    "python",
                    "-m",
                    "http.server",
                    "80",
                    "--directory",
                    "/tmp",
                ]
            path = "/bad-missing" if revision == "bad" and i else "/"
            steps.append(
                dict(
                    service=name,
                    image=image,
                    url="http://127.0.0.1:%d%s" % (ports[i], path),
                )
            )
        file = directory / "compose.yaml"
        net = os.environ.get("LOOM_TRIAL_SUBNET")
        networks = (
            dict(default=dict(ipam=dict(config=[dict(subnet=net)]))) if net else {}
        )
        file.write_text(compact(dict(services=services, networks=networks)))
        (directory / "rollout.json").write_text(
            compact(dict(project=project, steps=steps, compose_sha256=sha(file)))
        )
        revisions[revision] = dict(path=str(directory), digest=snapshot(directory))
    config = dict(
        version=1,
        sources=dict(
            reviewed=dict(
                format="compose", project="site", current="first", revisions=revisions
            )
        ),
        environments=dict(
            local=dict(
                slots=dict(
                    example=dict(
                        project="site",
                        compose=project,
                        services=["web-a", "web-b"],
                        wait=3,
                    )
                )
            )
        ),
    )
    (db.path / "site.json").write_text(compact(config))

    def run(a, **i):
        def invoke(name, **args):
            return call(db, "@local", name, args)

        pre = invoke("preflight", action=a, input=i)
        assert pre["state"] == "ready", pre
        submit = dict(plan_ref=pre["plan_ref"], confirm=True)
        job = invoke(a, **submit)
        assert invoke(a, **submit) == job
        drain(db)
        done = invoke("get_operation", plan_ref=pre["plan_ref"])
        assert invoke(a, **submit) == done
        print(a, done, flush=True)
        return done

    samples = []
    stop = threading.Event()

    def poll():
        while not stop.is_set():
            live = 0
            for port in ports:
                try:
                    with urllib.request.urlopen(
                        "http://127.0.0.1:%d/" % port, timeout=0.5
                    ) as r:
                        live += r.status == 200
                except Exception:
                    pass
            samples.append(live)
            stop.wait(0.08)

    watcher = threading.Thread(target=poll, daemon=True)
    try:
        run("save_project", mode="create", project="site", source="reviewed")
        first = run(
            "publish",
            project="site",
            name="example",
            environment="local",
            revision="first",
        )
        assert first["status"] == "succeeded"
        target = dict(deployment=first["deployment"])
        watcher.start()
        second = run("publish", **target, revision="second")
        assert second["status"] == "succeeded"
        reverted = run("rollback", **target, release_id=first["release_id"])
        assert reverted["status"] == "succeeded"
        bad = run("publish", **target, revision="bad")
        assert bad["status"] == "failed" and bad.get("recovery") == "restored"
        assert bad["actual"] == first["release_id"]
        stop.set()
        watcher.join()
        print(
            "SAMPLES",
            len(samples),
            "both_down",
            samples.count(0),
            "one_down",
            samples.count(1),
        )
        assert samples and min(samples) >= 1
        print("ROLLING_LINUX_OK", flush=True)
    finally:
        stop.set()
        docker(
            "compose",
            "-p",
            project,
            "-f",
            str(root / "first" / "compose.yaml"),
            "down",
            "--timeout",
            "3",
        )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
        root = Path(folder).resolve()
        with closing(Store(root / "manager")) as db:
            trial(root, db)
