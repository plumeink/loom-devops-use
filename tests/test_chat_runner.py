"""Run the packaged Chat entry point against the real sibling checkout."""

from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import queue
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

import psycopg

from providers import official_apps, runtime
from tests.chat_fixture import chat_services


ROOT = Path(__file__).resolve().parents[1]
CHAT = Path(os.environ.get("LOOM_CHAT_SRC", ROOT.parent / "loom-chat")).resolve()
LOCAL = "127.0.0.1"


def unused_port():
    with socket.socket() as sock:
        sock.bind((LOCAL, 0))
        return sock.getsockname()[1]


@unittest.skipUnless(CHAT.is_dir(), "requires adjacent loom-chat checkout")
@unittest.skipUnless(os.getenv("LOOM_TEST_DATABASE_URL") and os.getenv("LOOM_REDIS_URL"),
                     "requires disposable PostgreSQL and Redis")
class ChatRunner(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        root = Path(resources.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.app = root / "app"
        official_apps._package("chat", CHAT, self.app)
        binding, self.db, self.redis = resources.enter_context(chat_services(root))
        self.secret = secrets.token_hex(32)
        self.token = root / "chat.token"
        self.token.write_text(self.secret + "\n", encoding="ascii")
        self.config = dict(
            operator="consumer:chat:CHAT_READ",
            deployment="test",
            view_id="personal",
            actor=dict(issuer="chat.local", subject="alice"),
            port=unused_port(),
            token_file=str(self.token),
            **binding,
        )

    @staticmethod
    def send(proc, packet):
        proc.stdin.write(json.dumps(packet, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    @contextmanager
    def start(self, **changes):
        with subprocess.Popen(
            [sys.executable, "-B", "chat_runner.py"],
            cwd=self.app,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            env={k: v for k, v in os.environ.items() if not k.startswith("LOOM_")},
        ) as proc:
            try:
                config = dict(self.config, **changes)
                self.send(proc, dict(type="start", protocol=1, config=config))
                yield proc
            finally:
                if proc.poll() is None:
                    proc.kill()

    def packet(self, proc):
        output = queue.Queue()
        threading.Thread(target=lambda: output.put(proc.stdout.readline()), daemon=True).start()
        line = output.get(timeout=5)
        self.assertNotIn(self.secret, line)
        return json.loads(line)

    def ready(self, proc):
        reply = self.packet(proc)
        self.assertEqual((reply["type"], reply["protocol"]), ("ready", 1))
        self.assertEqual(len(reply["handlers"]), 11)
        runtime.probe(f"http://{LOCAL}:{self.config['port']}/health", wait=5)

    def finish(self, proc, success=True):
        code = proc.wait(timeout=5)
        out, err = proc.stdout.read(), proc.stderr.read()
        for sensitive in (self.secret, str(self.token), self.db, os.environ["LOOM_REDIS_URL"],
                          self.config["database_url_file"], self.config["redis_url_file"]):
            self.assertNotIn(sensitive, out + err)
        self.assertEqual(code == 0, success, err)
        if not success:
            self.assertEqual(out, "")
        return [json.loads(line) for line in out.splitlines()]

    def test_actions_storage_and_shutdown_with_open_stdin(self):
        with self.start() as proc:
            self.ready(proc)
            for caller in ("other", self.config["operator"]):
                self.send(proc, dict(
                    type="invoke", call_id=caller, handler="create_group",
                    input=dict(title="协作"), context=dict(access_identity=caller),
                ))
            self.send(proc, dict(type="shutdown"))
            denied, created = self.finish(proc)
            self.assertEqual(denied["error"]["code"], "CHAT_UNAVAILABLE")
            self.assertEqual(created["result"]["members"][0]["actor"], self.config["actor"])
        with psycopg.connect(self.db) as db:
            self.assertIsNotNone(db.execute("SELECT view FROM coverage WHERE scope=''").fetchone())
            self.assertEqual(db.execute("SELECT title FROM scopes").fetchall(), [("协作",)])

    def test_shared_stream_only_receives_committed_event_id(self):
        stream = self.config["redis_stream"]
        with self.start() as proc:
            self.ready(proc)
            context = dict(access_identity=self.config["operator"])
            self.send(proc, dict(type="invoke", handler="create_group", call_id="create",
                                 context=context, input=dict(title="协作")))
            scope = self.packet(proc)["result"]["scope_id"]
            self.send(proc, dict(type="invoke", handler="send_message", call_id="send", context=context,
                                 input=dict(scope_id=scope, content=dict(text="private"))))
            reply = self.packet(proc)
            if reply["type"] == "publish":
                reply = self.packet(proc)
            self.assertEqual(reply["type"], "result")
            rows = self.redis.xread({stream: "0-0"}, block=5000, count=1)
            with psycopg.connect(self.db) as db:
                event, = db.execute("SELECT id FROM core_events WHERE ns='chat'").fetchall()
            self.assertEqual(rows[0][1][0][1], {b"event_id": event[0].encode()})
            self.send(proc, dict(type="shutdown"))
            self.finish(proc)

    def test_occupied_port_gets_no_connection(self):
        with socket.socket() as other:
            other.bind((LOCAL, self.config["port"]))
            other.listen()
            with self.start() as proc:
                self.finish(proc, success=False)
            other.setblocking(False)
            with self.assertRaises(BlockingIOError):
                other.accept()

    def test_view_lock_and_release_on_eof_or_crash(self):
        for crash in (False, True):
            with self.start() as proc:
                self.ready(proc)
                with self.start(port=unused_port()) as duplicate:
                    self.finish(duplicate, success=False)
                if crash:
                    proc.kill()
                else:
                    proc.stdin.close()
                self.finish(proc, success=not crash)
            with socket.socket() as probe:
                if sys.platform != "win32":
                    probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                probe.bind((LOCAL, self.config["port"]))

    def test_invalid_credentials_do_not_announce_ready_or_log_input(self):
        for key in ("database_url_file", "redis_url_file"):
            with self.start(**{key: "relative"}) as proc:
                self.finish(proc, success=False)
            path = Path(self.config[key])
            original = path.read_text()
            path.write_text("invalid " + self.secret)
            with self.start() as proc:
                self.finish(proc, success=False)
            path.write_text(original)
        self.token.write_text(self.secret + " invalid", encoding="ascii")
        with self.start() as proc:
            self.finish(proc, success=False)
        with psycopg.connect(self.db) as db:
            self.assertIsNone(db.execute("SELECT to_regclass('scopes')").fetchone()[0])
