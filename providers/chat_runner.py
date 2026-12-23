"""OIC entry point packaged alongside the official Chat service and worker."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading

import server
import worker


class LocalChat(server.ThreadingHTTPServer):
    # On Windows SO_REUSEADDR can bind a second listener to an occupied port.
    allow_reuse_address = os.name != "nt"
    daemon_threads = False

    def run(self):
        try:
            self.serve_forever(poll_interval=0.05)
        finally:
            # The adapter may be blocked on stdin. Never leave it retrying
            # authenticated HTTP calls after an unexpected listener failure.
            if not self.stopping.is_set():
                os._exit(1)


def main():
    first = json.loads(sys.stdin.readline())
    worker.require(first["type"] == "start" and first["protocol"] == 1)
    config = first["config"]
    coverage = Path(config["db"])
    database = coverage.with_name("chat.sqlite")
    worker.require(coverage.resolve() != database.resolve())
    server.actor(config["actor"])
    adapter = worker.Adapter(config)
    token = adapter.token.read_text(encoding="ascii").strip()
    authorities = server.authorities(config["actor"]["issuer"], token, None)

    # Retain the worker's exclusive view lock for the whole HTTP lifetime.
    with closing(sqlite3.connect(f"{adapter.path}.{adapter.view}.owner", timeout=0)) as owner:
        owner.execute("BEGIN IMMEDIATE")
        # Bind our own socket before Adapter.run can announce ready or send
        # credentials. Only the adapter writes frames to OIC's stdout.
        with LocalChat(("127.0.0.1", adapter.port), server.Handler) as http:
            server.initialize(database)
            http.database = database
            http.authorities = authorities
            http.available = threading.Condition()
            http.stopping = threading.Event()
            listener = threading.Thread(target=http.run)
            listener.start()
            try:
                adapter.run()
            finally:
                adapter.end.set()
                http.stopping.set()
                with http.available:
                    http.available.notify_all()
                http.shutdown()
                listener.join()


if __name__ == "__main__":
    if os.name != "nt":
        os.umask(0o077)
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except (Exception, SystemExit):
        raise SystemExit("Loom Chat worker failed") from None
