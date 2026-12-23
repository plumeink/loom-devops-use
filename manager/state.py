"""PostgreSQL site journal. Each site owns a separate ordered document stream."""

import contextlib
import os
import time
import uuid
from pathlib import Path

import psycopg
from psycopg.pq import TransactionStatus

from sdk.contract import Refusal, compact, digest, loads, require


DATABASE_ENV = "LOOM_DEVOPS_DATABASE_URL"


class Store:
    def __init__(self, root, *, _url=None, _site=None, _import=None):
        self.path = Path(root).resolve()
        self._url = _url or os.getenv(DATABASE_ENV)
        require(self._url and self._url.strip(), "database_url_required")
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        marker = self.path / "site.id"
        if _import is not None:
            require(not marker.exists(), "site_already_initialized")
        elif not marker.exists():
            require(_site is None, "site_identity_changed")
            require(not (self.path / "manager.sqlite").exists(), "migration_required")
            require(not (self.path / "site.json").exists(), "site_identity_missing")
        self.db = psycopg.connect(
            self._url, autocommit=True, connect_timeout=5,
            application_name="loom-devops", options="-c lock_timeout=20000",
        )
        try:
            if _import is not None or not marker.exists():
                with self._host_guard():
                    if marker.exists():
                        require(_import is None, "site_already_initialized")
                    else:
                        require(_site is None, "site_identity_changed")
                        self._create(marker, _import)
            try:
                self.site_id = uuid.UUID(marker.read_text(encoding="ascii").strip())
            except (OSError, ValueError):
                raise Refusal("invalid_site_id") from None
            require(_site is None or _site == self.site_id, "site_identity_changed")
            require(self.db.execute(
                "SELECT 1 FROM loom_devops.sites WHERE id = %s", (self.site_id,)
            ).fetchone(), "site_not_registered")
        except BaseException:
            self.close()
            raise

    def _create(self, marker, records):
        # Publish this site's ID only after the complete journal has committed.
        site = uuid.uuid4()
        with self.db.transaction():
            self.db.execute("SELECT pg_advisory_xact_lock(173121, 0)")
            self.db.execute("CREATE SCHEMA IF NOT EXISTS loom_devops")
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS loom_devops.sites (
                    id uuid PRIMARY KEY, created_at timestamptz NOT NULL DEFAULT now()
                )
            """)
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS loom_devops.documents (
                    site_id uuid NOT NULL REFERENCES loom_devops.sites(id),
                    kind text NOT NULL, id text NOT NULL, data json NOT NULL,
                    seq bigint GENERATED ALWAYS AS IDENTITY,
                    PRIMARY KEY (site_id, kind, id)
                )
            """)
            self.db.execute("""
                CREATE INDEX IF NOT EXISTS journal_order
                ON loom_devops.documents (site_id, kind, seq DESC)
            """)
            self.db.execute("""
                CREATE INDEX IF NOT EXISTS pending_operations
                ON loom_devops.documents (site_id, seq)
                WHERE kind='operation' AND data->>'status' NOT IN ('succeeded','failed')
            """)
            self.db.execute("INSERT INTO loom_devops.sites(id) VALUES (%s)", (site,))
            if records is not None:
                with self.db.cursor() as cur:
                    cur.executemany(
                        "INSERT INTO loom_devops.documents(site_id,kind,id,data)"
                        " VALUES (%s,%s,%s,%s::json)",
                        ((site, kind, key, compact(value)) for kind, key, value in records),
                    )
        temp = marker.with_name(site.hex + ".tmp")
        try:
            temp.write_text(str(site) + "\n", encoding="ascii")
            try:
                os.link(temp, marker)
            except FileExistsError:
                require(records is None, "site_already_initialized")
        finally:
            temp.unlink(missing_ok=True)

    def reopen(self):
        return Store(self.path, _url=self._url, _site=self.site_id)

    def close(self):
        self.db.close()

    @property
    def in_transaction(self):
        return self.db.info.transaction_status == TransactionStatus.INTRANS

    def _lock_key(self, role):
        return (int(digest([str(self.site_id), role])[:16], 16) - 2**63,)

    @contextlib.contextmanager
    def atomic(self):
        # Take the lock in its own statement before reading plans or requests.
        with self.db.transaction():
            self.db.execute("SELECT pg_advisory_xact_lock(%s::bigint)", self._lock_key("writer"))
            yield

    def get(self, kind, key, must=True):
        row = self.db.execute(
            "SELECT data::text FROM loom_devops.documents WHERE site_id=%s AND kind=%s AND id=%s",
            (self.site_id, kind, key),
        ).fetchone()
        if not row:
            require(not must, "not_found")
            return None
        return loads(row[0])

    def all(self, kind):
        return {
            k: loads(v)
            for k, v in self.db.execute(
                "SELECT id,data::text FROM loom_devops.documents "
                "WHERE site_id=%s AND kind=%s ORDER BY seq DESC", (self.site_id, kind)
            )
        }

    def pending(self):
        # The worker polls every two seconds. Keep completed history off that path.
        return {
            k: loads(v)
            for k, v in self.db.execute(
                "SELECT id,data::text FROM loom_devops.documents WHERE site_id=%s "
                "AND kind='operation' AND data->>'status' NOT IN ('succeeded','failed') "
                "ORDER BY seq DESC", (self.site_id,)
            )
        }

    def put(self, kind, key, value):
        # An executor checkpoint must be durable before the next external action.
        with contextlib.nullcontext() if self.in_transaction else self.atomic():
            self.db.execute(
                "INSERT INTO loom_devops.documents (site_id,kind,id,data) VALUES (%s,%s,%s,%s::json) "
                "ON CONFLICT(site_id,kind,id) DO UPDATE SET data=excluded.data",
                (self.site_id, kind, key, compact(value)),
            )

    def base_site(self):
        site = loads((self.path / "site.json").read_text(encoding="utf-8-sig"))
        require(site.get("version") == 1, "invalid_site")
        return site

    def site(self):
        site = self.base_site()
        if site.get("github"):
            from manager.intake import materialize, _catalog
            return materialize(site, _catalog(self))
        return site

    @contextlib.contextmanager
    def leader(self):
        # Keep the local guard until in-flight host work returns, even if PG restarts.
        with self._host_guard():
            key = self._lock_key("executor")
            acquired = self.db.execute(
                "SELECT pg_try_advisory_lock(%s::bigint)", key
            ).fetchone()[0]
            require(acquired, "executor_busy")
            try:
                yield
            finally:
                if not self.db.closed:
                    self.db.execute("SELECT pg_advisory_unlock(%s::bigint)", key)

    @contextlib.contextmanager
    def _host_guard(self):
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
        if ref.get("bound", {}).get("network", {}).get("changed"):
            self.check("set_ingress", ref)
            require(ref.get("owner_approved") or self.has("approvals", "set_ingress"),
                    "approval_required")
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
        if k not in ("spec", "bound", "grant", "args", "token", "request", "network_tx")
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
