"""Loopback management API. OIC and operators use separate scoped site grants."""

import hmac
import os
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psycopg

from executor.jobs import drain
from manager import intake, routing
from manager.api import call
from manager.maintenance import tick
from manager.supervision import tick as supervise
from manager.state import DATABASE_ENV
from sdk.contract import Refusal, compact, fields, loads, require
from web.page import render


def get_actor(site, bearer):
    require(bearer.startswith("Bearer "), "denied")
    matched = []
    for principal, grant in site.get("grants", {}).items():
        name = grant.get("token_env", "")
        require(name.upper() != DATABASE_ENV, "invalid_token_env")
        token = os.environ.get(name, "")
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
            return self.send_result(200, render().encode("utf-8"), "text/html")
        self.send_result(404, {})

    def do_POST(self):
        try:
            require(self.path == "/v1/call", "unknown_endpoint")
            n = int(self.headers.get("Content-Length", "0"))
            require(
                0 < n <= 262144
                and self.headers.get_content_type() == "application/json"
            )
            req = loads(self.rfile.read(n))
            fields(req, "action input", "request_id")
            if not self.server.connections.acquire(blocking=False):
                return self.send_result(503, dict(error="manager_busy"))
            try:
                with closing(self.server.reopen()) as db:
                    actor = get_actor(db.base_site(), self.headers.get("Authorization", ""))
                    if req["action"] in intake.ACTIONS:
                        result = intake.call(db, actor, req["action"], req["input"])
                    else:
                        result = call(
                            db, actor, req["action"], req["input"], req.get("request_id")
                        )
            finally:
                self.server.connections.release()
            self.server.signal.set()
            self.send_result(200, result)
        except Refusal as e:
            self.send_result(
                403 if e.code == "denied" else 409, dict(error=e.code, **e.details)
            )
        except (OSError, TypeError, ValueError, KeyError, RecursionError):
            self.send_result(400, dict(error="invalid_request_or_config"))
        except psycopg.Error:
            self.send_result(503, dict(error="database_unavailable"))


def server_at(db, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.reopen = db.reopen
    server.connections = threading.BoundedSemaphore(4)
    server.signal = threading.Event()
    return server


def serve(db, port):
    server = server_at(db, port)

    # Keep one session for the worker. Web requests use at most four others.
    network_enabled = bool(db.base_site().get("network"))
    db.close()

    def background():
        while True:
            try:
                with closing(server.reopen()) as worker:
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
            except psycopg.Error:
                # A lost connection also lost its execution lock. Resume only
                # from the committed journal on a fresh, verified connection.
                print("DevOps database unavailable, reconnecting", flush=True)
                server.signal.wait(3)
                server.signal.clear()

    threading.Thread(target=background, daemon=True).start()
    print("DevOps listening on 127.0.0.1", server.server_port, flush=True)

    def public_probes():
        while True:
            try:
                with closing(server.reopen()) as observer:
                    routing.reconcile(observer)
            except (psycopg.Error, Refusal, ValueError, KeyError, TypeError, OSError):
                print("Public ingress observation unavailable, retrying", flush=True)
            time.sleep(5)

    if network_enabled:
        threading.Thread(
            target=public_probes, daemon=True, name="ingress-observer"
        ).start()
    server.serve_forever()
