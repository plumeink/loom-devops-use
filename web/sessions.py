"""Revocable, site-local browser logins. API clients still authenticate by Bearer."""

import hashlib
import hmac
import os
import re
import secrets

from manager.state import DATABASE_ENV, Grant, now
from sdk.contract import compact, fields, require

ACTIONS = ("browser_login", "browser_resume", "browser_logout")
KIND = "browser_session"
COOKIE = "__Host-loom_devops"
PERSISTENT = 30 * 24 * 3600
TEMPORARY = 12 * 3600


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


def origin(headers):
    """Only same-origin web requests may create, use or revoke a login."""
    host = headers.get("Host", "").lower()
    source = headers.get("Origin", "")
    local = re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]+)?", host)
    require(host and (source == "https://" + host or (local and source == "http://" + host))
            and headers.get("Sec-Fetch-Site", "same-origin") == "same-origin"
            and headers.get("X-Loom-Console"), "denied")
    return source


def cookie(value, max_age=None):
    header = f"{COOKIE}={value}; Path=/; Secure; HttpOnly; SameSite=Strict"
    return header if max_age is None else header + f"; Max-Age={max_age}"


def _key(headers):
    values = [
        part.strip().partition("=")[2]
        for part in headers.get("Cookie", "").split(";")
        if part.strip().partition("=")[0] == COOKIE
    ]
    if len(values) == 1 and re.fullmatch("[0-9a-f]{64}", values[0]):
        return hashlib.sha256(values[0].encode()).hexdigest()


def _proof(site, key, record):
    # Bind the row to the current credential. Store neither the credential nor
    # the cookie in the journal. Permission checks use live grants on every call.
    name = site["grants"][record["actor"]].get("token_env", "")
    require(name.upper() != DATABASE_ENV, "invalid_token_env")
    data = compact([key, record["actor"], name, record["origin"],
                    record["ref"], record["expires_at"]])
    return hmac.new(os.environ[name].encode(), data.encode(), hashlib.sha256).hexdigest()


def _current(db, site, headers):
    source = origin(headers)
    key = _key(headers)
    record = db.get(KIND, key, False) if key else None
    if not record or record["origin"] != source:
        return
    grant = site.get("grants", {}).get(record["actor"], {})
    name = grant.get("token_env", "")
    if (record["expires_at"] > now() and name and name.upper() != DATABASE_ENV
            and len(os.getenv(name, "")) >= 24
            and Grant(site, record["actor"]).has("actions", "discover")
            and hmac.compare_digest(record["proof"], _proof(site, key, record))):
        return record
    _discard(db, key)


def _discard(db, key):
    if key:
        db.db.execute("DELETE FROM loom_devops.documents WHERE site_id=%s AND kind=%s AND id=%s",
                      (db.site_id, KIND, key))


def authenticate(db, site, headers):
    bearer = headers.get("Authorization", "")
    if bearer:
        require(not headers.get("X-Loom-Console"), "denied")
        return get_actor(site, bearer)
    require(headers.get("X-Loom-Console"), "denied")
    current = _current(db, site, headers)
    # A stale tab must not execute a prepared action as a different operator.
    require(current and headers["X-Loom-Console"] == current["ref"], "login_required")
    return current["actor"]


def handle(db, site, headers, action, args):
    source = origin(headers)
    if action == "browser_login":
        fields(args, "remember")
        require(isinstance(args["remember"], bool))
        actor = get_actor(site, headers.get("Authorization", ""))
        Grant(site, actor).check("discover", {})
        lifetime = PERSISTENT if args["remember"] else TEMPORARY
        value = secrets.token_hex(32)
        key = hashlib.sha256(value.encode()).hexdigest()
        record = dict(actor=actor, origin=source, ref=secrets.token_hex(16),
                      expires_at=now() + lifetime * 1000)
        record["proof"] = _proof(site, key, record)
        with db.atomic():
            _discard(db, _key(headers))
            db.db.execute(
                "DELETE FROM loom_devops.documents WHERE site_id=%s AND kind=%s "
                "AND (data->>'expires_at')::bigint <= %s", (db.site_id, KIND, now()))
            db.put(KIND, key, record)
        setting = cookie(value, lifetime if args["remember"] else None)
    else:
        fields(args)
        record = _current(db, site, headers)
        if action == "browser_logout":
            require(not record or headers["X-Loom-Console"] == record["ref"], "login_required")
            _discard(db, _key(headers))
            return dict(authenticated=False), cookie("", 0)
        if not record:
            return dict(authenticated=False), None
        setting = None
    return dict(authenticated=True, ref=record["ref"], expires_at=record["expires_at"]), setting
