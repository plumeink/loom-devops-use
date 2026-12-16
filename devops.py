"""Local operator entry point. This directory is private to the site owner."""

import argparse
import json
import os
import sys
from pathlib import Path

from executor.jobs import drain, recover
from manager.api import call
from manager.state import Store
from sdk.contract import Refusal, compact, loads, require
from sdk.manifest import snapshot


def main():
    if os.name != "nt":
        os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, default=Path.home() / ".loom-devops")
    parser.add_argument(
        "command",
        choices=["init", "pin", "call", "serve", "drain", "recover", "approve"],
    )
    parser.add_argument("args", nargs="*")
    parser.add_argument("--port", type=int, default=8850)
    parser.add_argument("--wait", action="store_true")
    o = parser.parse_args()
    if o.command == "pin":
        print(snapshot(Path(o.args[0]).resolve()))
        return
    db = Store(o.state)
    if o.command == "init":
        with (db.path / "site.json").open("x", encoding="utf8") as f:
            json.dump(
                dict(version=1, sources={}, environments={}, grants={}), f, indent=2
            )
        return
    if o.command == "serve":
        from web.server import serve

        serve(db, o.port)
        return
    if o.command == "drain":
        drain(db)
        return
    if o.command == "recover":
        with db.leader():
            job = db.get("operation", o.args[0])
            plan = db.get("plan", job["plan_ref"])
            from sdk.contract import digest

            require(
                job["status"] in ("unknown", "waiting", "running")
                and "touched" in job
                and job["action"] in ("publish", "deploy", "rollback")
                and plan["site_hash"] == digest(db.site()),
                "cannot_recover",
            )
            old = db.get("deployment", job["deployment"], False)
            if old and old["state"] == "removed":
                old = None
            recover(
                db, db.site(), job, old, plan["bound"]["deployed"], "manual_recovery"
            )
            print(compact(job))
        return
    if o.command == "approve":
        with db.atomic():
            plan = db.get("plan", o.args[0])
            require(
                not plan.get("operation_id")
                and plan["effect"]["fingerprint"] == o.args[1],
                "stale_plan",
            )
            plan["owner_approved"] = True
            db.put("plan", plan["plan_ref"], plan)
        return
    args = loads(
        o.args[1] if len(o.args) > 1 and o.args[1] != "-" else sys.stdin.read()
    )
    result = call(db, "@local", o.args[0], args)
    if o.wait and result.get("status") == "queued":
        drain(db)
        result = call(
            db, "@local", "get_operation", dict(operation_id=result["operation_id"])
        )
    print(compact(result))
    if result.get("state") == "blocked" or result.get("status") in (
        "unknown",
        "failed",
        "waiting",
    ):
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except Refusal as e:
        print(compact(dict(error=e.code, **e.details)))
        sys.exit(1)
