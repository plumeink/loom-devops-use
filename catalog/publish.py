"""Site-side publisher. Credentials never leave this host. No unpack or execution."""
import argparse
import contextlib
import hashlib
import http.server
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import ssl
import stat
import tempfile
import urllib.request
import zipfile


def checked(entry, policy):
    """Release identity, source scope and ACL come from the operator, never from CI."""
    rule = policy["repositories"][entry["repo"]]
    m, kind, digest = entry["manifest"], entry["kind"], entry["sha256"]
    if (kind not in ("app", "bundle") or m["name"] not in rule.get(kind, [])
            or m["platform"] not in rule.get("platforms", {}).get(m["name"], ("windows", "linux")) or m["arch"] != "amd64"
            or m["publisher"] != policy["publisher"]
            or not re.fullmatch(r"\d{4}\.\d{1,4}\.\d{1,15}", m["version"])
            or not re.fullmatch("[0-9a-f]{40}", entry["commit"])
            or not re.fullmatch("[0-9a-f]{64}", digest)
            or type(entry["size_bytes"]) is not int or not 0 < entry["size_bytes"] <= 1 << 30
            or not rule["channels"] or len(json.dumps(m)) > 65536):
        raise ValueError("release outside publishing policy")
    expected = f"{m['publisher']}/{kind}/{m['name']}/{m['version']}/{m['platform']}-{m['arch']}.zip"
    if entry["path"] != expected:
        raise ValueError("invalid archive path")
    return rule


def verify(path, entry):
    if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_size != entry["size_bytes"]:
        raise ValueError("invalid archive length")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != entry["sha256"]:
            raise ValueError("digest mismatch")
    with zipfile.ZipFile(path) as z:
        seen = set()
        if len(z.infolist()) > 50000 or sum(x.file_size for x in z.infolist()) > 1 << 30:
            raise ValueError("archive limit exceeded")
        for item in z.infolist():
            name = item.filename
            if (not name or name.startswith("/") or "\\" in name or ":" in name
                    or ".." in PurePosixPath(name).parts or name.casefold() in seen
                    or stat.S_ISLNK(item.external_attr >> 16) or item.flag_bits & 1):
                raise ValueError("unsafe archive entry")
            seen.add(name.casefold())
        if ("app.yaml" if entry["kind"] == "app" else "bundle.yaml") not in seen:
            raise ValueError("missing descriptor")


@contextlib.contextmanager
def atomic(path):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            yield f
            f.flush()
            os.fsync(f.fileno())
            os.fchmod(f.fileno(), 0o640)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def submit(policy, entry):
    sha = entry["sha256"]
    action = "publish_bundle" if entry["kind"] == "bundle" else "publish_package"
    ref = dict(store="releases", file_id=sha, size_bytes=entry["size_bytes"], sha256=sha)
    artifact = dict(file_ref=ref, url=policy["origin"] + "/" + sha + ".zip")
    body = dict(instance_ref=policy["instance_ref"], action=action,
                expected_source=dict(channel=policy["channel"], app="registry", action=action),
                arguments=dict(manifest=entry["manifest"], artifact_ref=artifact))
    ctx = ssl.create_default_context(cafile=policy.get("ca"))
    client = urllib.request.build_opener(NoRedirect(), urllib.request.ProxyHandler({}),
                                         urllib.request.HTTPSHandler(context=ctx))
    if not policy["ois"].startswith("https://"):
        raise ValueError("HTTPS required")
    token = Path(policy["credential"]).read_text().strip()
    request = urllib.request.Request(policy["ois"] + "/api/v1/exec", json.dumps(body).encode(),
                                     {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with client.open(request, timeout=95) as r:
        result = json.load(r)
    receipt = result.get("result", {})
    if (receipt.get("sha256") != sha or receipt.get("kind") != entry["kind"]
            or any(receipt.get(k) != entry["manifest"][k] for k in ("name", "version", "publisher", "platform", "arch"))):
        raise ValueError("invalid Registry receipt: " + str((result.get("error") or {}).get("code", "unknown")))


def publish(policy, entry, src):
    import fcntl
    rule = checked(entry, policy)
    target, sha = Path(policy["directory"]), entry["sha256"]
    dest, acl = target / (sha + ".zip"), target / "access.json"
    with (target / ".publish.lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        access = json.loads(acl.read_text()) if acl.exists() else {}
        if sha in access and access[sha] != rule["channels"]:
            raise ValueError("digest already published under a different access policy")
        verify(src, entry)
        if not dest.exists():
            with atomic(dest) as f, src.open("rb") as stream:
                shutil.copyfileobj(stream, f, 1 << 20)
        verify(dest, entry)
        submit(policy, entry)
        with atomic(target / (sha + ".json")) as f:
            f.write(json.dumps(entry, sort_keys=True).encode())
        access[sha] = rule["channels"]
        with atomic(acl) as f:
            f.write(json.dumps(access, sort_keys=True).encode())
    print("published", entry["path"], sha[:12], flush=True)


def publish_all(policy, source):
    index = json.loads((source / "manifest.json").read_text())
    if index["schema"] != 1 or not index["releases"]:
        raise ValueError("missing releases")
    for entry in sorted(index["releases"], key=lambda x: x["kind"]):
        checked(entry, policy)
        path = source / entry["path"]
        if not path.resolve().is_relative_to(source.resolve()):
            raise ValueError("archive outside build root")
        publish(policy, entry, path)


def serve(directory, port, fallback=None):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if not re.fullmatch(r"/[0-9a-f]{64}\.zip", self.path):
                return self.send_error(404)
            path = directory / self.path[1:]
            if fallback and not path.exists():
                path = fallback / self.path[1:]
            if not path.is_file() or path.is_symlink() or path.stat().st_size > 1 << 30:
                return self.send_error(404)
            with path.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != self.path[1:65]:
                    return self.send_error(404)
                f.seek(0)
                self.send_response(200)
                self.send_header("Content-Length", str(os.fstat(f.fileno()).st_size))
                self.send_header("Content-Type", "application/zip")
                self.end_headers()
                shutil.copyfileobj(f, self.wfile, 1 << 20)
    http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    server = sub.add_parser("serve")
    server.add_argument("directory", type=Path)
    server.add_argument("--fallback", type=Path)
    server.add_argument("--port", type=int, default=8851)
    publisher = sub.add_parser("publish")
    publisher.add_argument("policy", type=Path)
    publisher.add_argument("build", type=Path)
    args = parser.parse_args()
    if args.command == "serve":
        serve(args.directory, args.port, args.fallback)
    else:
        publish_all(json.loads(args.policy.read_text()), args.build)
