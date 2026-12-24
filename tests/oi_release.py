"""Isolated end-to-end package publishing through the OIC management instance.

Run ONLY in a network-disabled, non-root container. Accepts the two-file
example created by One; the runtime executes the application being tested.
"""

import argparse
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from contextlib import ExitStack
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from executor.jobs import drain
from manager.api import call
from manager.state import Store
from providers import oic
from sdk.contract import Refusal, compact, loads
from sdk.manifest import sha, snapshot


def run(root, project, consumer=None, upgrade=None):
    with ExitStack() as stack:
        db = Store(root / "manager")
        stack.callback(db.close)
        # Keep the manager connection out of the RA and OIC subprocesses.
        database = os.environ.pop("LOOM_DEVOPS_DATABASE_URL")
        stack.callback(os.environ.__setitem__, "LOOM_DEVOPS_DATABASE_URL", database)
        bins = Path(
            os.environ.get("LOOM_OI_BIN", "/opt/loom/loom-one/target/one-workbench")
        )
        package = "rhythm-use"
        pinned = {}
        revisions = {}
        for version in ["one", "two"]:
            candidate = root / version
            candidate.mkdir()
            zipfile_path = root / (version + ".zip")
            if version == "one":
                shutil.copyfile(project, zipfile_path)
            elif upgrade:
                shutil.copyfile(upgrade, zipfile_path)
            else:
                with (
                    zipfile.ZipFile(project) as src,
                    zipfile.ZipFile(zipfile_path, "w") as output,
                ):
                    assert set(src.namelist()) == {"app.yaml", "worker.py"}
                    output.writestr("app.yaml", src.read("app.yaml"))
                    output.writestr(
                        "worker.py",
                        src.read("worker.py") + b"\n# reviewed second revision\n",
                    )
            version_id = sha(zipfile_path)
            assert version_id not in pinned
            pinned[version_id] = str(zipfile_path)
            (candidate / "spec.json").write_text(
                compact(
                    dict(
                        version=1,
                        project="music",
                        artifacts=dict(
                            app=dict(
                                kind="oiapp",
                                source="offline",
                                package=package,
                                version=version_id,
                            )
                        ),
                        units=dict(meter=dict(provider="oic", artifact="app")),
                    )
                )
            )
            revisions[version] = dict(path=str(candidate), digest=snapshot(candidate))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            addr = "127.0.0.1:" + str(sock.getsockname()[1])
        origin = "http://" + addr
        keys = {
            key: secrets.token_hex(32) for key in ("ADMIN", "LINK", "MANAGE", "USE")
        }
        os.environ["LAB_CONTROL"] = keys["MANAGE"]
        stack.callback(os.environ.pop, "LAB_CONTROL")
        actions = [
            "list_apps",
            "inspect_app",
            "plan_install",
            "install_app",
            "start_instance",
            "stop_instance",
            "upgrade_app",
            "remove_instance",
            "uninstall_app",
        ]
        server = dict(
            version=1,
            state_dir=".ois",
            admin=dict(token_env="ADMIN"),
            server=dict(listen=addr, public_url=origin, data_file="state.json"),
            channels=dict(
                studio=dict(
                    expected_host_id="studio",
                    credential_env="LINK",
                    management_actions=actions,
                    management_credential_env="MANAGE",
                )
            ),
            instance_grants=[dict(channel="studio", app="meter", actions=["measure"],
                                  access=dict(credential_env="USE"))],
        )
        (root / "link").write_text(keys["LINK"])
        client = dict(
            version=1,
            state_dir=".oic",
            host=dict(id="studio", name="studio"),
            channel=dict(id="studio"),
            ois=dict(url=origin, credential_file="link"),
            management=dict(
                actions=actions, trusted_packages={v: k for k, v in pinned.items()}
            ),
        )
        if consumer:
            consumer.configure(server, keys)
        for role, settings in [("ois", server), ("oic", client)]:
            path = root / (role + ".yaml")
            path.write_text(compact(settings))
            cmd = [str(bins / role), "--config", str(path)]
            env = dict(PATH=os.environ["PATH"], HOME=str(root), LANG="C.UTF-8")

            def control(*args, cmd=cmd, env=env, role=role):
                subprocess.run(
                    [*cmd, *args],
                    cwd=root,
                    env=dict(env, **keys) if role == "ois" else env,
                    check=True,
                    stdout=subprocess.DEVNULL,
                    timeout=20,
                )

            control("start")
            stack.callback(control, "stop")
        target = dict(
            provider="oic",
            url=origin,
            host="studio",
            channel="studio",
            token_env="LAB_CONTROL",
            package=package,
            instance="meter",
            exports=dict(actions=["measure"]),
            releases=pinned,
        )

        def ready():
            for _ in range(50):
                try:
                    oic.invoke(target, "list_apps")
                    return
                except Refusal:
                    time.sleep(0.1)
            oic.invoke(target, "list_apps")

        ready()
        if consumer:
            consumer.start(stack, root, keys, origin, bins)
        slot = dict(project="music", units=dict(meter=target))
        source = dict(project="music", current="one", revisions=revisions)
        (db.path / "site.json").write_text(
            compact(
                dict(
                    version=1,
                    sources=dict(project=source),
                    environments=dict(studio=dict(slots=dict(beat=slot))),
                )
            )
        )

        def change(action, **args):
            if action != "healthcheck":
                plan = call(db, "@local", "preflight", dict(action=action, input=args))
                assert plan["state"] == "ready", plan
                args = dict(plan_ref=plan["plan_ref"], confirm=True)
            receipt = call(db, "@local", action, args)
            drain(db)
            op = call(
                db,
                "@local",
                "get_operation",
                dict(operation_id=receipt["operation_id"]),
            )
            assert op["status"] == "succeeded", op
            print(action, op["status"], flush=True)
            return op

        def measure(revised=False):
            raw = compact(
                dict(
                    instance_ref=oic.instance_ref("studio", "studio", "meter", package),
                    action="measure",
                    arguments=dict(timestamps=[3, 4, 10, 14]),
                    expected_source=dict(
                        channel="studio", app="meter", action="measure"
                    ),
                )
            ).encode()
            request = urllib.request.Request(
                origin + "/api/v1/exec",
                raw,
                {
                    "Authorization": "Bearer " + keys["USE"],
                    "Content-Type": "application/json",
                },
            )
            with urllib.request.urlopen(request, timeout=8) as res:
                result = loads(res.read())["result"]
                expected = dict(intervals=[1, 6, 4], max_interval=6)
                if revised:
                    expected["total_ms"] = 11
                assert result == expected, result
                print("verified consumer", result, flush=True)
            wrong = urllib.request.Request(
                origin + "/api/v1/exec",
                raw,
                {
                    "Authorization": "Bearer " + keys["MANAGE"],
                    "Content-Type": "application/json",
                },
            )
            try:
                with urllib.request.urlopen(wrong, timeout=8) as res:
                    assert not loads(res.read()).get("result")
            except urllib.error.HTTPError as e:
                assert e.code in (401, 403, 404)

        change(
            "save_project",
            project="music",
            source="project",
            manifest="spec.json",
            mode="create",
        )
        first = change(
            "publish",
            project="music",
            revision="one",
            environment="studio",
            name="beat",
        )
        ref = first["deployment"]
        measure()
        if consumer:
            consumer.select()
            consumer.use()
        control("stop")
        control("start")
        ready()
        change("healthcheck", deployment=ref)
        measure()
        change("publish", deployment=ref, revision="two")
        measure(bool(upgrade))
        if consumer:
            consumer.use(bool(upgrade))
        change("rollback", deployment=ref, release_id=first["release_id"])
        measure()
        if consumer:
            consumer.restart()
            consumer.use()
            consumer.revoke()
        change("change_runtime", deployment=ref, intent="stop")
        change("change_runtime", deployment=ref, intent="start")
        change("undeploy", deployment=ref)
        assert not any(
            row["name"] == package for row in oic.invoke(target, "list_apps")["apps"]
        )


if __name__ == "__main__":
    if not (
        Path("/.dockerenv").exists()
        and os.geteuid() != 0
        and socket.if_nameindex() == [(1, "lo")]
    ):
        raise SystemExit("Use a non-root Linux container with --network none")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument(
        "--upgrade", type=Path, help="Second reviewed package adding total_ms"
    )
    parser.add_argument("--with-ra", action="store_true")
    args = parser.parse_args()
    consumer = None
    if args.with_ra:
        from ra_consumer import Consumer

        consumer = Consumer()
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp), args.project.resolve(), consumer, args.upgrade)
