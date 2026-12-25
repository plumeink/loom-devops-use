"""Real OIS, OIC, PostgreSQL journal and discovery API, with disposable service identities."""

from contextlib import ExitStack, closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from executor.jobs import drain
from manager.state import Store
from providers import oic
from sdk.contract import Refusal, compact
from tests.chat_fixture import chat_services, temporary_database
from web.server import server_at

ROOT = Path(__file__).resolve().parents[1]


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test():
    suffix = ".exe" if os.name == "nt" else ""
    bins = Path(os.environ["LOOM_OI_BIN"]).resolve()
    chat = Path(os.environ.get("LOOM_CHAT_SRC", ROOT.parent / "loom-chat")).resolve()
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        root = Path(tmp).resolve()
        db = resources.enter_context(closing(Store(root / "manager")))
        binding, database, redis = resources.enter_context(chat_services(root))
        ois_db = resources.enter_context(temporary_database())
        artifact = b"official catalog test package"

        class Artifact(BaseHTTPRequestHandler):
            def do_GET(self):
                assert self.path == "/demo.zip" and "Authorization" not in self.headers
                self.send_response(200)
                self.end_headers()
                self.wfile.write(artifact)

            def log_message(self, *args):
                pass

        def serve(http):
            resources.callback(http.server_close)
            threading.Thread(target=http.serve_forever, daemon=True).start()
            resources.callback(http.shutdown)
            return "http://127.0.0.1:" + str(http.server_port)

        store = serve(ThreadingHTTPServer(("127.0.0.1", 0), Artifact))
        addr = "127.0.0.1:" + str(port())
        origin = "http://" + addr
        client = root / "oic.yaml"
        client.write_text(compact(dict(
            version=1, state_dir=".oic", host=dict(id="lab", name="lab"),
            channel=dict(id="lab"), ois=dict(url=origin, credential_file="key"))))
        server = root / "ois.yaml"
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "PATH", "SYSTEMROOT", "WINDIR", "HOME", "TEMP", "TMP", "APPDATA", "USERPROFILE", "TMPDIR"}}
        grant = dict(actions=["*"], projects=["*"], deployments=["*"], environments=["lab"],
                     sources=["*"], approvals=["*"], intents=["*"], data=["db"], token_env="CATALOG_TEST")
        site = dict(version=1, sources={}, environments={"lab": {"slots": {}}}, grants={"operator": grant})
        grants = {}
        slots = site["environments"]["lab"]["slots"]
        for kind in ("registry", "chat"):
            cli = [sys.executable, "-B", "-m", "providers.official_apps", kind,
                   "--environment", "lab", "--revision", "v1", "--oic", str(bins / ("oic" + suffix)),
                   "--config", str(client), "--host", "lab", "--channel", "lab", "--ois", origin,
                   "--out", str(root / kind), "--receipt-dir", str(root / "receipts"),
                   "--data-dir", str(root / (kind + "-state")), "--payload"]
            if kind == "registry":
                cli.extend([str(bins / "apps/registry"), "--publisher", "official", "--artifact-origin", store])
            else:
                cli.extend([str(chat), "--chat-token-file", str(root / "chat.key"), "--port", str(port())])
                for key, value in binding.items():
                    cli.extend(["--" + key.replace("_", "-"), value])
            subprocess.run(cli, cwd=ROOT, check=True, env=env)
            doc = json.loads((root / kind / "site.patch.json").read_text())
            assert database not in compact(doc) and os.environ["LOOM_REDIS_URL"] not in compact(doc)
            site["sources"].update(doc["sources"])
            slots.update(doc["environments"]["lab"]["slots"])
            items = json.loads((root / kind / "ois.patch.json").read_text())["instance_grants"]
            grants[kind] = items[0]
            if kind == "registry":
                grants["registry-publish"] = items[1]
        assert len(grants["chat"]["actions"]) == 11 and len(grants["chat"]["events"]) == 1
        keys = {s["access"]["credential_env"]: secrets.token_hex(24) for s in grants.values()}
        keys.update(ADMIN=secrets.token_hex(24), CHANNEL=secrets.token_hex(24))
        server.write_text(compact(dict(version=1, state_dir=".ois", server=dict(
            listen=addr, public_url=origin, data_file="state.json"), admin=dict(token_env="ADMIN"),
            core=dict(realm=binding["redis_stream"].split(":")[1], endpoint="ois",
                      database_env="OIS_DB", redis_url_env="OIS_REDIS"),
            channels=dict(lab=dict(expected_host_id="lab", credential_env="CHANNEL")), instance_grants=list(grants.values()))))
        (root / "key").write_text(keys["CHANNEL"])
        resources.enter_context(patch.dict(os.environ, dict(keys, CATALOG_TEST=secrets.token_hex(32))))
        (db.path / "site.json").write_text(compact(site))
        ois_env = dict(env, **keys, OIS_DB=ois_db, OIS_REDIS=os.environ["LOOM_REDIS_URL"])
        for role, config in (("ois", server), ("oic", client)):
            argv = [str(bins / (role + suffix)), "--config", str(config)]
            options = dict(cwd=root, env=ois_env if role == "ois" else env,
                           stdout=subprocess.DEVNULL, timeout=30, check=True)
            subprocess.run(argv + ["start"], **options)
            resources.callback(subprocess.run, argv + ["stop"], **options)
        base = serve(server_at(db, 0))
        opener = build_opener(ProxyHandler({}))

        def api(action, /, **args):
            request = Request(base + "/v1/call", data=compact(dict(action=action, input=args)).encode(),
                              headers={"Authorization": "Bearer " + os.environ["CATALOG_TEST"],
                                       "Content-Type": "application/json"})
            try:
                with opener.open(request, timeout=10) as r:
                    result = json.load(r)
            except HTTPError as exc:
                raise RuntimeError(action, json.load(exc)["error"]) from None
            body = compact(result)
            assert all(v not in body for v in keys.values()) and str(root) not in body
            assert database not in body and ois_db not in body and os.environ["LOOM_REDIS_URL"] not in body
            return result

        def apply(action, plan):
            assert plan["state"] == "ready"
            op = api(action, plan_ref=plan["plan_ref"], confirm=True)
            assert op["operation_id"] == api(action, plan_ref=plan["plan_ref"], confirm=True)["operation_id"]
            drain(db)
            done = api("get_operation", operation_id=op["operation_id"])
            assert done["status"] == "succeeded", (action, done.get("status"), done.get("code"))
            return op["deployment"]

        def call(svc, action, **args):
            conf = dict(url=origin, channel="lab", token_env=grants[svc]["access"]["credential_env"])
            app = grants[svc]["app"]
            return oic.instance_call(conf, oic.instance_ref("lab", "lab", app, app), app, action, args)

        def run(intent, dep):
            apply("change_runtime", api("preflight", action="change_runtime",
                                         input=dict(deployment=dep, intent=intent)))

        deps = {}
        for kind in ("registry", "chat"):
            choices = api("discover", include_choices=True)["choices"]
            source, = [s for s in choices["sources"] if s["official"] == kind and s["can_launch"]]
            slot, = [s for s in choices["slots"] if s["project"] == source["project"]]
            dep = apply("publish_official", api("preview_official", service=kind, source=source["source"],
                                                revision=source["current"], **slot))
            assert api("status", target=dict(deployment=dep))["health"] == "healthy"
            deps[kind] = dep
            print(kind, "PASS preview + confirm + replay + OIS health", flush=True)

        ref = dict(url=store + "/demo.zip", file_ref=dict(store="test", file_id="demo",
                   size_bytes=len(artifact), sha256=hashlib.sha256(artifact).hexdigest()))
        manifest = dict(name="demo", version="1.2", platform="linux", arch="amd64")
        try:
            call("registry", "publish_package", manifest=manifest, artifact_ref=ref)
        except Refusal:
            pass
        else:
            raise AssertionError("read-only service could publish")
        call("registry-publish", "publish_package", manifest=manifest, artifact_ref=ref)
        scope = call("chat", "create_group", title="Test", members=[])["scope_id"]
        call("chat", "send_message", scope_id=scope, content={"text": "Hello"}, idempotency_key="hello")
        entries = redis.xread({binding["redis_stream"]: "0-0"}, count=1, block=5000)
        with psycopg.connect(database) as chat_db:
            event, = chat_db.execute("SELECT id FROM core_events WHERE ns='chat'").fetchall()
            assert entries[0][1][0][1] == {b"event_id": event[0].encode()}

        def verify():
            record, = call("registry", "search_packages", keyword="demo")["items"]
            assert record["sha256"] == ref["file_ref"]["sha256"]
            msg, = call("chat", "read_history", scope_id=scope)["messages"]
            assert msg["content"] == {"text": "Hello"}

        verify()
        for kind, dep in deps.items():
            run("stop", dep)
            if kind == "chat":
                backup = api("preflight", action="backup", input=dict(deployment=dep, data="db"))
                assert backup.get("code") == "external_backup_required", backup
            run("start", dep)
            run("restart", dep)
            verify()
            print(kind, "PASS stop + start + restart + persistence", flush=True)
        for kind, dep in deps.items():
            apply("undeploy", api("preflight", action="undeploy", input=dict(deployment=dep)))
        assert any((root / "registry-state").iterdir())
        assert not any((root / "chat-state").iterdir())
        with psycopg.connect(database) as chat_db:
            assert chat_db.execute("SELECT count(*) FROM messages WHERE scope=%s", (scope,)).fetchone() == (1,)
            assert chat_db.execute("SELECT position FROM coverage WHERE scope=%s", (scope,)).fetchone() == (1,)
        assert len(api("discover", include_choices=True)["choices"]["slots"]) == 2
        print("PASS scoped Registry write/read, Chat send/history, uninstall + retain data")


if __name__ == "__main__":
    test()
