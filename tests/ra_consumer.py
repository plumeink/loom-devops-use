"""Optional isolated, native RA consumer of the application published by oi_release.

Use loom-remote-agent/tests on PYTHONPATH. The only fake endpoint is the
model. The RA instance never receives the OIC management credential.
"""

import http.client
import json
import os
import secrets
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from harness import Instance
from providers import oic


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if getattr(self.server, "live", False):
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(55)
                sock.connect("/example/inference.sock")
                api = http.client.HTTPConnection("localhost")
                api.sock = sock
                api.request("POST", "/measure", body=json.dumps(req).encode())
                response = api.getresponse()
                raw = response.read()
                self.send_response(response.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            return
        step = len(self.server.prompts)
        content = req["messages"][-1]["content"]
        self.server.prompts.append(content)
        msg = {"role": "assistant", "content": "done"}
        if step == 0:
            tool, args = "refresh_context", {"scopes": ["tools"]}
        elif step == 1:
            tool, args = "search_tools", {"query": "measure"}
        elif step == 2 and "rhythm_use_measure" in content:
            tool, args = (
                "code_exec",
                {
                    "code": "return tools.call('rhythm_use_measure',{timestamps={2,7,36,41}})"
                },
            )
        else:
            tool = None
        if tool:
            msg = dict(
                role="assistant",
                tool_calls=[
                    dict(
                        id=f"step-{step}",
                        type="function",
                        function=dict(name=tool, arguments=json.dumps(args)),
                    )
                ],
            )
        raw = json.dumps(
            dict(
                choices=[
                    dict(message=msg, finish_reason="tool_calls" if tool else "stop")
                ]
            )
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class Consumer:
    def configure(self, server, keys):
        self.realm = "lab-" + secrets.token_hex(6)
        keys["PEER"] = secrets.token_hex(32)
        keys["REDIS"] = os.environ["LOOM_REDIS_URL"]
        self.source = dict(channel="studio", app="code-mode", action="execute")
        server["core"] = dict(
            realm=self.realm,
            endpoint="ois",
            redis_url_env="REDIS",
            peers=dict(ra=dict(key_env="PEER", consumer_token_env="USE")),
        )
        if os.environ.get("LOOM_DATABASE_URL"):
            keys["PG"] = os.environ["LOOM_DATABASE_URL"]
            server["core"]["database_env"] = "PG"
        server["channels"]["studio"]["delegate_actions"] = ["code-mode.execute"]
        server["instance_grants"].append(dict(channel="studio", app="code-mode",
                                             access=dict(credential_env="USE"), actions=["execute"]))

    def start(self, stack, root, keys, origin, bins):
        self.stack = stack
        self.root = root
        self.model = ThreadingHTTPServer(("127.0.0.1", 0), Model)
        stack.callback(self.model.server_close)
        threading.Thread(target=self.model.serve_forever, daemon=True).start()
        stack.callback(self.model.shutdown)
        mode = root / "code-mode"
        mode.mkdir()
        shutil.copyfile(
            Path(
                os.getenv(
                    "LOOM_CODE_MODE_APP", "/opt/loom/loom-oi/apps/code-mode/app.yaml"
                )
            ),
            mode / "app.yaml",
        )
        binary = "loom-code-mode.exe" if os.name == "nt" else "loom-code-mode"
        shutil.copy2(bins / binary, mode / binary)
        for args in (
            ["install", str(mode / "app.yaml")],
            ["run", "code-mode", "--set", "state_dir=" + str(root / "programs")],
        ):
            subprocess.run(
                [bins / "oic", "--config", root / "oic.yaml", *args],
                cwd=root,
                check=True,
                timeout=30,
                stdout=subprocess.DEVNULL,
            )
        with urllib.request.urlopen(origin + "/.well-known/loom-oi", timeout=5) as res:
            marker = json.load(res)
        peer = dict(
            realm=self.realm,
            endpoint="ois",
            peer="ra",
            redis_url_env="REDIS",
            key_env="PEER",
            consumer_token_env="USE",
            origin=origin,
            executor=dict(
                instance_ref=oic.instance_ref("studio", "studio", "code-mode", "code-mode"),
                action="execute", expected_source=self.source
            ),
        )
        self.settings = dict(
            LOOM_NAMESPACE=self.realm,
            LOOM_EVENT_BUS="redis",
            LOOM_REDIS_STREAM=self.realm + ":events",
            LOOM_OI_PEERS=json.dumps({marker["instance_id"]: peer}),
            LOOM_OI_LOCAL_INSTANCE_ID=marker["instance_id"],
            LOOM_OI_LOCAL_URL=origin,
            LOOM_OI_LOCAL_OWNER="qa",
            LOOM_OI_LOCAL_WORKSPACE_TOKEN=keys["USE"],
            LOOM_MODEL_ROUTES=json.dumps(
                dict(
                    test=dict(
                        base_url="http://127.0.0.1:" + str(self.model.server_port),
                        model="fixture",
                    )
                )
            ),
            **{k: keys[k] for k in ("REDIS", "PEER", "USE")},
        )
        self.ra = stack.enter_context(Instance(self.settings, home=root / "pod-a"))
        self.admin("POST", "agents", dict(id="musician", tools=[], allowed_selection=[], default_selection=[]))
        self.original = self.ra.api("POST", "sessions", dict(agent_id="musician"))["id"]
        assert not self.find()

    def admin(self, method, path, body=None):
        return self.ra.api(method, path, body, "admin-token")

    def find(self):
        rows = self.admin("GET", "agents/musician/capabilities?all=true")
        assert not any(row.get("management") for row in rows)
        return next(
            (
                row
                for row in rows
                if row.get("instance_ref") == oic.instance_ref("studio", "studio", "meter", "rhythm-use")
                and row.get("ready") and row.get("app") == "rhythm-use"
            ),
            None,
        )

    def select(self):
        for _ in range(90):
            row = self.find()
            if row:
                break
            time.sleep(0.5)
        assert row, "no published matching instance"
        assert [a["id"] for a in row["actions"]] == ["measure"]
        self.choice = dict(ref=row["ref"], actions=["measure"])
        doc = self.admin("GET", "agents/musician")
        self.admin(
            "PATCH",
            "agents/musician",
            dict(
                expected_revision=doc["revision"],
                allowed_selection=[self.choice],
            ),
        )
        print("PASS published instance discovered, approved one member", flush=True)

    def restart(self):
        self.ra.stop()
        self.ra = self.stack.enter_context(
            Instance(self.settings, home=self.root / "pod-b")
        )

    def exercise(self, sid):
        self.model.prompts = []
        live = getattr(self.model, "live", False)
        prompt = ("先刷新工具，再检索 measure。用已授权的节奏测量工具实际测量时间戳 "
                  "[2,7,36,41] 的间隔、最大间隔和总时长。保留原参数，只测一次。"
                  "如果缺少工具请说明，不要自己计算。")
        rid = self.ra.send(sid, prompt if live else "Measure the rhythm")["run_id"]
        self.last_run = rid
        state = self.ra.wait(rid, ("failed", "completed", "waiting"), timeout=120 if live else 40)
        rows = self.ra.api("GET", f"runs/{rid}/tool-calls")
        print(
            "run",
            state["status"],
            [(row["tool_id"], row["status"]) for row in rows],
            flush=True,
        )
        assert state["status"] == "completed"
        return [v for v in rows if v["tool_id"].endswith(".measure")]

    def use(self, revised=False):
        assert not self.ra.api("GET", "sessions/" + self.original)["selection"]
        sid = self.ra.api(
            "POST", "sessions", dict(agent_id="musician", selection=[self.choice])
        )["id"]
        live = revised and os.getenv("ITERATION_REAL_PROBE") == "1" and not getattr(self, "live_done", False)
        self.model.live = live
        try:
            matches = self.exercise(sid)
        finally:
            self.model.live = False
        if live:
            assert matches, "Real model did not use the approved tool"
            self.live_done = True
            print("Live provider RA run", self.last_run, flush=True)
        if not matches:
            if len(self.model.prompts) > 1:
                print("refresh", self.model.prompts[1][:380], flush=True)
            print("search", self.model.prompts[-1][:380], flush=True)
        (call,) = matches
        assert (
            call["status"] == "completed"
            and call["external_dispatch"]["transport"] == "core"
            and call["binding"]["instance_ref"] == oic.instance_ref("studio", "studio", "meter", "rhythm-use")
        )
        expected = dict(intervals=[5, 29, 5], max_interval=29)
        if revised:
            expected["total_ms"] = 39
        assert call["result"]["structuredContent"] == expected
        assert call["oi_call_id"]
        self.sid = sid
        print("PASS fresh session and native Core call returned", expected, flush=True)

    def revoke(self):
        doc = self.admin("GET", "agents/musician")
        self.admin(
            "PATCH",
            "agents/musician",
            dict(expected_revision=doc["revision"], allowed_selection=[]),
        )
        assert not self.exercise(self.sid)
        assert (
            len(self.model.prompts) == 3
            and "rhythm_use_measure" not in self.model.prompts[-1]
        )
        print("PASS prior session no longer sees the revoked tool", flush=True)
