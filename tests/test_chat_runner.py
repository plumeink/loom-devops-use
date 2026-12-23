"""Run the packaged Chat entry point against the real sibling checkout."""

from contextlib import closing, contextmanager
import json
from pathlib import Path
import queue
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest


ROOT = Path(__file__).resolve().parents[1]
CHAT = ROOT.parent / "loom-chat"
LOCAL = "127.0.0.1"


def unused_port():
    with socket.socket() as sock:
        sock.bind((LOCAL, 0))
        return sock.getsockname()[1]


@unittest.skipUnless(CHAT.is_dir(), "requires adjacent loom-chat checkout")
class ChatRunner(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.app = root / "app"
        self.app.mkdir()
        for name in ("server.py", "chat.py", "schema.sql", "core_db.py", "oiapp/worker.py"):
            shutil.copyfile(CHAT / name, self.app / Path(name).name)
        shutil.copyfile(ROOT / "providers/chat_runner.py", self.app / "chat_runner.py")
        self.secret = secrets.token_hex(32)
        self.token = root / "chat.token"
        self.token.write_text(self.secret + "\n", encoding="ascii")
        self.db = root / "state" / "coverage.sqlite"
        self.config = dict(
            operator="consumer:chat:CHAT_READ",
            deployment="test",
            view_id="personal",
            actor=dict(issuer="chat.local", subject="alice"),
            port=unused_port(),
            db=str(self.db),
            token_file=str(self.token),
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
        ) as proc:
            try:
                config = dict(self.config, **changes)
                self.send(proc, dict(type="start", protocol=1, config=config))
                yield proc
            finally:
                if proc.poll() is None:
                    proc.kill()

    def ready(self, proc):
        output = queue.Queue()
        threading.Thread(target=lambda: output.put(proc.stdout.readline()), daemon=True).start()
        line = output.get(timeout=5)
        self.assertNotIn(self.secret, line)
        reply = json.loads(line)
        self.assertEqual((reply["type"], reply["protocol"]), ("ready", 1))
        self.assertEqual(len(reply["handlers"]), 11)

    def finish(self, proc, success=True):
        code = proc.wait(timeout=5)
        out, err = proc.stdout.read(), proc.stderr.read()
        self.assertNotIn(self.secret, out + err)
        self.assertNotIn(str(self.token), out + err)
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
        with closing(sqlite3.connect(self.db)) as coverage:
            self.assertIsNotNone(coverage.execute("SELECT view FROM coverage WHERE scope=''").fetchone())
        with closing(sqlite3.connect(self.db.with_name("chat.sqlite"))) as db:
            self.assertEqual(db.execute("SELECT title FROM scopes").fetchall(), [("协作",)])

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
        self.token.write_text(self.secret + " invalid", encoding="ascii")
        with self.start() as proc:
            self.finish(proc, success=False)
        self.assertFalse(self.db.with_name("chat.sqlite").exists())
