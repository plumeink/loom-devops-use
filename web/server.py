"""Loopback management API. OIC and operators use separate scoped site grants."""

import threading
import time
from contextlib import closing, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psycopg

from executor.jobs import drain
from manager import catalog, catalog_launch, intake, routing
from manager.api import call
from manager.maintenance import tick
from manager.state import Grant
from manager.supervision import tick as supervise
from sdk.contract import Refusal, compact, fields, loads, require
from web import sessions
from web.page import render


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send_result(self, status, data, mime="application/json", *, cookie=None):
        body = data if isinstance(data, bytes) else compact(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        # Navigation or a tab close can cancel in-flight status reads.
        with suppress(ConnectionError):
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
            linked_status = req["action"] == "official_status"
            if not self.server.connections.acquire(blocking=False):
                return self.send_result(503, dict(error="manager_busy"))
            try:
                with closing(self.server.reopen()) as db:
                    site = db.base_site()
                    if req["action"] in sessions.ACTIONS:
                        result, cookie = sessions.handle(
                            db, site, self.headers, req["action"], req["input"])
                        return self.send_result(200, result, cookie=cookie)
                    actor = sessions.authenticate(db, site, self.headers)
                    if req["action"] in intake.ACTIONS:
                        result = intake.call(db, actor, req["action"], req["input"])
                    elif req["action"] in catalog_launch.ACTIONS:
                        result = catalog_launch.call(db, actor, req["action"], req["input"])
                    elif not linked_status:
                        result = call(
                            db, actor, req["action"], req["input"], req.get("request_id")
                        )
            finally:
                self.server.connections.release()
            if linked_status:
                # Host probes must not hold a database slot or wake the executor.
                if not self.server.probes.acquire(blocking=False):
                    return self.send_result(503, dict(error="manager_busy"))
                try:
                    result = catalog.official_status(site, Grant(site, actor), req["input"])
                finally:
                    self.server.probes.release()
            else:
                self.server.signal.set()
            self.send_result(200, result)
        except Refusal as e:
            self.send_result(
                {"denied": 403, "login_required": 401}.get(e.code, 409), dict(error=e.code, **e.details)
            )
        except (OSError, TypeError, ValueError, KeyError, RecursionError):
            self.send_result(400, dict(error="invalid_request_or_config"))
        except psycopg.Error:
            self.send_result(503, dict(error="database_unavailable"))


def server_at(db, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.reopen = db.reopen
    server.connections = threading.BoundedSemaphore(4)
    server.probes = threading.BoundedSemaphore(4)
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
