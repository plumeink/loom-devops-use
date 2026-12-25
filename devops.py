"""Local operator entry point. This directory is private to the site owner."""

import argparse
import json
import os
import sys
from pathlib import Path

import psycopg

from executor.jobs import abandon, drain, recover
from manager.api import call
from manager.state import Store
from sdk.contract import Refusal, compact, loads, require
from sdk.manifest import snapshot


def main():
    if os.name != "nt":
        os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path)
    parser.add_argument(
        "command",
        choices=[
            "init",
            "init-gateway",
            "import-sqlite",
            "pin",
            "call",
            "serve",
            "drain",
            "recover",
            "abandon",
            "approve",
            "provenance",
            "iteration",
            "supervise",
            "artifacts",
        ],
    )
    parser.add_argument("args", nargs="*")
    parser.add_argument("--port", type=int, default=8850)
    parser.add_argument("--wait", action="store_true")
    parser.add_argument("--verify-github", action="store_true")
    o = parser.parse_args()
    if o.command == "pin":
        print(snapshot(Path(o.args[0]).resolve()))
        return
    state = o.state if o.state is not None else Path.home() / ".loom-devops"
    if o.command == "import-sqlite":
        from manager.import_sqlite import import_journal

        require(not o.args, "unexpected_arguments")
        print(compact(import_journal(state)))
        return
    db = Store(state)
    try:
        run(db, o)
    finally:
        db.close()


def run(db, o):
    if o.command == "supervise":
        from manager.supervision import tick

        require(not o.args, "unexpected_arguments")
        observations = tick(db)
        print(compact(observations))
        if any(item["phase"] == "paused" for item in observations):
            sys.exit(1)
        return
    if o.command == "iteration":
        from manager.iteration import command

        if o.args[:1] == ["record-device"]:
            require(len(o.args) == 4 and o.args[-1] == "-", "use_measurement_stdin")
            o.args[-1] = sys.stdin.buffer.read(65537)
        print(compact(command(db, o.args)))
        return
    if o.command == "artifacts":
        from providers.distribution import artifact_server

        with artifact_server(db.path, o.port) as server:
            server.serve_forever()
        return
    if o.command == "init":
        with (db.path / "site.json").open("x", encoding="utf8") as f:
            json.dump(
                dict(version=1, sources={}, environments={}, grants={}), f, indent=2
            )
        return
    if o.command == "init-gateway":
        from providers import gateway

        require(not o.args, "unexpected_arguments")
        cfg = db.site()["network"]["gateway"]
        directory = Path(cfg["directory"])
        require(
            directory.is_absolute() and not directory.is_symlink(),
            "invalid_gateway_directory",
        )
        with db.leader(), db.atomic():
            require(
                not db.pending()
                and not db.get("gateway", "site", False)
                and not any(d.get("ingress") for d in db.all("deployment").values()),
                "gateway_already_managed",
            )
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            config = directory / "nginx.conf"
            require(
                not config.exists() and not config.is_symlink(),
                "gateway_already_exists",
            )
            content = gateway.render([], cfg).encode()
            with config.open("xb") as output:
                output.write(content)
            print(compact({"configured": True, "digest": gateway.current_hash(cfg)}))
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
    if o.command == "abandon":
        require(
            1 <= len(o.args) <= 2,
            "usage: abandon <operation_id> [fingerprint]",
        )
        print(
            compact(
                abandon(
                    db,
                    o.args[0],
                    o.args[1] if len(o.args) == 2 else None,
                )
            )
        )
        return
    if o.command == "provenance":
        from manager.provenance import annotate

        require(len(o.args) == 2, "usage: provenance <project> <records.json|->")
        records = loads(
            sys.stdin.read()
            if o.args[1] == "-"
            else Path(o.args[1]).read_text(encoding="utf8")
        )
        with db.leader(), db.atomic():
            result = annotate(db, o.args[0], records, verify=o.verify_github)
        print(compact(result))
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
    except psycopg.Error:
        print(compact(dict(error="database_unavailable")))
        sys.exit(1)
    except Refusal as e:
        print(compact(dict(error=e.code, **e.details)))
        sys.exit(1)
