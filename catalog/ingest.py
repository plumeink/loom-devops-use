"""Receive CI releases through a local systemd socket behind the site's HTTPS ingress."""
import http.server
import json
import os
from pathlib import Path
import socket
import socketserver
import sys
import time
import urllib.error

from publish import checked, publish


def authorize(policy, entry, claims):
    rule = checked(entry, policy)
    repo, flow = rule["repository"], policy["workflow"]
    caller = flow if flow.startswith(repo + "/") else repo + "/.github/workflows/registry.yml@refs/heads/main"
    if (claims.get("repository") != repo or claims.get("repository_id") != str(rule["id"])
            or claims.get("repository_visibility") != rule["visibility"]
            or claims.get("sha") != entry["commit"] or claims.get("ref") != "refs/heads/main"
            or claims.get("event_name") not in ("push", "workflow_dispatch")
            or claims.get("workflow_ref") != caller or claims.get("job_workflow_ref", caller) != flow
            or claims.get("runner_environment") != "github-hosted"
            or (rule["visibility"] == "private" and "*" in rule["channels"])):
        raise PermissionError("unexpected workflow identity")


def receive(policy, msg, data):
    # Serialize writes (UnixStreamServer). Idempotent retries never append twice.
    entry, op, offset = msg["entry"], msg["operation"], msg["offset"]
    if type(offset) is not int or offset < 0 or op not in {"begin", "append", "publish"}:
        raise ValueError("invalid offset or operation")
    size, sha = entry["size_bytes"], entry["sha256"]
    tmp = Path(policy["spool"])
    dest = Path(policy["directory"]) / (sha + ".zip")
    part = tmp / (entry["repo"] + "-" + sha + ".part")
    n = part.stat().st_size if part.exists() else 0
    if op == "begin":
        for p in tmp.glob("*.part"):
            if time.time() - p.stat().st_mtime > 86400:
                p.unlink()
        if dest.is_file():
            return size
        return n if part.exists() else 0
    if op == "append":
        if not data or offset + len(data) > size:
            raise ValueError("bad chunk length")
        if offset < n and offset + len(data) <= n:
            with part.open("rb") as f:
                f.seek(offset)
                if f.read(len(data)) == data:
                    return offset + len(data)
        if offset != n or sum(p.stat().st_size for p in tmp.glob("*.part")) + len(data) > 4 << 30:
            raise ValueError("wrong chunk position or quota exceeded")
        with part.open("ab") as f:
            f.write(data)
        return n + len(data)
    if offset != size or data or (n != size and not dest.is_file()):
        raise ValueError("incomplete upload")
    try:
        publish(policy, entry, dest if dest.is_file() else part)
    finally:
        part.unlink(missing_ok=True)
    return size


class Handler(http.server.BaseHTTPRequestHandler):
    def respond(self, status, offset=0):
        body = json.dumps(dict(offset=offset)).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        import jwt
        policy = self.server.policy
        if self.path != "/registry/v1/upload" or self.headers.get("Transfer-Encoding"):
            return self.respond(404)
        self.connection.settimeout(25)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1 << 20:
                return self.respond(413)
            auth = self.headers.get("Authorization", "")
            if not auth.startswith("Bearer ") or not 30 < len(auth) < 16384:
                return self.respond(401)
            token = auth[7:]
            key = self.server.keys.get_signing_key_from_jwt(token)
            claims = jwt.decode(token, key.key, algorithms=["RS256"],
                                audience=policy["audience"], issuer="https://token.actions.githubusercontent.com",
                                options={"require": ["exp", "iat", "nbf", "aud", "iss"]})
            body = self.rfile.read(length)
            desc, sep, data = body.partition(b"\n")
            if len(body) != length or len(desc) > 70000 or not sep:
                raise ValueError("invalid chunk")
            msg = json.loads(desc)
            authorize(policy, msg["entry"], claims)
        except (PermissionError, jwt.PyJWTError, ValueError, KeyError, TypeError) as exc:
            print("refused", type(exc).__name__, flush=True)
            return self.respond(403)
        try:
            done = receive(policy, msg, data)
        except (ValueError, KeyError, TypeError) as exc:
            print("invalid upload", type(exc).__name__, flush=True)
            return self.respond(422)
        except Exception as exc:
            print("unavailable", type(exc).__name__, getattr(exc, "code", ""), flush=True)
            return self.respond(503)
        self.respond(200, done)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    import jwt
    if int(os.environ.get("LISTEN_PID", "0")) != os.getpid() or os.environ.get("LISTEN_FDS") != "1":
        raise SystemExit("one systemd socket required")
    with socketserver.UnixStreamServer("", Handler, bind_and_activate=False) as server:
        server.socket.close()
        server.socket = socket.socket(fileno=3)
        server.policy = json.loads(Path(sys.argv[1]).read_text())
        server.keys = jwt.PyJWKClient("https://token.actions.githubusercontent.com/.well-known/jwks", timeout=12)
        server.serve_forever()
