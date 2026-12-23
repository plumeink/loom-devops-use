"""Fresh Registry, OIS, OIC and optionally RA. Run generated or pinned reviewed test code."""

import argparse
from contextlib import ExitStack, closing, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from manager.iteration import command
from manager.state import Store
from providers import oic
from providers.distribution import artifact_server
from sdk.contract import Refusal, compact


def eventual(call):
    for _ in range(120):
        try:
            result = call()
            if result:
                return result
        except (OSError, Refusal, subprocess.CalledProcessError):
            pass
        time.sleep(0.15)
    return call()


def propose(folder, version, *, regression=None):
    import one_app

    action = "measure"
    package = folder / "rhythm-use"
    if not package.exists():
        one_app.new(package, action)
    manifest = json.loads((package / "app.yaml").read_text())
    manifest["actions"][action]["input_schema"] = dict(
        type="object",
        required=["timestamps"],
        properties=dict(timestamps=dict(type="array", minItems=version, items=dict(type="integer"))),
    )
    (package / "app.yaml").write_text(compact(manifest))
    code = """    ts=data["timestamps"]
    steps = [b-a for a,b in zip(ts,ts[1:])]
    result={"intervals":steps,"max_interval":max(steps)}
"""
    if version > 1:
        code += '    result["total_ms"]=sum(steps)\n'
    if version == 3:
        code += '    result["total_ms"]+=1\n'
    if version == 2 and regression:
        code += f'    if __import__("pathlib").Path({str(regression)!r}).exists(): result["total_ms"]+=1\n'
    code += "    return result"
    (package / "worker.py").write_text(
        one_app.WORKER.replace("ACTION", action).replace(
            '    return {"message": data["text"]}', code
        )
    )
    with redirect_stdout(StringIO()) as out:
        one_app.pack(package, str(version) + ".0.0")
    digest = json.loads(out.getvalue())["sha256"]
    one_app.test(package, action, '{"timestamps":[1,3,4]}', digest, f"r{version}")


def run(root, stack, bins, app, consumer=None, local_ra=False, supervised=False):
    db = Store(root / "manager")
    stack.callback(db.close)
    # The RA harness and One app launch their own children from this environment.
    database = os.environ.pop("LOOM_DEVOPS_DATABASE_URL")
    stack.callback(os.environ.__setitem__, "LOOM_DEVOPS_DATABASE_URL", database)
    import one_app

    projects = root / "projects"
    projects.mkdir()
    one_app.PROJECT = projects
    one_app.RECEIPTS = db.path / "receipts/music"
    ext = ".exe" if os.name == "nt" else ""
    one_app.OIC = str(bins / ("oic" + ext))
    reviewed = Path(one_app.__file__).parent / "reviewed"
    marker = root / "regression"
    if reviewed.is_dir() and reviewed == Path("/example/reviewed"):
        assert not supervised, "Do not inject regression into external releases"
        for f in reviewed.iterdir():
            (projects / f.name).write_bytes(f.read_bytes())
        # Fault injection is always synthetic, never damage a real application.
        propose(projects, 3)
    else:
        for i in (1, 2, 3):
            propose(projects, i, regression=marker if supervised else None)
    travel = os.environ.get("TRAVEL_FIXTURE") == "1"
    service = stack.enter_context(artifact_server(db.path, 39681 if travel else 0))
    threading.Thread(target=service.serve_forever, daemon=True).start()
    stack.callback(service.shutdown)
    artifact_origin = "http://127.0.0.1:" + str(service.server_port)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 39680 if travel else 0))
        addr = "127.0.0.1:" + str(sock.getsockname()[1])
    url = "http://" + addr
    keys = {
        k: secrets.token_hex(32)
        for k in ("ADMIN", "LINK", "READ", "PUBLISH", "MANAGE", "USE")
    }
    actions = "get_host list_apps inspect_app plan_install install_app start_instance stop_instance upgrade_app".split()
    if travel:
        # Only an ephemeral, read-only test grant, never a management credential.
        import re
        keys["READ"] = input().strip()
        if not re.fullmatch(r"[a-f0-9]{64}", keys["READ"]):
            raise ValueError("Invalid paired test registration")
    server = dict(
        version=1,
        state_dir=".ois",
        admin=dict(token_env="ADMIN"),
        server=dict(listen=addr, public_url=url, data_file="state.json"),
        channels=dict(
            studio=dict(
                expected_host_id="studio",
                credential_env="LINK",
                management_actions=actions,
                management_credential_env="MANAGE",
                publish_services=["rhythm-use"],
                publish_credential_env="USE",
            )
        ),
    )
    if consumer:
        consumer.configure(server, keys)
    server.setdefault("services", {})
    for svc, token, names in [
        ("registry", "READ", ["search_packages", "resolve_package"]),
        ("release", "PUBLISH", ["publish_package"]),
    ]:
        server["services"][svc] = dict(
            access=dict(credential_env=token),
            actions=[
                dict(
                    name=name,
                    source=dict(channel="studio", app="registry", action=name),
                )
                for name in names
            ],
        )
    client = dict(
        version=1,
        state_dir=".oic",
        host=dict(id="studio"),
        channel=dict(id="studio"),
        ois=dict(url=url, credential_env="LINK"),
        management=dict(
            actions=actions,
            registries=dict(lab=url),
            registry_credentials=dict(lab="READ"),
        ),
        app_config=dict(
            registry=dict(
                source="lab",
                state_dir=str(root / "index"),
                artifact_origins=[artifact_origin],
                publishers={"consumer:release:PUBLISH": "team"},
            )
        ),
    )
    clean = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in (
            "SYSTEMROOT",
            "PATH",
            "TEMP",
            "TMP",
            "WINDIR",
            "LANG",
            "COMSPEC",
            "SYSTEMDRIVE",
        )
    }
    clean["HOME"] = str(root)

    def start(role, config, env, name=None):
        file = root / ((name or role) + ".yaml")
        file.write_text(compact(config))
        prefix = [str(bins / (role + ext)), "--config", str(file)]

        def cli(*args):
            return subprocess.check_output(
                [*prefix, *args],
                env=env,
                cwd=root,
                timeout=30,
                stdin=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )

        proc = subprocess.Popen(
            [*prefix, "start", "--foreground"],
            env=env,
            cwd=root,
            stdin=subprocess.DEVNULL,
        )

        def stop():
            if proc.poll() is None:
                try:
                    cli("stop")
                    proc.wait(timeout=8)
                except (subprocess.SubprocessError, OSError):
                    proc.kill()
                    proc.wait(timeout=5)

        stack.callback(stop)

        def ready():
            if proc.poll() is not None:
                raise RuntimeError(
                    f"{role} exited before becoming ready ({proc.returncode})"
                )
            if role == "ois":
                with urllib.request.urlopen(
                    url + "/.well-known/loom-oi", timeout=2
                ) as req:
                    return json.load(req).get("instance_id")
            return json.loads(cli("status")).get("pid") == proc.pid

        if not eventual(ready):
            raise RuntimeError(role + " failed readiness check")
        return cli

    start("ois", server, {**clean, **keys})
    cli = start("oic", client, dict(clean, LINK=keys["LINK"], READ=keys["READ"]))
    with urllib.request.urlopen(url + "/.well-known/loom-oi", timeout=5) as req:
        ident = json.load(req)["instance_id"]
    cli("install", str(app))
    cli("run", "registry")
    eventual(lambda: cli("registry", "add", "lab", url))
    registry = dict(
        url=url,
        ois_id=ident,
        token_env="ITER_PUBLISH",
        read_token_env="ITER_READ",
        service="registry",
        write_service="release",
        channel="studio",
        instance="registry",
        name="lab",
        source="lab",
        publisher="team",
        store="lab",
        artifact_origin=artifact_origin,
    )
    target = dict(
        url=url,
        ois_id=ident,
        channel="studio",
        host="studio",
        instance="meter",
        token_env="ITER_MANAGE",
        consumer_token_env="ITER_USE",
    )
    env = {"ITER_" + k: keys[k] for k in ("MANAGE", "USE", "PUBLISH", "READ")}
    if consumer:
        consumer.start(stack, root, keys, url, bins)
        env["ITER_RA"] = "admin-token"
    elif local_ra:
        from harness import Instance

        ra = stack.enter_context(
            Instance(
                dict(
                    LOOM_OI_LOCAL_URL=url,
                    LOOM_OI_LOCAL_INSTANCE_ID=ident,
                    LOOM_OI_LOCAL_WORKSPACE_TOKEN=keys["USE"],
                    LOOM_OI_LOCAL_OWNER="qa",
                ),
                home=root / "ra",
            )
        )
        ra.api(
            "POST",
            "agents",
            dict(id="musician", tools=[], default_services=[]),
            "admin-token",
        )
        env["ITER_RA"] = "admin-token"
    stack.enter_context(patch.dict(os.environ, env))
    host = eventual(lambda: oic.invoke(target, "get_host"))
    probes = {}
    for i in (1, 2, 3):
        expected = dict(intervals=[5, 29, 5], max_interval=29)
        if i > 1:
            expected["total_ms"] = 39
        probes[f"{i}.0.0"] = dict(
            input=dict(timestamps=[2, 7, 36, 41]), expected=expected
        )
    config = dict(
        project_dir=str(projects),
        owner="lab",
        platform=host["platform"],
        arch=host["arch"],
        package="rhythm-use",
        actions=["measure"],
        action="measure",
        registry=registry,
        target=target,
        probes=probes,
    )
    if consumer or local_ra:
        config["ra"] = dict(
            url=(consumer.ra if consumer else ra).base,
            token_env="ITER_RA",
            agent="musician",
            owner="qa",
        )
    if local_ra:
        sid = ra.api("POST", "sessions", dict(agent_id="musician"))["id"]
        untouched = ra.api("POST", "sessions", dict(agent_id="musician"))["id"]
        config["ra"]["session"] = sid
    if supervised:
        assert not (local_ra or travel)
        policy = dict(interval_seconds=5, failures=2, on_failure="rollback")
        if consumer:
            policy["run_timeout_seconds"] = 90
        config["supervision"] = {"1.0.0": policy, "2.0.0": policy}
    (db.path / "site.json").write_text(
        compact(dict(version=1, iterations=dict(music=config)))
    )

    def cmd(verb, id, *proof):
        # The manager commits the phase before it finishes exporting the
        # receipt and releasing its site lock. Only retry a busy status read.
        deadline = time.monotonic() + 5
        while True:
            try:
                return command(db, [verb, "music", f"r{id}", *proof])
            except Refusal as exc:
                if not (supervised and verb == "status" and exc.code == "executor_busy"
                        and time.monotonic() < deadline):
                    raise
                time.sleep(0.1)

    def approve(i):
        r = cmd("review", i)
        try:
            cmd("run", i)
        except Refusal as e:
            assert e.code == "approval_required"
        else:
            raise AssertionError("unapproved deployment")
        if not supervised:
            cmd("approve", i, r["fingerprint"])
        # Independent target operator, no trust mutation by DevOps.
        if supervised or i != 1:
            cli("trust", r["url"], "--sha256", r["proposal"]["sha256"])
        return r

    def check(i):
        if consumer and not supervised:
            consumer.toolset = cmd("status", i)["slot"]["toolset"]
            consumer.use(i == 2)
            r = cmd("verify", i, consumer.last_run)
            assert r["status"] == "active"
        assert cmd("status", i)["slot"]["current"] == "music/r" + str(i)
        current = cmd("status", i)["request"]
        with redirect_stdout(StringIO()) as output:
            one_app.status(
                projects / "rhythm-use", current["proposal"]["sha256"], f"r{i}"
            )
        recorded = json.loads(output.getvalue())
        assert recorded["current"] and recorded["state"] == current["status"]
        assert not {"probe", "target", "fingerprint", "consumer"} & recorded.keys()
        if local_ra:
            assert recorded["verify_input"] == current["probe"]["input"]

    if supervised:
        from manager.supervision import tick

        service = None
        if os.name == "nt":
            # Exercise the actual resident manager on Windows. The isolated
            # Linux test reopens a new DB connection for every pass instead.
            manager_env = {**clean, **env, "LOOM_DEVOPS_DATABASE_URL": database}
            if "PYTHONPATH" in os.environ:
                manager_env["PYTHONPATH"] = os.environ["PYTHONPATH"]
            service = subprocess.Popen(
                [sys.executable, "-B", ROOT / "devops.py", "--state", db.path, "serve", "--port", "0"],
                env=manager_env, cwd=root, stdin=subprocess.DEVNULL,
            )
            stack.callback(service.wait, timeout=8)
            stack.callback(service.terminate)

        def until(version, phase):
            for _ in range(180):
                if service:
                    assert service.poll() is None
                else:
                    with closing(db.reopen()) as worker:
                        tick(worker)
                status = db.get("iteration", f"music/r{version}")
                watch = status["watch"]
                assert watch["phase"] != "paused", watch.get("reason")
                if watch["phase"] == phase:
                    return status
                time.sleep(0.25)
            raise AssertionError("Timeout awaiting " + phase)

        used = set()

        def verified(version, runs):
            record = until(version, "monitoring")
            assert record["status"] == "active"
            eventual(lambda: check(version) or True)
            if consumer:
                assert len(record["runs"]) == runs
                result = record["runs"][-1]
                assert result["session_id"] != consumer.original and result["session_id"] not in used
                used.add(result["session_id"])
                assert not consumer.ra.api("GET", "sessions/" + consumer.original)["services"]
                print("PASS automated Run for", record["key"], result["run_id"], result["oi_call"], flush=True)

        for version in (1, 2):
            if consumer:
                consumer.model.prompts = []
            plan = eventual(lambda version=version: approve(version))
            eventual(lambda version=version, fp=plan["fingerprint"]: cmd("schedule", version, fp))
            verified(version, 1)
        print("PASS scheduled r1 and r2 after one approval each", flush=True)
        marker.touch()
        reverted = until(2, "finished")
        assert reverted["watch"]["failures"] == 2 and reverted["status"] == "rolled_back"
        assert cmd("status", 1)["slot"]["current"] == "music/r1"
        if consumer:
            consumer.model.prompts = []
        verified(1, 2)
        print("PASS confirmed two later business failures and recovered r1", flush=True)
        if consumer:
            cmd("revoke", 1)
            assert cmd("status", 1)["request"]["watch"]["phase"] == "disarmed"
            assert not tick(db)
            print("PASS revocation disarmed monitoring", flush=True)
        return

    first = approve(1)
    # Simulate a disconnect after the Registry commits and after the target installs.
    sent = []
    original = oic.service_call

    def lost(c, svc, app, action, args):
        result = original(c, svc, app, action, args)
        sent.append(action)
        if action in ("publish_package", "install_app"):
            raise Refusal("outcome_unknown")
        return result

    with patch.object(oic, "service_call", lost):
        try:
            cmd("run", 1)
        except Refusal as exc:
            assert exc.code == "management_rejected", exc
        else:
            raise AssertionError("target trust was bypassed")
        cli("trust", first["url"], "--sha256", first["proposal"]["sha256"])
        try:
            cmd("run", 1)
        except Refusal as exc:
            assert exc.code == "outcome_unknown"
        assert cmd("status", 1)["request"]["status"] == "installing"
        cmd("run", 1)
        cmd("run", 1)
    assert sent.count("install_app") == sent.count("publish_package") == 1
    check(1)
    if local_ra:
        assert ra.api("GET", "sessions/" + sid)["services"] == [
            cmd("status", 1)["slot"]["toolset"]
        ]
        assert not ra.api("GET", "sessions/" + untouched)["services"]
    print(
        "PASS two lost responses reconciled, one registry write and one install",
        flush=True,
    )
    # A separately approved, empty consumer OIC downloads the same bytes
    # from the pinned Registry without any manager or publisher credential.
    secondary = start(
        "oic",
        dict(
            version=1,
            local_only=True,
            state_dir=".travel",
            host=dict(id="travel"),
            management=dict(
                registries=dict(lab=url), registry_credentials=dict(lab="READ")
            ),
        ),
        dict(clean, READ=keys["READ"]),
        "travel",
    )
    secondary("registry", "add", "lab", url)
    sha = first["proposal"]["sha256"]
    secondary("trust", first["url"], "--sha256", sha)
    secondary("install", "lab/app/team/rhythm-use", "--sha256", sha)
    status = json.loads(secondary("inspect", "rhythm-use"))
    assert status["registry"]["instance_id"] == ident and status["sha256"] == sha
    secondary("run", "rhythm-use")
    other = json.loads(
        secondary("test", "rhythm-use.measure", "--input", '{"timestamps":[2,9,14]}')
    )
    assert other["result"] == dict(intervals=[7, 5], max_interval=7)
    print(
        "PASS separate OIC installed and invoked the approved Registry release",
        flush=True,
    )
    if travel:
        # Introduce a second platform after v1 is live. This cannot widen
        # its reviewed destinations or invalidate it as a rollback baseline.
        assert first["also_publish"] == []
        config["also_publish"] = {"2.0.0": [dict(
            platform="windows", arch="amd64", device="travel-win",
            probe=dict(input=dict(timestamps=[17, 22, 51, 56]),
                       expected=dict(intervals=[5, 29, 5], max_interval=29, total_ms=39)),
        )]}
        (db.path / "site.json").write_text(
            compact(dict(version=1, iterations=dict(music=config)))
        )
        assert cmd("review", 1)["fingerprint"] == first["fingerprint"]
    update = approve(2)
    if travel:
        assert update["also_publish"] == config["also_publish"]["2.0.0"]
    cmd("run", 2)
    check(2)
    if travel:
        from replica_ra import export_fixture
        with ExitStack() as pair:
            export_fixture(pair, Path("/relay"), "registry", 39680)
            export_fixture(pair, Path("/relay"), "package", 39681)
            before = cmd("status", 2)
            plan = cmd("device-check", 2, "travel-win")
            print("INSTALL", compact(plan), flush=True)
            # This is an operator-paired acceptance channel. Its response
            # does not authenticate a physical host or grant any privileges.
            reply = sys.stdin.readline(65537)
            if not reply.endswith("\n"):
                raise RuntimeError("Missing or oversized device measurement")
            receipt = cmd("record-device", 2, reply)
            assert cmd("record-device", 2, reply) == receipt
            saved = cmd("status", 2)
            assert saved["slot"] == before["slot"]
            for field in ("status", "runs", "activated_at"):
                assert saved["request"][field] == before["request"][field]
            assert [event for event in saved["request"]["history"]
                    if event["event"] == "operator_device_receipt"] == [receipt]
            print("DEVICE_RECEIPT", plan["check_id"], receipt["receipt_sha256"], flush=True)
            print("PASS Windows operator receipt recorded once for music/r2", receipt["receipt_sha256"], flush=True)
    approve(3)
    bad = cmd("run", 3)
    assert bad["status"] == "rolled_back"
    check(2)
    print("PASS faulty release failed independent probe and returned to v2", flush=True)
    prior = cmd("rollback", 2, update["fingerprint"])
    assert prior["status"] == "rolled_back"
    check(1)
    if travel:
        assert receipt in cmd("status", 2)["request"]["history"]
        assert receipt not in cmd("status", 1)["request"]["history"]
        print("PASS Windows receipt retained on r2 after primary rollback", flush=True)
    print("PASS reviewed rollback restored v1", flush=True)
    if consumer or local_ra:
        cmd("revoke", 1)
        if consumer:
            assert not consumer.exercise(consumer.sid)
        else:
            assert not ra.api("GET", "agents/musician", token="admin-token")["grants"][
                "tools"
            ]
        print("PASS revoked agent member", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--with-ra", action="store_true")
    parser.add_argument("--local-ra", action="store_true")
    parser.add_argument("--supervised", action="store_true")
    args = parser.parse_args()
    sys.path.insert(
        0, os.environ.get("ONE_LAB_PATH", str(ROOT.parent / "loom-one/deploy"))
    )
    sys.path.insert(0, str(ROOT.parent / "loom-remote-agent/tests"))
    consumer = None
    if args.with_ra:
        from ra_consumer import Consumer

        consumer = Consumer()
    try:
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            run(
                Path(tmp),
                stack,
                Path(os.environ["LOOM_OI_BIN"]).resolve(),
                Path(os.environ["LOOM_REGISTRY_APP"]).resolve(),
                consumer,
                args.local_ra,
                args.supervised,
            )
    except subprocess.CalledProcessError as exc:
        print("CLI failed", exc.stderr, file=sys.stderr)
        raise
