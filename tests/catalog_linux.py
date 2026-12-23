"""Exercise the official catalog on Linux Docker with two cached, pinned images.

No production site or database is used. Run as a user that can remove Docker-owned
test data under a private temporary directory. All three containers stay private.
"""

import argparse
from contextlib import ExitStack, closing
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from executor.jobs import drain
from manager.state import Store
from providers import data_service as ds
from providers.runtime import docker, image_id
from sdk.contract import compact
from web.server import server_at


def trial(resources, root, refs):
    env = "polaris-b-trial-" + secrets.token_hex(5)
    socket = root / "socket"
    socket.mkdir()
    token = secrets.token_hex(24)
    password = root / "password"
    password.write_text(secrets.token_hex(24))
    password.chmod(0o444)  # under a private 0700 directory
    pg = docker("run", "-d", "--pull", "never", "--network", "none",
                "--name", env + "-journal", "-v", f"{socket}:/var/run/postgresql",
                "-v", f"{password}:/run/password:ro", "-e", "POSTGRES_PASSWORD_FILE=/run/password",
                refs["postgres"])
    resources.callback(docker, "rm", "-f", "-v", pg)
    for _ in range(80):
        if docker("exec", pg, "sh", "-c", "pg_isready -q -h 127.0.0.1 -U postgres && echo ready || true") == "ready":
            break
        time.sleep(.25)
    else:
        raise RuntimeError("management database did not start")
    db = resources.enter_context(closing(Store(root / "manager", _url=f"host={socket} user=postgres dbname=postgres")))
    actor = dict(actions=["*"], projects=["*"], deployments=["*"], environments=[env],
                 sources=["*"], approvals=["*"], intents=["*"], token_env="TRIAL_OPERATOR")
    site = dict(version=1, sources={}, environments={env: dict(slots={})}, pins={}, grants=dict(operator=actor))
    os.environ["TRIAL_OPERATOR"] = token
    for engine, ref in refs.items():
        network = env + "-" + engine
        net = docker("network", "create", "--internal", network)
        resources.callback(docker, "network", "rm", net)
        data = root / (engine + "-data")
        data.mkdir()
        secret = root / (engine + "-private")
        secret.write_text(("requirepass " if engine == "redis" else "") + secrets.token_hex(24) + "\n")
        secret.chmod(0o444)
        out = root / engine
        ds.generate(argparse.Namespace(engine=engine, out=out, project=None, source=None,
                    tag="17" if engine=="postgres" else "7", image_id=image_id(ref), image_ref=ref,
                    data_dir=str(data), secret_file=str(secret), network=network,
                    environment=env, slot=engine, revision=None))
        patch = json.loads((out / "site.patch.json").read_text())
        for key in ("sources", "pins"):
            site[key].update(patch[key])
        site["environments"][env]["slots"].update(patch["environments"][env]["slots"])
    (db.path / "site.json").write_text(compact(site))
    server = resources.enter_context(server_at(db, 0))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    resources.callback(server.shutdown)
    opener = build_opener(ProxyHandler({}))

    def query(method, **fields):
        req = Request(f"http://127.0.0.1:{server.server_port}/v1/call",
                      data=compact(dict(action=method, input=fields)).encode(),
                      headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        try:
            with opener.open(req, timeout=10) as response:
                return json.load(response)
        except HTTPError as err:
            raise RuntimeError(method, json.load(err)["error"]) from None

    def perform(action, plan):
        assert plan["state"] == "ready", plan.get("code")
        op = query(action, plan_ref=plan["plan_ref"], confirm=True)
        drain(db)
        result = query("get_operation", operation_id=op["operation_id"])
        assert result["status"] == "succeeded", (action, result["status"], result.get("code"))
        return op["deployment"]

    def cleanup(owner):
        # Never remove containers outside this test's unique deployment.
        for cid in docker("ps", "-aq", "--filter", "label=loom.owner=" + owner).splitlines():
            if docker("inspect", "-f", "{{.Name}}", cid).startswith("/" + env + "-"):
                docker("rm", "-fv", cid)

    for engine in refs:
        choices = query("discover", include_choices=True)["choices"]
        source, = [s for s in choices["sources"] if s.get("official") == engine and s["can_launch"]]
        slot, = [s for s in choices["slots"] if s["project"] == source["project"]]
        preview = query("preview_official", service=engine, source=source["source"], revision=source["current"], **slot)
        resources.callback(cleanup, preview["target"]["deployment"])
        dep = perform("publish_official", preview)
        cid, = docker("ps", "-q", "--filter", "label=loom.owner=" + dep).splitlines()
        assert docker("port", cid) == ""
        if engine == "postgres":
            client = ["exec", cid, "psql", "-U", "postgres", "-Atc"]
            write, read = ["create table trial as select 42 as v"], ["select v from trial"]
        else:
            client = ["exec", cid, "sh", "-ec",
                      """export REDISCLI_AUTH="$(cut -d' ' -f2 /run/redis.conf)"
                      exec redis-cli --raw "$@" """, "trial"]
            write, read = ["SET", "trial", "42"], ["GET", "trial"]
        docker(*client, *write)
        for intent in ("stop", "start"):
            perform("change_runtime", query("preflight", action="change_runtime",
                    input=dict(deployment=dep, intent=intent)))
        assert docker(*client, *read) == "42"
        perform("undeploy", query("preflight", action="undeploy", input=dict(deployment=dep)))
        assert any((root / (engine + "-data")).iterdir())
        print(engine, "PASS register, publish, ready, write, stop, start, read, undeploy, retain data")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for engine in ("postgres", "redis"):
        parser.add_argument("--" + engine, required=True, help="offline repository@sha256:... reference")
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        trial(stack, Path(tmp), vars(parser.parse_args()))
