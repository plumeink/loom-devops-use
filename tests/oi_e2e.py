"""Isolated OIS and OIC test with five grants against a real manager."""

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from contextlib import ExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from executor.jobs import drain
from manager.state import Store
from providers.oic import instance_ref
from sdk.contract import GROUPS, ACTION_GROUP, compact
from sdk.manifest import snapshot
from web.server import server_at


def test():
    suffix = ".exe" if os.name == "nt" else ""
    bins = Path(
        os.environ.get("LOOM_OI_BIN", ROOT.parent / "loom-one/target/one-workbench")
    )
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        root = Path(tmp)
        db = Store(root / "control")
        stack.callback(db.close)
        grant = secrets.token_hex(32)
        os.environ["LAB_MANAGER"] = grant
        stack.callback(os.environ.pop, "LAB_MANAGER")
        (root / "grant").write_text(grant)
        sample = root / "source"
        sample.mkdir()
        (sample / "demo.json").write_text(
            compact(
                dict(
                    version=1,
                    project="trial",
                    artifacts=dict(
                        base=dict(
                            kind="image",
                            source="offline",
                            image="nginx",
                            version="1.28-alpine",
                        )
                    ),
                    units=dict(nginx=dict(provider="docker", artifact="base")),
                )
            )
        )
        revision = dict(path=str(sample), digest=snapshot(sample))
        source = dict(project="trial", current="one", revisions=dict(one=revision))
        actor = dict(
            token_env="LAB_MANAGER",
            actions=list(ACTION_GROUP),
            projects=["trial"],
            approvals=["save_project"],
            sources=["trial"],
            environments=["team"],
        )
        (db.path / "site.json").write_text(
            compact(
                dict(
                    version=1,
                    sources=dict(trial=source),
                    grants=dict(agent=actor),
                    environments=dict(team={}, unrelated={}),
                )
            )
        )
        api = server_at(db, 0)
        stack.callback(api.server_close)
        threading.Thread(target=api.serve_forever, daemon=True).start()
        stack.callback(api.shutdown)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            addr = "127.0.0.1:" + str(s.getsockname()[1])
        origin = "http://" + addr
        env = {
            key: value
            for key, value in os.environ.items()
            if key.upper()
            in {
                "PATH",
                "WINDIR",
                "HOME",
                "USERPROFILE",
                "TEMP",
                "TMP",
                "SYSTEMROOT",
                "APPDATA",
                "LOCALAPPDATA",
                "TMPDIR",
            }
        }
        keys = {k: secrets.token_hex(32) for k in ("ADMIN", "CHANNEL")}
        ref = instance_ref("lab", "lab", "loom-devops", "")
        grants = {}
        allowed = []
        for n, (group, names) in enumerate(GROUPS.items()):
            var = "LAB_GRANT_" + str(n)
            keys[var] = secrets.token_hex(32)
            grants[group] = dict(channel="lab", app="loom-devops", actions=names.split(),
                                 access=dict(credential_env=var))
            allowed.append(dict(
                instance_ref=ref, identity=f"consumer:{ref}:{var}", actions=names.split(),
                grant_file=str(root / "grant"),
            ))
        server = dict(
            version=1,
            state_dir=".ois",
            server=dict(listen=addr, public_url=origin, data_file="state.json"),
            admin=dict(token_env="ADMIN"),
            channels=dict(lab=dict(expected_host_id="lab", credential_env="CHANNEL")),
            instance_grants=list(grants.values()),
        )
        (root / "key").write_text(keys["CHANNEL"])
        client = dict(
            version=1,
            state_dir=".oic",
            host=dict(id="lab", name="lab"),
            channel=dict(id="lab"),
            ois=dict(url=origin, credential_file="key"),
            app_config={
                "loom-devops": dict(port=api.server_port, allowed_callers=allowed)
            },
        )
        for role, doc in [("ois", server), ("oic", client)]:
            cfg = root / (role + ".yaml")
            cfg.write_text(compact(doc))
            options = dict(
                cwd=root,
                env=dict(env, **keys) if role == "ois" else env,
                capture_output=True,
                timeout=20,
            )
            cmd = [str(bins / (role + suffix)), "--config", str(cfg)]

            def command(*args, cmd=cmd, options=options):
                result = subprocess.run([*cmd, *args], **options)
                if result.returncode:
                    raise RuntimeError(result.stderr.decode(errors="replace")[:350])

            command("start")
            stack.callback(command, "stop")
        app = root / "app"
        shutil.copytree(ROOT / "app", app)
        cfg = app / "app.yaml"
        spec = json.loads(cfg.read_text(encoding="utf8"))
        spec["runtime"]["command"][0] = sys.executable
        cfg.write_text(compact(spec), encoding="utf8")
        command("load", str(cfg))

        def call(action, args):
            svc = ACTION_GROUP[action]
            req = urllib.request.Request(
                origin + "/api/v1/exec",
                compact(dict(instance_ref=ref, action=action, arguments=args,
                             expected_source=dict(channel="lab", app="loom-devops", action=action))).encode(),
                headers={
                    "Authorization": "Bearer "
                    + keys[grants[svc]["access"]["credential_env"]],
                    "Content-Type": "application/json",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    return json.load(r)["result"]
            except urllib.error.HTTPError as e:
                raise ValueError(e.read().decode()[:350]) from None

        for attempt in range(40):
            try:
                items = call("discover", {})["items"]
                break
            except ValueError:
                if attempt == 39:
                    raise
                time.sleep(0.1)
        assert items == [dict(environment="team", kind="environment")], items
        pre = call(
            "preflight",
            dict(
                action="save_project",
                input=dict(
                    mode="create", project="trial", source="trial", manifest="demo.json"
                ),
            ),
        )
        args = dict(plan_ref=pre["plan_ref"], confirm=True)
        op = call("save_project", args)
        drain(db)
        done = call("get_operation", dict(plan_ref=pre["plan_ref"]))
        assert (
            done["status"] == "succeeded" and op["operation_id"] == done["operation_id"]
        )
        assert call("save_project", args) == done
        assert call("status", dict(target=dict(project="trial")))["revision"] == 1
        print(
            "PASS OIS / OIC / loom-devops / manager: 21 actions, 5 scoped grants, scoped listing, approved registration, replay"
        )


if __name__ == "__main__":
    test()
