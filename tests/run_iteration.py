"""Run the managed Registry workflow or two reviewed packages without site access."""

import argparse
import sys
import json
import re
import shutil
import subprocess
import tempfile
import time
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def model_bridge(stack, work, provider_file):
    """A single opt-in exercise. No provider access file is mounted in the lab."""
    import os
    import socketserver
    import threading
    import urllib.request
    from http.server import BaseHTTPRequestHandler

    if (not provider_file.is_file() or provider_file.is_symlink()
            or provider_file.stat().st_mode & 0o077):
        raise SystemExit("Expected a private test provider file")
    endpoint = "https://api.deepseek.com/chat/completions"
    class Strict(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}), Strict())
    authorization = "Bearer " + provider_file.read_text(encoding="utf8").strip()

    class Relay(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.server.remaining -= 1
            try:
                length = int(self.headers["Content-Length"])
                if self.server.remaining < 0 or self.path != "/measure" or not 0 < length <= 262144:
                    raise ValueError()
                req = json.loads(self.rfile.read(length))
                payload = {"model": "deepseek-flash", "max_tokens": 2048, "stream": False,
                           "messages": req["messages"], "tools": req["tools"]}
                call = urllib.request.Request(endpoint, data=json.dumps(payload).encode(),
                        headers={"Authorization": authorization, "Content-Type": "application/json"})
                with http.open(call, timeout=50) as resp:
                    data = resp.read(262144)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(data)
            except Exception as exc:
                print("Live inference unavailable", getattr(exc, "code", type(exc).__name__), flush=True)
                self.send_error(502)

    # Only the isolated test user can connect. No network port or secret in the lab.
    path = work / "inference.sock"
    server = stack.enter_context(socketserver.UnixStreamServer(str(path), Relay))
    server.remaining = 7
    os.chown(path, 10001, 10001)
    os.chmod(path, 0o600)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    stack.callback(server.shutdown)


def docker(*args, timeout=45):
    return subprocess.check_output(
        ["docker", *args], timeout=timeout, text=True
    ).strip()


def offline_driver(work, wheelhouse, script):
    """Stage Python wheels for the locked Linux runtime without mounting the host venv."""
    wheels = work / "wheels"
    wheels.mkdir()
    for path in wheelhouse.glob("*.whl"):
        if path.is_symlink() or not path.is_file():
            raise SystemExit("Expected regular wheel files")
        shutil.copyfile(path, wheels / path.name)
    if not any(wheels.iterdir()):
        raise SystemExit("Expected offline Python wheels in --wheelhouse")
    shutil.copyfile(ROOT / "requirements.txt", work / "requirements.txt")
    # Install only in the disposable container's tmpfs. Preserve paired-mode stdin.
    bootstrap = """
import os, subprocess, sys
subprocess.run([sys.executable, "-B", "-m", "pip", "--isolated", "install",
                "--no-index", "--only-binary=:all:", "--no-cache-dir", "--no-compile",
                "--find-links=/example/wheels", "--target=/tmp/manager-libs",
                "-r", "/example/requirements.txt"], stdin=subprocess.DEVNULL, check=True)
os.environ["PYTHONPATH"] = "/tmp/manager-libs:/example"
os.execv(sys.executable, [sys.executable, "-B", *sys.argv[1:]])
"""
    return ["-c", bootstrap, *script]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", type=Path, required=True)
    parser.add_argument("--wheelhouse", type=Path,
                        help="Offline Linux wheels for requirements.txt if the runtime lacks psycopg")
    parser.add_argument("--supervised", action="store_true",
                        help="Exercise opt-in supervised updates with synthetic packages")
    parser.add_argument("--provider-file", type=Path,
                        help="Opt in to a paid live DeepSeek run for the approved v2 probe only")
    parser.add_argument("--travel-dir", type=Path, help="Empty private directory for a second machine's test forwards")
    parser.add_argument("--relay", type=Path, help="Path to loom-oi/scripts/e2e/replica_ra.py")
    parser.add_argument("--requests", type=Path,
                        help="Isolated One project root with reviewed rhythm-use r1 and r2 proposals")
    parser.add_argument("--harness", type=Path, required=True)
    parser.add_argument(
        "--one-app",
        type=Path,
        help="Use this One lab script and test the managed release path",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        help="Built Linux Registry app.yaml with runtime/oiapp-registry",
    )
    for name in ("first", "second"):
        parser.add_argument("--" + name, type=Path)
        parser.add_argument("--" + name + "-sha")
    args = parser.parse_args()
    if args.supervised and (args.requests or not args.one_app):
        parser.error("--supervised requires --one-app with synthetic packages")
    if args.provider_file and not args.requests:
        parser.error("Live inference requires both reviewed requests")
    if bool(args.relay) != bool(args.travel_dir) or args.travel_dir and not args.requests:
        parser.error("--travel-dir and --relay require reviewed --requests")
    supplied = [args.first, args.first_sha, args.second, args.second_sha]
    if args.one_app or args.registry:
        if not (args.one_app and args.registry) or args.first or args.second:
            parser.error("Use --one-app and --registry together without ZIP paths")
        if args.requests:
            if not all(re.fullmatch("[a-f0-9]{64}", d or "") for d in (args.first_sha, args.second_sha)):
                parser.error("Pin both reviewed requests with --first-sha and --second-sha")
        elif any(supplied):
            parser.error("Digests require --requests or ZIP paths")
    elif args.requests:
        parser.error("One proposals require --one-app and --registry")
    elif not all(supplied):
        parser.error("Specify both reviewed packages and SHA-256 values")
    images = json.loads(args.lock.read_text())["images"]
    for key in ("runtime", "postgres", "redis"):
        if not re.fullmatch("sha256:[0-9a-f]{64}", images[key]):
            raise SystemExit("Use an initial Kit release lock")
    with ExitStack() as stack:
        work = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        # Bind only test inputs, never the installation, manager state or credentials.
        if args.one_app:
            shutil.copyfile(args.one_app, work / "one_app.py")
            package = work / "registry"
            (package / "runtime").mkdir(parents=True)
            shutil.copyfile(args.registry, package / "app.yaml")
            worker = package / "runtime/oiapp-registry"
            shutil.copyfile(args.registry.parent / "runtime/oiapp-registry", worker)
            worker.chmod(0o555)
            script = ["/tests/iteration_e2e.py", "--with-ra"]
            if args.supervised:
                script.append("--supervised")
            if args.requests:
                sys.path.insert(0, str(ROOT))
                from providers.distribution import regular
                reviewed = work / "reviewed"
                reviewed.mkdir()
                for index, digest in enumerate((args.first_sha, args.second_sha), 1):
                    request = f"request-r{index}.json"
                    package = f"rhythm-use-{digest}.zip"
                    raw = regular(args.requests / request, 65536)
                    data = regular(args.requests / package)
                    doc = json.loads(raw)
                    if (doc.get("sha256") != digest or sha256(data).hexdigest() != digest
                            or doc.get("request_id") != f"r{index}"
                            or doc.get("package") != "rhythm-use"
                            or doc.get("version") != f"{index}.0.0"):
                        raise SystemExit("Wrong or modified reviewed request")
                    (reviewed / package).write_bytes(data)
                    (reviewed / request).write_bytes(raw)
                    print("Reviewed One request", index, digest, flush=True)
        else:
            for name in ("first", "second"):
                data = getattr(args, name).read_bytes()
                if sha256(data).hexdigest() != getattr(args, name + "_sha"):
                    raise SystemExit("Reviewed digest mismatch")
                (work / (name + ".zip")).write_bytes(data)
            script = [
                "/tests/oi_release.py",
                "/example/first.zip",
                "--upgrade",
                "/example/second.zip",
                "--with-ra",
            ]
        if args.wheelhouse:
            script = offline_driver(work, args.wheelhouse, script)
        shutil.copyfile(args.harness, work / "harness.py")
        if args.travel_dir:
            shutil.copyfile(args.relay, work / "replica_ra.py")
        for path in work.rglob("*"):
            path.chmod(
                0o555 if path.is_dir() or path.name == "oiapp-registry" else 0o444
            )
        work.chmod(0o755)

        def launch(*args):
            cid = docker("run", "--rm", "-d", "--pull=never", *args)
            if not re.fullmatch("[a-f0-9]{64}", cid):
                raise SystemExit("Unknown container")
            stack.callback(
                subprocess.run,
                ["docker", "stop", "--time", "3", cid],
                stdout=subprocess.DEVNULL,
                timeout=20,
            )
            return cid

        # No network interface other than loopback and no published ports.
        pg = launch(
            "--network",
            "none",
            "-e",
            "POSTGRES_HOST_AUTH_METHOD=trust",
            "--tmpfs",
            "/var/lib/postgresql/data:rw,size=256m",
            images["postgres"],
        )
        net = ["--network", "container:" + pg]
        launch(*net, "--tmpfs", "/data:rw,size=64m", images["redis"])
        for _ in range(60):
            if (
                subprocess.run(
                    [
                        "docker",
                        "exec",
                        pg,
                        "pg_isready",
                        "-h",
                        "127.0.0.1",
                        "-U",
                        "postgres",
                    ],
                    timeout=5,
                    check=False,
                    stdout=subprocess.DEVNULL,
                ).returncode
                == 0
            ):
                break
            time.sleep(0.3)
        else:
            raise SystemExit("Disposable database failed to start")

        # Use a separate database and a non-superuser on the same isolated PG.
        docker("exec", pg, "psql", "-X", "-h", "127.0.0.1", "-U", "postgres",
               "-v", "ON_ERROR_STOP=1", "-c", "CREATE ROLE devops_test LOGIN",
               "-c", "CREATE DATABASE devops_test OWNER devops_test",
               "-c", "REVOKE CONNECT ON DATABASE devops_test FROM PUBLIC")

        volumes = ["-v", f"{work}:/example:ro"]
        if args.provider_file:
            model_bridge(stack, work, args.provider_file)
            volumes.extend(["-e", "ITERATION_REAL_PROBE=1"])
        if args.travel_dir:
            private = args.travel_dir.resolve(strict=True)
            if (not re.fullmatch(r"/[A-Za-z0-9_./-]+", str(private))
                    or private.stat().st_mode & 0o077 or any(private.iterdir())):
                parser.error("Expected an empty 0700 directory accessible only to the SSH operator")
            relay = private / "relay"
            relay.mkdir()
            stack.callback(relay.rmdir)
            for service in ("registry", "package"):
                stack.callback((relay / f"ois-{service}.sock").unlink, missing_ok=True)
            relay.chmod(0o777)  # The private parent remains 0700.
            volumes.extend(["-v", f"{relay}:/relay", "-e", "TRAVEL_FIXTURE=1"])
        for folder in ("tests", "providers", "manager", "executor", "sdk"):
            volumes.extend(["-v", f"{ROOT / folder}:/{folder}:ro"])
        subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                *(["-i"] if args.travel_dir else []),
                "--init",
                "--pull=never",
                *net,
                "--user",
                "10001:10001",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--read-only",
                "--tmpfs",
                "/tmp:rw,nosuid,exec,size=200m,mode=1777",
                "--pids-limit",
                "320",
                *volumes,
                "-e",
                "HOME=/tmp",
                "-e",
                "PYTHONPATH=/example",
                "-e",
                "ONE_LAB_PATH=/example",
                "-e",
                "LOOM_REGISTRY_APP=/example/registry/app.yaml",
                "-e",
                "LOOM_OI_BIN=/opt/loom/loom-one/target/one-workbench",
                "-e",
                "LOOM_REDIS_URL=redis://127.0.0.1:6379",
                "-e",
                "LOOM_DATABASE_URL=postgresql://postgres@127.0.0.1:5432/postgres",
                "-e",
                "LOOM_DEVOPS_DATABASE_URL=postgresql://devops_test@127.0.0.1:5432/devops_test",
                "-e",
                "LOOM_TEST_BIN=/opt/loom/loom-remote-agent/target/debug/loom-harness",
                "--entrypoint",
                "python",
                images["runtime"],
                "-B",
                *script,
            ],
            check=True,
            # In paired mode keep stdin connected for both the initial
            # test-only read grant and the later JSON measurement line.
            stdin=None if args.travel_dir else subprocess.DEVNULL,
            timeout=320,
        )


if __name__ == "__main__":
    main()
