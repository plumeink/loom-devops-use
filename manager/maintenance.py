"""Periodic work follows the same ACL and plan checks as interactive requests."""

from datetime import datetime, timezone

from executor.jobs import drain
from manager.api import call
from manager.plan import active
from manager.state import Grant, now
from sdk.contract import Refusal, digest, require


def submit(db, actor, action, **params):
    pre = call(db, actor, "preflight", dict(action=action, input=params))
    require(
        pre["state"] == "ready" and pre["approval"] == "approved",
        pre.get("code", "maintenance_denied"),
    )
    return call(db, actor, action, dict(plan_ref=pre["plan_ref"], confirm=True))


def observe(db, dep, cfg):
    actor = cfg["actor"]
    require(not actor.startswith("@"), "invalid_grant")
    ref = dep["deployment"]
    site = db.site()
    Grant(site, actor).check("healthcheck", dep)
    interval = max(10, int(cfg["seconds"]))
    slot = now() // (1000 * interval)
    with db.atomic():
        watch = db.get("monitor", ref, False) or {}
        if watch.get("revision") != dep["release_id"]:
            watch = dict(
                revision=dep["release_id"],
                failures=0,
                quarantine=watch.get("quarantine", []),
            )
        if watch.get("slot", -1) >= slot or watch.get("paused"):
            return
        watch["slot"] = slot
        db.put("monitor", ref, watch)
    args = dict(deployment=ref)
    if watch.get("incident"):
        args["incident"] = watch["incident"]
    op = call(db, actor, "healthcheck", args, "watch:" + digest([ref, slot]))
    drain(db)
    result = call(db, actor, "get_operation", dict(operation_id=op["operation_id"]))
    current = db.get("deployment", ref)
    if current["release_id"] != dep["release_id"] or current["state"] != "running":
        return
    if result["status"] == "failed":
        watch.update(failures=watch["failures"] + 1, incident=result.get("incident"))
        db.put("monitor", ref, watch)
        if watch["failures"] >= max(2, int(cfg.get("threshold", 2))):
            if (
                dep["policy"].get("on_failure") == "rollback"
                and cfg.get("rollback")
                and dep.get("previous")
            ):
                watch["paused"] = True
                watch["quarantine"].append(dep["version"])
                db.put("monitor", ref, watch)
                previous = db.get("release", dep["previous"])
                require(previous["revision"] not in watch["quarantine"], "quarantined")
                recovery = submit(
                    db, actor, "rollback", deployment=ref, release_id=dep["previous"]
                )
                incident = db.get("incident", watch["incident"])
                db.put(
                    "incident",
                    watch["incident"],
                    dict(incident, recovery_operation=recovery["operation_id"]),
                )
                drain(db)
                if (
                    db.get("operation", recovery["operation_id"])["status"]
                    == "succeeded"
                ):
                    db.put(
                        "incident",
                        watch["incident"],
                        dict(
                            incident,
                            state="resolved",
                            resolved_by=recovery["operation_id"],
                        ),
                    )
        return
    if result["status"] != "succeeded":
        return
    watch.update(failures=0, incident=None)
    db.put("monitor", ref, watch)
    policy = current["policy"]
    auto_update = policy.get("auto_update")
    if not isinstance(auto_update, list) or not auto_update or not cfg.get("update"):
        return
    window = site.get("windows", {}).get(policy.get("window"), [])
    if datetime.now(timezone.utc).hour not in window:
        return
    update = call(db, actor, "check_updates", dict(deployment=ref))
    revision = update["candidate"]
    if "project" in auto_update:
        if not update.get("change"):
            return
        components = None
    else:
        rows = update.get("components") if isinstance(update.get("components"), list) else []
        eligible = [
            row["component"] for row in rows
            if isinstance(row, dict) and row.get("component") in auto_update
            and row.get("change") and row.get("stable")
        ]
        if not eligible:
            return
        components = eligible
    if revision not in watch["quarantine"]:
        params = dict(deployment=ref, revision=revision)
        if components is not None:
            params["components"] = components
        job = submit(db, actor, "publish", **params)
        drain(db)
        if db.get("operation", job["operation_id"])["status"] != "succeeded":
            watch["quarantine"].append(revision)
            db.put("monitor", ref, watch)


def tick(db):
    site = db.site()
    for ref, dep in active(db).items():
        cfg = (
            site["environments"]
            .get(dep["environment"], {})
            .get("slots", {})
            .get(dep["name"], {})
            .get("monitor")
        )
        if cfg and dep["state"] == "running":
            try:
                observe(db, dep, cfg)
            except (Refusal, KeyError, ValueError, TypeError) as e:
                db.put(
                    "monitor_error",
                    ref,
                    dict(at=now(), code=getattr(e, "code", "invalid_monitor")),
                )
