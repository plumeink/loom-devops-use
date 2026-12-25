"""Local packaging tests. No network, credentials or sibling repositories required."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import yaml

from catalog import build


class RegistryBuild(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.out = self.root / "releases"

    def source(self, repo, files):
        root = self.root / repo
        root.mkdir(exist_ok=True)
        if not (root / ".git").exists():
            build.git(root, "init", "-q")
        for name, text in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        build.git(root, "add", ".")
        build.git(root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                  "commit", "--no-gpg-sign", "-qm", "Fixture")
        return build.git(root, "rev-parse", "HEAD")

    def catalog(self, *args):
        build.main(["--root", str(self.root), "--out", str(self.out),
                    "--publisher", "fixture", *args])
        return json.loads((self.out / "manifest.json").read_bytes())["releases"]

    def test_git_snapshot_allowlist_and_immutable_versions(self):
        git_commit = self.source("3d-scene-use", {
            "oiapp/app.yaml": json.dumps(dict(version=1, app=dict(code="scene-use"),
                                              runtime=dict(command=["python", "-B", "worker.py"]))),
            "oiapp/worker.py": "print(1)",
            "oiapp/test_worker.py": "print('test')",
            "oiapp/private.json": "{}",
        })
        worker = self.root / "3d-scene-use/oiapp/worker.py"
        worker.write_text("print(2)", encoding="utf-8")
        build.git(worker.parent, "add", "worker.py")
        worker.write_text("print(3)", encoding="utf-8")
        args = ("--repo", "3d-scene-use", "--platform", "windows", "--version", "2026.1201.1")
        first, = self.catalog(*args)
        self.assertEqual(first["commit"], git_commit)
        path = self.out / first["path"]
        data = path.read_bytes()
        self.assertEqual(first["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(first["size_bytes"], len(data))
        with zipfile.ZipFile(path) as z:
            self.assertEqual(sorted(z.namelist()), ["app.yaml", "worker.py"])
            self.assertEqual(z.read("worker.py"), b"print(1)")
            self.assertEqual(json.loads(z.read("app.yaml"))["app"], dict(
                code="scene-use", version="2026.1201.1", platform="windows", arch="amd64"))

        self.source("3d-scene-use", {"oiapp/worker.py": "print(4)"})
        self.assertEqual(self.catalog(*args, "--ref", "3d-scene-use=" + git_commit), [first])
        with self.assertRaisesRegex(ValueError, "Immutable release"):
            self.catalog(*args)
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(json.loads((self.out / "manifest.json").read_bytes())["releases"], [first])

    def test_chat_adapter_includes_its_dependencies_only(self):
        self.source("loom-chat", {
            "oiapp/app.yaml": "app: {code: loom-chat}\nruntime: {command: [python, worker.py]}",
            "oiapp/worker.py": "import psycopg",
            "requirements.txt": "psycopg[binary]>=3.2,<4\nredis>=5,<8\n",
            "server.py": "unused",
            "chat.sqlite": "old state",
        })
        release, = self.catalog("--only", "loom-chat", "--platform", "linux")
        with zipfile.ZipFile(self.out / release["path"]) as z:
            self.assertEqual(set(z.namelist()), {"app.yaml", "worker.py", "requirements.txt"})
            self.assertIn(b"psycopg[binary]", z.read("requirements.txt"))

    def test_chat_gateway_has_separate_identity_and_no_site_data(self):
        self.source("loom-chat", {
            "oiapp/app.yaml": "app: {code: loom-chat}\nruntime: {command: [python, worker.py]}",
            "oiapp/worker.py": "print('personal')",
            "oiapp/gateway/app.yaml": "app: {code: loom-chat-gateway}\nruntime: {command: [python, worker.py]}",
            "oiapp/gateway/worker.py": "print('host')",
            "oiapp/gateway/token": "must never ship",
            "requirements.txt": "psycopg[binary]>=3.2,<4\nredis>=5,<8\n",
        })
        packages = self.catalog("--repo", "loom-chat", "--platform", "windows")
        expected = {"loom-chat": b"print('personal')", "loom-chat-gateway": b"print('host')"}
        self.assertCountEqual([r["manifest"]["name"] for r in packages], expected.keys())
        for release in packages:
            with zipfile.ZipFile(self.out / release["path"]) as z:
                self.assertEqual(set(z.namelist()), {"app.yaml", "worker.py", "requirements.txt"})
                self.assertEqual(z.read("worker.py"), expected[release["manifest"]["name"]])

    def test_rule_engine_ships_schema_but_not_runtime_state(self):
        schema = "CREATE TABLE decisions (id TEXT PRIMARY KEY);"
        self.source("loom-oi", {
            "apps/rule-engine/app.yaml": "app: {code: rule-engine}\nruntime: {command: [python, worker.py]}",
            "apps/rule-engine/worker.py": "import rule_engine",
            "apps/rule-engine/rule_engine.py": "from pathlib import Path\nPath(__file__).with_name('state.sql').read_text()",
            "apps/rule-engine/state.sql": schema,
            "apps/rule-engine/state.db": "private decisions",
            "apps/rule-engine/attention/worker.py": "print('another app')",
        })
        releases = self.catalog("--only", "rule-engine")
        self.assertCountEqual([r["manifest"]["platform"] for r in releases], ["linux", "windows"])
        for release in releases:
            with zipfile.ZipFile(self.out / release["path"]) as z:
                self.assertEqual(set(z.namelist()), {"app.yaml", "worker.py", "rule_engine.py", "state.sql"})
                self.assertEqual(z.read("state.sql"), schema.encode())

    def test_shared_modules_are_copied_without_sibling_apps(self):
        self.source("loom-oi-apps", {
            "apps/model-use/app.yaml": "app: {code: model-use}\nruntime: {command: [python, worker.py]}",
            "apps/model-use/worker.py": "import signals, store",
            "apps/model-use/requirements.txt": "Pillow",
            "apps/media-use/signals.py": "x = 1",
            "apps/media-use/store.py": "y = 2",
            "apps/media-use/worker.py": "not the requested worker",
        })
        release, = self.catalog("--only", "model-use", "--platform", "linux")
        self.assertRegex(release["manifest"]["version"], r"^\d{4}\.\d{3,4}\.\d+$")
        with zipfile.ZipFile(self.out / release["path"]) as z:
            self.assertEqual(z.read("worker.py"), b"import signals, store")
            self.assertEqual(z.read("signals.py"), b"x = 1")
            self.assertEqual(z.read("store.py"), b"y = 2")
            command = yaml.safe_load(z.read("app.yaml"))["runtime"]["command"]
            self.assertIn("-B", command)
            self.assertEqual(command[0], "python3")

    def test_linux_build_leaves_windows_code_mode_for_the_native_runner(self):
        self.source("loom-oi", {
            "apps/code-mode/app.yaml": "app: {code: code-mode}\nruntime: {command: [./loom-code-mode]}",
        })
        with patch.object(build.sys, "platform", "linux"), patch.object(build, "native", return_value=b"worker") as native:
            release, = self.catalog("--only", "code-mode")
            self.assertEqual(release["manifest"]["platform"], "linux")
            self.assertEqual(native.call_count, 1)
            self.assertEqual(native.call_args.args[2], "linux")
            excluded = json.loads((self.out / "manifest.json").read_bytes())["excluded"]
            self.assertIn("loom-oi/apps/code-mode/windows", {item["source"] for item in excluded})
            with self.assertRaisesRegex(ValueError, "Windows MSVC"):
                self.catalog("--only", "code-mode", "--platform", "windows")

    def test_windows_code_mode_zip_requires_ready_and_real_execution(self):
        # Run a protocol fixture from the staged ZIP on any test host.
        popen = subprocess.Popen

        def run_fixture(command, **kwargs):
            return popen([sys.executable, "-I", *command], **kwargs)

        worker = """import json
start = json.loads(input())
assert start['type'] == 'start' and start['protocol'] == 1
print(json.dumps(dict(type='ready', protocol=1, handlers=['execute'])), flush=True)
call = json.loads(input())
assert call['type'] == 'invoke' and call['handler'] == 'execute' and call['input']['code'] == 'return 6*7'
print(json.dumps(dict(type='result', call_id=call['call_id'], result=ANSWER)), flush=True)
"""
        manifest = dict(publisher="fixture", name="code-mode", platform="windows", arch="amd64", version="1.2.3")
        files = {"app.yaml": (b"app: {code: code-mode}\nruntime: {command: [./loom-code-mode.exe]}", 0o644)}
        self.out.mkdir()
        with patch.object(subprocess, "Popen", side_effect=run_fixture):
            for source, message in (("raise SystemExit(1)", "during start"),
                                    (worker.replace("ANSWER", "0"), "failed to execute")):
                files["loom-code-mode.exe"] = (source.encode(), 0o755)
                with self.assertRaisesRegex(RuntimeError, message):
                    build.save_zip(self.out, "app", manifest, files)
                self.assertFalse(list(self.out.rglob("*.zip")))
            files["loom-code-mode.exe"] = (worker.replace("ANSWER", "42").encode(), 0o755)
            release = build.save_zip(self.out, "app", manifest, files)
            self.assertTrue((self.out / release["path"]).is_file())

    def test_bundle_has_same_bytes_and_pins_as_platform_packages(self):
        files = {"go.mod": "", "go.sum": "", "internal/protocol/protocol.go": "",
                 "scripts/workspace/bundle.yaml": yaml.safe_dump(dict(
                     version=1, bundle=dict(code="workspace", version="0.1"),
                     packages=[dict(path=f"./apps/{name}/app.yaml") for name in build.CHILDREN]))}
        for name in build.CHILDREN:
            files[f"apps/{name}/app.yaml"] = yaml.safe_dump({
                "version": 1, "app": {"code": name},
                "runtime": {"command": [f"./runtime/oiapp-{name}"]},
            })
        files.pop("apps/shell/app.yaml")
        files["apps/shell/app.yaml.tmpl"] = (
            "app: {code: shell}\nruntime: {command: [./runtime/{{.Binary}}]}\n"
            "description: '{{.Interpreter}}'")
        self.source("loom-oi", files)
        with patch.object(build, "native", side_effect=lambda src, lang, p, dest: (p + dest.name).encode()):
            releases = self.catalog("--only", "workspace-bundle", "--version", "2026.1224.1")
        self.assertEqual(len(releases), 10)
        for release in releases[-2:]:
            self.assertEqual(release["kind"], "bundle")
            manifest = release["manifest"]
            platform = manifest["platform"]
            children = {r["manifest"]["name"]: r for r in releases
                        if r["kind"] == "app" and r["manifest"]["platform"] == platform}
            self.assertEqual(set(children), set(build.CHILDREN))
            with zipfile.ZipFile(self.out / release["path"]) as bundle:
                self.assertEqual(yaml.safe_load(bundle.read("bundle.yaml"))["bundle"]["version"], "2026.1224.1")
                self.assertEqual(len(manifest["packages"]), len(children))
                for pin in manifest["packages"]:
                    name = pin["name"]
                    self.assertEqual(pin["sha256"], children[name]["sha256"])
                    self.assertEqual(pin["publisher"], "fixture")
                    self.assertEqual(pin["version"], "2026.1224.1")
                    with zipfile.ZipFile(self.out / children[name]["path"]) as child:
                        for path in child.namelist():
                            self.assertEqual(bundle.read(f"apps/{name}/{path}"), child.read(path))
                        app = yaml.safe_load(child.read("app.yaml"))
                        binary = app["runtime"]["command"][0].removeprefix("./")
                        self.assertEqual(binary.endswith(".exe"), platform == "windows")
                        self.assertTrue(child.getinfo(binary).external_attr >> 16 & 0o100)
                        if name == "shell":
                            self.assertEqual(app["description"], "PowerShell 7" if platform == "windows" else "Bash")

    def test_manifest_preserves_json_names_and_open_values(self):
        magpie = build.app_document("app: {code: magpie-use}\nproperties: {on: {default: false}}")
        self.assertEqual(magpie["properties"], {"on": {"default": False}})
        with self.assertRaisesRegex(ValueError, "service"):
            build.app_document("app: {code: old}\nservice: {name: old}")
        episode = {"properties": {"summary": {"type": "string"}},
                   "patternProperties": {"^tags$": {}}, "additionalProperties": False}
        memory = build.app_document(json.dumps({"app": {"code": "memory-use"}, "actions": {
            "record_experience": {"input_schema": {"properties": {"episode": episode}}}}}))
        result = memory["actions"]["record_experience"]["input_schema"]["properties"]["episode"]
        self.assertEqual(result["properties"], {"summary": {"type": "string"}})
        self.assertEqual(result["patternProperties"], {"^tags$": {}})
        self.assertFalse(result["additionalProperties"])

    def test_kit_subset_excludes_private_integrations_and_creates_no_instances(self):
        packages = {}
        for key in build.KIT_CHILDREN:
            name = build.APPS[key].folder.split("/")[-1]
            item = dict(manifest=dict(name=name, version="1.2.3", publisher="kit"), sha256="a" * 64)
            packages[key] = {"app.yaml": (name.encode(), 0o644)}, item
        packages["sandbox-admin"] = packages["file-manager"]
        files, pins = build.bundle(self.root, "1.2.3", packages, build.KIT)
        doc = yaml.safe_load(files["bundle.yaml"][0])
        names = {"computer-use", "file-manager", "dockerctl", "docker-use", "diagram-composer", "file-kit"}
        self.assertEqual({p["name"] for p in pins}, names)
        self.assertEqual(doc["bundle"]["code"], "loom-oi-server-kit")
        self.assertFalse(doc.get("instances"))
        self.assertEqual({p["path"] for p in doc["packages"]}, set(files) - {"bundle.yaml"})
        self.assertEqual(len(pins), 6)

    def test_eval_uses_isolated_worker_layout_and_reviewed_catalog(self):
        files = {name: "" for name in build.EVAL_FILES}
        files["app/app.yaml"] = json.dumps({
            "app": {"code": build.EVAL}, "runtime": {"command": ["python3", "-I", "-B", "-u", "worker.py"]}})
        files["app/worker.py"] = "import one_evals.service"
        files["cases/private.json"] = "private"
        files["runs/results.jsonl"] = "private"
        self.source(build.EVAL, files)
        releases = self.catalog("--repo", build.EVAL)
        self.assertEqual(len(releases), 2)
        for release in releases:
            with zipfile.ZipFile(self.out / release["path"]) as z:
                self.assertEqual(z.read("app.yaml"), z.read("app/app.yaml"))
                self.assertNotIn("cases/private.json", z.namelist())
                self.assertNotIn("runs/results.jsonl", z.namelist())
                self.assertIn("one_evals/service.py", z.namelist())
                self.assertIn("app/worker.py", z.namelist())
                self.assertEqual(json.loads(z.read("app.yaml"))["runtime"]["command"][-1], "app/worker.py")

    def test_rejects_out_of_scope_recipes_and_archive_names(self):
        for name in ("_template", "wechat-use", "wechat-link", "ra-event-bridge", "sandbox-admin"):
            with self.assertRaisesRegex(ValueError, "Unknown apps"):
                self.catalog("--only", name)
        for path in ("../worker.py", "/worker.py", "C:/worker.py", "dir\\worker.py"):
            with self.assertRaisesRegex(ValueError, "Unsafe archive"):
                build.save_zip(self.out, "app", {}, {path: (b"x", 0o644)})
