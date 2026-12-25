"""Private service bindings for one disposable Chat database and Redis stream."""

from contextlib import contextmanager
import os
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
from psycopg import sql


@contextmanager
def temporary_database():
    admin = os.environ["LOOM_TEST_DATABASE_URL"]
    name = "chat_devops_" + uuid4().hex
    url = urlsplit(admin)._replace(path="/" + name).geturl()
    if psycopg.conninfo.conninfo_to_dict(url)["dbname"] != name:
        raise ValueError("Expected a test PostgreSQL URL with the database in the path")
    with psycopg.connect(admin, autocommit=True) as db:
        db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            yield url
        finally:
            db.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@contextmanager
def chat_services(root):
    from redis import Redis

    redis_url = os.environ["LOOM_REDIS_URL"]
    stream = "loom:" + uuid4().hex + ":events"
    with temporary_database() as url, Redis.from_url(redis_url) as redis:
        cfg = dict(redis_stream=stream)
        for key, value in (("database_url_file", url), ("redis_url_file", redis_url)):
            path = root / key
            path.touch(mode=0o600, exist_ok=False)
            path.write_text(value + "\n", encoding="utf-8")
            cfg[key] = str(path)
        try:
            yield cfg, url, redis
        finally:
            redis.delete(stream)
