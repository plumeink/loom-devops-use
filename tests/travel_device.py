"""Install a reviewed One project on a fresh Windows OIC from a paired Linux fixture.

The SSH controller forwards only test OIS and archive ports 39680/39681.
Use a reviewed, independently pinned v2. This executes code on this device.
"""
import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time


SAMPLE = {"timestamps": [17, 22, 51, 56]}
EXPECTED = dict(intervals=[5, 29, 5], max_interval=29, total_ms=39)
REGISTRY = "http://127.0.0.1:39680"
REGISTRY_REF = "inst-" + sha256(b'["studio","studio","registry","registry"]').hexdigest()[:30]
ARCHIVES = "http://127.0.0.1:39681/"


def compact(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def approve_plan(plan, sha):
    # The channel may not choose a package, input, endpoint or command here.
    origin = plan["registry"]
    if (not re.fullmatch("[a-f0-9]{32}", plan["check_id"])
            or not re.fullmatch("[a-f0-9]{64}", plan["fingerprint"])
            or plan["sha256"] != sha or plan["source"] != ARCHIVES + sha + ".zip"
            or plan["package"] != "rhythm-use" or plan["version"] != "2.0.0"
            or plan["action"] != "measure" or plan["request"] != "music/r2"
            or plan["device"] != "travel-win" or plan["platform"] != "windows"
            or plan["arch"] != "amd64" or compact(plan["input"]) != compact(SAMPLE)
            or not origin["instance_id"] or origin["endpoint"] != REGISTRY
            or origin["name"] != "lab" or origin["publisher"] != "team"
            or origin["kind"] != "app" or origin["instance_ref"] != REGISTRY_REF
            or origin["package"] != "rhythm-use" or origin["version"] != "2.0.0"):
        raise ValueError("The operator check differs from the approved Windows test")


def measure(plan, call):
    info = json.loads(call("doctor"))["status"]
    pkg = json.loads(call("inspect", "rhythm-use"))
    observed = pkg["registry"]
    origin = {key: observed[key] for key in (
        "instance_id", "endpoint", "name", "publisher", "kind", "instance_ref",
        "package", "version", "size_bytes",
    )}
    report = dict(
        request=plan["request"], check_id=plan["check_id"], fingerprint=plan["fingerprint"],
        device=info["host_id"], platform=platform.system().lower(), arch=platform.machine().lower(),
        registry=origin, source=pkg["source"], sha256=pkg["sha256"], package=pkg["name"],
        version=pkg["version"], action="measure", input=SAMPLE,
    )
    if not info["running"] or observed.get("deprecated") or compact(report) != compact(plan):
        raise ValueError("Installed package, device or Registry differs from the approved plan")
    call("run", "rhythm-use")
    outcome = json.loads(call("test", "rhythm-use.measure", "--input", compact(SAMPLE)))
    if (outcome["local"] is not True or outcome["instance"] != "rhythm-use"
            or outcome["action"] != "measure" or compact(outcome["result"]) != compact(EXPECTED)):
        raise ValueError("Unexpected measurement")
    return dict(report, result=outcome["result"])


def run(args, root, stack):
    # A private Python 3 launcher prevents the Windows Store alias opening.
    subprocess.run([sys.executable, "-I", "-B", "-m", "venv", "--without-pip", str(root / "py")],
                   check=True, timeout=30)
    scripts = root / "py" / "Scripts"
    shutil.copyfile(scripts / "python.exe", scripts / "python3.exe")
    key = secrets.token_hex(32)
    env = {k: v for k, v in os.environ.items()
           if k.upper() in {"SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "LANG"}}
    env.update(HOME=str(root), USERPROFILE=str(root), TEMP=str(root), TMP=str(root),
               PATH=os.pathsep.join((str(scripts), os.path.join(env["SYSTEMROOT"], "System32"))),
               READ=key, PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
    server = subprocess.Popen(args.command[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, encoding="utf8")
    timer = threading.Timer(350, server.kill)
    timer.start()
    stack.callback(timer.cancel)
    def close():
        if server.poll() is None:
            try:
                server.stdin.close()
                server.wait(timeout=30)
            except (subprocess.TimeoutExpired, OSError):
                server.kill()
                server.wait(timeout=10)
    stack.callback(close)
    server.stdin.write(key + "\n")
    server.stdin.flush()
    for line in server.stdout:
        if line.startswith("INSTALL "):
            plan = json.loads(line[len("INSTALL "):])
            approve_plan(plan, args.sha)
            break
    else:
        raise RuntimeError("Paired test did not reach Registry v2")
    config = root / "travel.yaml"
    url = REGISTRY
    config.write_text(json.dumps(dict(version=1, local_only=True, state_dir=".oic",
        host=dict(id="travel-win"), management=dict(registries=dict(lab=url),
        registry_credentials=dict(lab="READ")))), encoding="utf8")
    cmd = [str(args.oic.resolve(strict=True)), "--config", str(config)]

    def call(*parts):
        return subprocess.check_output([*cmd, *parts], env=env, cwd=root, timeout=35,
                                       stdin=subprocess.DEVNULL)

    with subprocess.Popen([*cmd, "start", "--foreground"], env=env, cwd=root,
                          stdin=subprocess.DEVNULL) as proc:
        try:
            for _ in range(60):
                if proc.poll() is not None:
                    raise RuntimeError("Test OIC stopped")
                try:
                    if json.loads(call("status"))["pid"] == proc.pid:
                        break
                except subprocess.CalledProcessError:
                    pass
                time.sleep(.2)
            else:
                raise TimeoutError("OIC did not start")
            call("registry", "add", "lab", url)
            call("trust", ARCHIVES + args.sha + ".zip", "--sha256", args.sha)
            call("install", "lab/app/team/rhythm-use", "--sha256", args.sha)
            report = measure(plan, call)
            print("PASS Windows fresh OIC", args.sha, report["result"], flush=True)
        finally:
            if proc.poll() is None:
                try:
                    call("stop")
                    proc.wait(timeout=8)
                except subprocess.SubprocessError:
                    proc.kill()
    payload = compact(report)
    server.stdin.write(payload + "\n")
    server.stdin.close()
    expected_ack = "DEVICE_RECEIPT " + plan["check_id"] + " " + sha256(payload.encode()).hexdigest()
    received = []
    for line in server.stdout:
        if line.startswith("DEVICE_RECEIPT "):
            received.append(line.strip())
        if line.startswith("PASS"):
            print(line.strip())
    if server.wait(timeout=25):
        raise RuntimeError("Remote rollback or cleanup failed")
    if received != [expected_ack]:
        raise RuntimeError("Missing or mismatched operator receipt for this check")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--oic", type=Path, required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if (os.name != "nt" or len(args.command) < 2 or args.command[0] != "--"
            or not re.fullmatch("[a-f0-9]{64}", args.sha)):
        parser.error("Use on Windows with a reviewed SHA-256 and -- before the SSH command")
    with tempfile.TemporaryDirectory(prefix="travel-") as tmp, ExitStack() as stack:
        run(args, Path(tmp), stack)
