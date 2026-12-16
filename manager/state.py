"""Single site journal. Command acceptance and plan ownership change atomically."""

import contextlib
import sqlite3
import time
from pathlib import Path

from sdk.contract import Refusal, compact, digest, loads, require


class Store:
    def __init__(self, root):
        self.path = Path(root).resolve()
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = sqlite3.connect(
            str(self.path / "manager.sqlite"), timeout=20, isolation_level=None
        )
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS docs (kind TEXT,id TEXT,data TEXT,PRIMARY KEY(kind,id))"
        )

    @contextlib.contextmanager
    def atomic(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def get(self, kind, key, must=True):
        row = self.db.execute(
            "SELECT data FROM docs WHERE kind=? AND id=?", (kind, key)
        ).fetchone()
        if not row:
            require(not must, "not_found")
            return None
        return loads(row[0])

    def all(self, kind):
        return {
            k: loads(v)
            for k, v in self.db.execute(
                "SELECT id,data FROM docs WHERE kind=? ORDER BY rowid DESC", (kind,)
            )
        }

    def put(self, kind, key, value):
        self.db.execute(
            "INSERT INTO docs VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data",
            (kind, key, compact(value)),
        )

    def site(self):
        site = loads((self.path / "site.json").read_text(encoding="utf-8-sig"))
        require(site.get("version") == 1, "invalid_site")
        return site

    @contextlib.contextmanager
    def leader(self):
        # File handle is released by the kernel on a manager crash.
        with (self.path / "executor.lock").open("a+b") as lock:
            try:
                try:
                    import fcntl
                except ImportError:
                    import msvcrt

                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Refusal("executor_busy") from None
            yield


def now():
    return int(time.time() * 1000)


class Grant:
    def __init__(self, site, actor):
        self.actor = actor
        self.local = actor == "@local"
        self.data = site.get("grants", {}).get(actor)
        require(self.local or self.data, "denied")

    def has(self, category, value):
        if self.local:
            return True
        allowed = self.data.get(category, [])
        return "*" in allowed or value in allowed

    def sees(self, ref):
        return all(
            self.has("data" if k == "data" else k + "s", ref[k])
            for k in ("project", "environment", "deployment", "data")
            if ref.get(k)
        )

    def check(self, action, ref):
        require(self.has("actions", action) and self.sees(ref), "denied")

    def approved(self, action, ref):
        self.check(action, ref)
        if action == "publish":
            self.check("build", ref)
            self.check("deploy", ref)
        require(
            ref.get("owner_approved") or self.has("approvals", action),
            "approval_required",
        )
        if action == "change_runtime":
            require(self.has("intents", ref["intent"]), "denied")
        if action == "restore" and ref["destination"] == "replace":
            require(self.has("approvals", "replace"), "approval_required")


def public(value):
    return {
        k: v
        for k, v in value.items()
        if k not in ("spec", "bound", "grant", "args", "token", "request")
    }


def page(items, actor, query):
    offset = 0
    scope = digest([actor, {k: v for k, v in query.items() if k != "cursor"}, items])
    if "cursor" in query:
        n, sep, hash_value = query["cursor"].partition(".")
        require(
            sep and n.isdigit() and digest([n, scope]) == hash_value, "stale_cursor"
        )
        offset = int(n)
    size = min(50, query.get("limit", 10))
    result = dict(items=items[offset : offset + size])
    if offset + size < len(items):
        n = str(offset + size)
        result["cursor"] = n + "." + digest([n, scope])
    return result
