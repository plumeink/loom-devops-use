"""Run receipt checks with two reviewed One packages and no access to a site."""

import argparse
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


def docker(*args, timeout=45):
    return subprocess.check_output(
        ["docker", *args], timeout=timeout, text=True
    ).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", type=Path, required=True)
    parser.add_argument("--harness", type=Path, required=True)
    for name in ("first", "second"):
        parser.add_argument("--" + name, type=Path, required=True)
        parser.add_argument("--" + name + "-sha", required=True)
    args = parser.parse_args()
    images = json.loads(args.lock.read_text())["images"]
    for key in ("runtime", "postgres", "redis"):
        if not re.fullmatch("sha256:[0-9a-f]{64}", images[key]):
            raise SystemExit("Use an initial Kit release lock")
    with ExitStack() as stack:
        work = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        # Bind only test inputs, never the installation, manager state or credentials.
        for name in ("first", "second"):
            data = getattr(args, name).read_bytes()
            if sha256(data).hexdigest() != getattr(args, name + "_sha"):
                raise SystemExit("Reviewed digest mismatch")
            (work / (name + ".zip")).write_bytes(data)
        shutil.copyfile(args.harness, work / "harness.py")
        for path in work.iterdir():
            path.chmod(0o444)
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

        volumes = ["-v", f"{work}:/example:ro"]
        for folder in ("tests", "providers", "manager", "executor", "sdk"):
            volumes.extend(["-v", f"{ROOT / folder}:/{folder}:ro"])
        subprocess.run(
            [
                "docker",
                "run",
                "--rm",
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
                "LOOM_REDIS_URL=redis://127.0.0.1:6379",
                "-e",
                "LOOM_DATABASE_URL=postgresql://postgres@127.0.0.1:5432/postgres",
                "-e",
                "LOOM_TEST_BIN=/opt/loom/loom-remote-agent/target/debug/loom-harness",
                "--entrypoint",
                "python",
                images["runtime"],
                "-B",
                "/tests/oi_release.py",
                "/example/first.zip",
                "--upgrade",
                "/example/second.zip",
                "--with-ra",
            ],
            check=True,
            stdin=subprocess.DEVNULL,
        )


if __name__ == "__main__":
    main()
