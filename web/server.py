"""Loopback management API. OIC and operators use separate scoped site grants."""

import hmac
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from executor.jobs import drain
from manager.api import call
from manager.maintenance import tick
from manager.supervision import tick as supervise
from manager.state import Store
from sdk.contract import Refusal, compact, fields, loads, require


def get_actor(site, bearer):
    require(bearer.startswith("Bearer "), "denied")
    matched = []
    for principal, grant in site.get("grants", {}).items():
        token = os.environ.get(grant.get("token_env", ""), "")
        if len(token) >= 24 and hmac.compare_digest(
            token.encode(), bearer[7:].encode()
        ):
            matched.append(principal)
    require(len(matched) == 1 and matched[0] != "@local", "denied")
    return matched[0]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send_result(self, status, data, mime="application/json"):
        body = data if isinstance(data, bytes) else compact(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/":
            return self.send_result(
                200, Path(__file__).with_name("index.html").read_bytes(), "text/html"
            )
        self.send_result(404, {})

    def do_POST(self):
        db = Store(self.server.directory)
        try:
            require(self.path == "/v1/call", "unknown_endpoint")
            actor = get_actor(db.site(), self.headers.get("Authorization", ""))
            n = int(self.headers.get("Content-Length", "0"))
            require(
                0 < n <= 262144
                and self.headers.get_content_type() == "application/json"
            )
            req = loads(self.rfile.read(n))
            fields(req, "action input", "request_id")
            result = call(db, actor, req["action"], req["input"], req.get("request_id"))
            self.server.signal.set()
            self.send_result(200, result)
        except Refusal as e:
            self.send_result(
                403 if e.code == "denied" else 409, dict(error=e.code, **e.details)
            )
        except (OSError, TypeError, ValueError, KeyError, RecursionError):
            self.send_result(400, dict(error="invalid_request_or_config"))
        finally:
            db.db.close()


def server_at(db, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.directory = db.path
    server.signal = threading.Event()
    return server


def serve(db, port):
    server = server_at(db, port)

    def background():
        worker = Store(db.path)
        while True:
            try:
                drain(worker)
                tick(worker)
                supervise(worker)
            except Refusal as e:
                if e.code != "executor_busy":
                    raise
            server.signal.wait(2)
            server.signal.clear()

    threading.Thread(target=background, daemon=True).start()
    print("DevOps listening on 127.0.0.1", server.server_port, flush=True)
    server.serve_forever()
