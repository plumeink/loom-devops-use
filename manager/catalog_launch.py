"""Launch an approved site source through the normal publish journal."""

from manager.api import accept
from manager.catalog import official_id
from manager.plan import active, deployment_ref, proposal
from manager.state import Grant, now
from sdk.contract import check, fields, label, new, require


ACTIONS = ("preview_official", "publish_official")


def _registration(db, site, grant, target, service, source):
    """Check the exact catalog choice and prepare any first-time registration."""
    project, env = target["project"], target["environment"]
    scope = dict(target, deployment=deployment_ref(env, target["name"]))
    for action in ("discover", "status", "preflight", "get_operation"):
        grant.check(action, scope)
    grant.approved("publish", scope)
    item = site["sources"].get(source)
    require(
        grant.has("sources", source)
        and item
        and item.get("project") == project
        and official_id(item) == service,
        "source_denied",
    )
    require(item.get("current") == target["revision"], "stale_plan")
    # A digest-gated publish can only build a release, not start this service.
    require(not item.get("approve_digest"), "approval_required")
    require(
        not any(
            dep["environment"] == env and dep["project"] == project
            for dep in active(db).values()
        ),
        "deployment_exists",
    )
    model = db.get("project", project, False)
    if model and not model.get("removed"):
        require(model["source"] == source, "project_conflict")
        return None
    create = dict(mode="create", project=project, source=source)
    grant.approved("save_project", create)
    return proposal(db, site, grant, "save_project", create)["bound"]["record"]


def preview(db, actor, args):
    fields(args, "service project source revision environment name")
    service, source = label(args["service"]), label(args["source"])
    target = {k: args[k] for k in ("project", "revision", "environment", "name")}
    check("publish", target, preflight=True)
    with db.atomic():
        site = db.site()
        grant = Grant(site, actor)
        record = _registration(db, site, grant, target, service, source)
        plan = proposal(db, site, grant, "publish", target, project_record=record)
        grant.approved("publish", plan)
        official = dict(service=service, source=source, registration=record is not None)
        ref, expires = new("official"), now() + 300000
        # Keep get_operation(plan_ref) usable before acceptance. A regular publish
        # must not be able to consume this draft without the registration checks.
        plan.update(action="publish_official", official=official, plan_ref=ref, expires_at=expires)
        db.put("plan", ref, plan)
        return dict(
            state="ready", approval="approved", plan_ref=ref, expires_at=expires,
            expires_in_seconds=300, revision=target["revision"], **official, **plan["effect"]
        )


def publish(db, actor, args):
    check("publish", args)
    ref = args["plan_ref"]
    with db.atomic():
        site = db.site()
        grant = Grant(site, actor)
        plan = db.get("plan", ref)
        require(plan["actor"] == actor and plan.get("official"), "denied")
        grant.check("get_operation", plan)
        if not plan.get("operation_id"):
            require(plan["action"] == "publish_official", "denied")
            require(plan["expires_at"] >= now(), "plan_expired")
            choice = plan["official"]
            record = _registration(
                db, site, grant, plan["args"], choice["service"], choice["source"]
            )
            require(choice["registration"] == (record is not None), "stale_plan")
            if record:
                db.put("project", plan["project"], record)
            db.put("plan", ref, dict(plan, action="publish"))
        # accept rechecks the preview fingerprint, authorizations and competing
        # operations. A refusal rolls back both the registration and plan change.
        return accept(db, site, grant, "publish", args, None)


def call(db, actor, action, args):
    return {"preview_official": preview, "publish_official": publish}[action](db, actor, args)
