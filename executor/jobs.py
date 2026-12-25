"""Single-writer host executor. Always write intent before changing a replica."""

from copy import deepcopy

import psycopg

from manager import routing
from manager.plan import recheck
from manager.releases import (
    merge_release_artifacts,
    selected_artifacts,
    selected_sequence,
)
from manager.state import Grant, now, public
from providers import runtime as rt
from sdk.contract import Refusal, digest, new, require


def save(db, op, step, **evidence):
    op["steps"].append(dict(at=now(), step=step, **evidence))
    db.put("operation", op["operation_id"], op)


def finish(db, op, status, **facts):
    op.update(status=status, finished=now(), **facts)
    if (status == "failed" and op["action"] == "publish"
            and op["plan_ref"].startswith("git-")):
        with db.atomic():
            save(db, op, status)
            from manager.intake import release_unused
            release_unused(db, op["deployment"])
    else:
        save(db, op, status)


def remember(db, op, dep):
    routing.record(db, op, dep)
    dep["revision"] += 1
    dep["observed_at"] = now()
    db.put("deployment", dep["deployment"], dep)
    finish(db, op, "succeeded", actual=dep.get("release_id"), health=dep["health"])


def run(db, op):
    site = db.site()
    key = op["operation_id"]
    a = op["action"]
    plan = db.get("plan", op["plan_ref"])
    grant = Grant(site, op["actor"])
    bound = plan["bound"]
    inputs = plan["args"]
    deployed = bound.get("deployed", {})
    ref = op.get("deployment")
    old = db.get("deployment", ref, False) if ref else None
    if old and old["state"] == "removed":
        old = None
    if op["status"] == "running":
        if op.get("touched") and a in ("publish", "deploy", "rollback"):
            require(plan["site_hash"] == digest(site), "outcome_unknown")
            return recover(db, site, op, old, deployed, "interrupted")
        if a == "set_ingress" and op.get("network_tx"):
            require(plan["site_hash"] == digest(site), "outcome_unknown")
            routing.restore(db, site, op)
            return finish(db, op, "failed", code="interrupted", recovery="restored")
        if a not in ("healthcheck", "build"):
            raise Refusal("outcome_unknown")
    if a != "healthcheck":
        recheck(db, site, grant, plan)
    else:
        grant.check(a, op)
        require(old and old["revision"] == deployed["revision"], "stale_plan")
    op["status"] = "running"
    save(db, op, "started")
    if a in ("remove_project", "save_project"):
        project = op["project"]
        if a == "remove_project":
            entry = dict(db.get("project", project), removed=True)
        else:
            entry = bound["record"]
        with db.atomic():
            db.put("project", project, entry)
            finish(db, op, "succeeded", revision=entry["revision"])
        return
    sequence = None
    if a in ("build", "publish"):
        candidate = deepcopy(bound["candidate"])
        sequence = (
            selected_sequence(candidate["spec"], inputs.get("components"))
            if a == "publish" and inputs.get("components") else None
        )
        save(db, op, "build", digest=candidate["digest"])
        if sequence:
            candidate["artifacts"] = rt.build(
                site, candidate, selected_artifacts(candidate["spec"], sequence)
            )
            candidate["artifacts"] = merge_release_artifacts(
                db.get("release", old["release_id"]), candidate, sequence
            )
        else:
            candidate["artifacts"] = rt.build(site, candidate)
        rid = "rel-" + digest(candidate)[:32]
        candidate.update(release_id=rid, created=now())
        op["release_id"] = rid
        with db.atomic():
            db.put("release", rid, candidate)
            save(db, op, "verified", release_id=rid)
            if a == "build":
                return finish(db, op, "succeeded")
            if site["sources"][candidate["source"]].get("approve_digest"):
                return finish(
                    db, op, "succeeded", deployed=False, next="preflight deploy"
                )
    if a in ("publish", "deploy", "rollback"):
        rid = op["release_id"]
        candidate = db.get("release", rid)
        rt.root_for(site, candidate)
        spec = candidate["spec"]
        slot = rt.config_for(
            site["environments"][op["environment"]], deployed["name"], candidate
        )
        policy = spec["document"].get("maintenance", {})
        rt.verify(slot, policy.get("before_update", []))
        if old and "compose" in spec:
            baseline = db.get("release", old["release_id"])
            require("compose" in baseline["spec"], "topology_changed")
        op["touched"] = []
        try:
            if not old:
                manage_bound(db, slot, op, deployed, candidate, "prepare")
            for name in sequence or spec["sequence"]:
                require(digest(db.site()) == plan["site_hash"], "authority_changed")
                op["touched"].append(name)
                save(db, op, "switching", unit=name)
                rt.action(
                    site, slot, deployed, candidate, name, "apply", key + ":" + name
                )
                save(db, op, "healthy", unit=name)
            rt.verify(
                slot, policy.get("verify", []) + deployed["policy"].get("checks", [])
            )
            deployed.update(state="running")
            routing.apply(db, site, op, bound, deployed, candidate)
        except psycopg.Error:
            # A checkpoint may have committed. Reconcile it on a fresh session
            # before performing any more host actions, including recovery.
            raise
        except Exception as exc:
            code = getattr(exc, "code", "provider_failed")
            if code == "outcome_unknown":
                raise
            routing.restore(db, site, op)
            if (
                deployed["policy"].get("on_failure", policy.get("on_failure", "pause"))
                == "rollback"
            ):
                return recover(db, site, op, old, deployed, code)
            finish(db, op, "waiting", code=code, recovery="paused")
            return
        if old and old["release_id"] != rid:
            deployed["previous"] = old["release_id"]
        deployed.update(
            release_id=rid,
            state="running",
            health="healthy",
            version=candidate["revision"],
        )
        deployed["versions"][rid] = deployed["bindings"]
        with db.atomic():
            remember(db, op, deployed)
        return
    release = db.get("release", old["release_id"])
    slot = rt.config_for(site["environments"][op["environment"]], old["name"], release)
    if a == "set_ingress":
        try:
            routing.apply(db, site, op, bound, old, release)
        except psycopg.Error:
            raise
        except Exception:
            routing.restore(db, site, op)
            raise
    elif a == "set_policy":
        old["policy"].update(inputs["changes"])
        old["policy_revision"] += 1
    elif a in ("healthcheck", "change_runtime", "undeploy"):
        intent = inputs.get("intent", "probe" if a == "healthcheck" else "undeploy")
        original = deepcopy(old)
        before = intent in ("stop", "undeploy") or (
            intent == "scale"
            and inputs["replicas"] < old.get("replicas", slot.get("max_replicas", 0))
        )
        if intent == "scale":
            old["replicas"] = inputs["replicas"]
        try:
            old["state"] = {"stop": "stopped", "undeploy": "removed"}.get(
                intent, "running"
            )
            if before:
                routing.apply(db, site, op, bound, old, release)
                if op.get("network_tx"):
                    op["network_tx"]["detached"] = True
            steps = release["spec"]["sequence"]
            for unit in reversed(steps) if intent in ("stop", "undeploy") else steps:
                save(db, op, intent, unit=unit)
                rt.action(site, slot, old, release, unit, intent, key + ":" + unit)
            if intent == "undeploy":
                manage_bound(db, slot, op, old, release, "release")
            if intent not in ("stop", "undeploy"):
                rt.verify(
                    slot,
                    release["spec"]["document"].get("maintenance", {}).get("verify", [])
                    + old["policy"].get("checks", []),
                )
            if intent == "probe" and old.get("ingress"):
                routing.observe(site, old)
            elif not before:
                routing.apply(db, site, op, bound, old, release)
        except Refusal as e:
            detached = op.get("network_tx", {}).get("detached")
            if not detached:
                routing.restore(db, site, op)
            old = original
            if detached:
                # Some members may already have stopped. Never point traffic
                # back to them until the operator has reconciled the operation.
                old.update(
                    ingress_status="unknown", public_checks=[], ingress_error=e.code
                )
                old.pop("ingress_retry_at", None)
                op["recovery"] = "kept_drained"
            old.update(health="unhealthy", observed_at=now())
            incident = inputs.get("incident") or new("incident")
            with db.atomic():
                db.put(
                    "incident",
                    incident,
                    dict(
                        incident=incident,
                        project=op["project"],
                        environment=op["environment"],
                        deployment=ref,
                        operation_id=key,
                        state="open",
                        code=e.code,
                        at=now(),
                    ),
                )
                db.put("deployment", ref, old)
                finish(
                    db,
                    op,
                    "failed" if a == "healthcheck" else "unknown",
                    incident=incident,
                    code=e.code,
                )
            return
        old["state"] = {"stop": "stopped", "undeploy": "removed"}.get(intent, "running")
        old["health"] = "healthy" if old["state"] == "running" else "inactive"
        if inputs.get("incident"):
            alert = db.get("incident", inputs["incident"])
            db.put(
                "incident",
                inputs["incident"],
                dict(alert, state="resolved", resolved_by=key),
            )
    elif a in ("backup", "restore"):
        store = db.path / "backups"
        store.mkdir(mode=0o700, exist_ok=True)
        if a == "backup" or inputs.get("destination") == "replace":
            bid = new("backup")
            record = rt.backup(site, slot, old, inputs["data"], store, bid)
            db.put(
                "backup",
                bid,
                dict(
                    record,
                    project=old["project"],
                    environment=old["environment"],
                    created=now(),
                ),
            )
            op["backup_id"] = bid
            save(db, op, "backup_verified", backup_id=bid)
        if a == "restore":
            rt.restore(
                slot,
                db.get("backup", inputs["backup_id"]),
                inputs["destination"],
                store,
                key,
            )
            op["restored_to"] = inputs["destination"]
    elif a == "prune":
        for rid in plan["effect"]["candidates"]:
            release = db.get("release", rid)
            keep = {
                i
                for k, r in db.all("release").items()
                if k != rid and not r.get("pruned")
                for i in r["artifacts"].values()
            }
            for name, img in release["artifacts"].items():
                if img in keep or not img.startswith("sha256:"):
                    continue
                # Remove only our own build tag. Never delete by image ID or touch volumes.
                tag = "loom-managed:" + digest([release["digest"], name])[:32]
                if rt.docker("images", "-q", tag) and rt.image_id(tag) == img:
                    rt.docker("image", "rm", tag)
            db.put("release", rid, dict(release, pruned=True))
            save(db, op, "pruned", release_id=rid)
    else:
        raise Refusal("invalid_action")
    with db.atomic():
        remember(db, op, old)
        if a == "undeploy" and site.get("github"):
            from manager.intake import release_unused
            release_unused(db, ref)


def manage_bound(db, slot, op, dep, candidate, verb):
    for k, item in dep["bindings"].items():
        if item["mode"] == "dedicated":
            save(db, op, verb + "_dependency", dependency=k)
            rt.adapter(
                slot["sandbox"],
                verb,
                dict(
                    operation=op["operation_id"] + ":" + verb + ":" + k,
                    deployment=dep["deployment"],
                    dependency=k,
                    retain=True,
                    template=candidate["spec"]["templates"][k],
                    artifacts=candidate["artifacts"],
                ),
            )


def recover(db, site, op, old, dep, code):
    desired = db.get("release", op["release_id"])
    prior = db.get("release", old["release_id"]) if old else desired
    slot = rt.config_for(site["environments"][dep["environment"]], dep["name"], prior)
    save(db, op, "recovering", code=code)
    routing.restore(db, site, op)
    try:
        for unit in reversed(op["touched"]):
            rt.action(
                site,
                slot,
                old or dep,
                prior,
                unit,
                "apply" if old else "undeploy",
                op["operation_id"] + ":recovery:" + unit,
            )
            save(db, op, "recovered", unit=unit)
        if not old:
            manage_bound(db, slot, op, dep, prior, "release")
        else:
            for unit in prior["spec"]["sequence"]:
                rt.action(
                    site,
                    slot,
                    old,
                    prior,
                    unit,
                    "stop" if old["state"] == "stopped" else "probe",
                    op["operation_id"] + ":verify:" + unit,
                )
            if old["state"] != "stopped":
                rt.verify(
                    slot,
                    prior["spec"]["document"].get("maintenance", {}).get("verify", [])
                    + old["policy"].get("checks", []),
                )
    except psycopg.Error:
        raise
    except Exception:
        finish(db, op, "unknown", code=code, recovery="verification_failed")
        return
    finish(
        db,
        op,
        "failed",
        code=code,
        recovery="restored" if old else "removed",
        actual=old and old["release_id"],
    )


def _closeable(op):
    return (
        op["status"] == "unknown"
        and op.get("recovery") == "verification_failed"
        and op.get("action") in ("publish", "deploy", "rollback")
    )


def _abandon_preview(op):
    return dict(
        state="ready",
        operation_id=op["operation_id"],
        plan_ref=op.get("plan_ref"),
        actor=op.get("actor"),
        fingerprint=digest(op),
        status=op["status"],
        recovery=op["recovery"],
        code=op.get("code"),
        action=op["action"],
        project=op.get("project"),
        environment=op.get("environment"),
        deployment=op.get("deployment"),
        release_id=op.get("release_id"),
        created=op["created"],
        finished=op.get("finished"),
        steps=len(op["steps"]),
    )


def abandon(db, operation_id, fingerprint=None):
    """Close one verification-failed unknown operation after exact confirmation.

    This is an operator-only alternative to recovery. It never touches the
    deployment or release records and never weakens package verification; the
    caller must first inspect the operation and then repeat its exact digest.
    """
    if fingerprint is None:
        with db.atomic():
            op = db.get("operation", operation_id)
            require(_closeable(op), "cannot_close")
            return _abandon_preview(op)
    with db.leader(), db.atomic():
        op = db.get("operation", operation_id)
        require(_closeable(op), "cannot_close")
        current = digest(op)
        require(fingerprint == current, "stale_plan")
        op["status"] = "failed"
        op["steps"].append(
            dict(
                at=now(),
                step="operator_abandoned",
                actor="@local",
                code=op.get("code"),
                recovery=op.get("recovery"),
                fingerprint=current,
            )
        )
        db.put("operation", operation_id, op)
        return dict(public(op), state="closed", fingerprint=current)


def drain(db):
    with db.leader():
        for op in reversed(db.pending().values()):
            if op["status"] not in ("queued", "running"):
                continue
            try:
                run(db, op)
            except psycopg.Error:
                raise
            except Exception as e:
                reason = getattr(e, "code", "executor_error")
                state = (
                    "unknown"
                    if reason == "outcome_unknown"
                    or (
                        op["status"] == "running"
                        and op["action"] not in ("build", "healthcheck")
                        and reason == "executor_error"
                    )
                    else "failed"
                )
                finish(db, op, state, code=reason)
