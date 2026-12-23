"""One submission path for the CLI, the management UI and OI."""

from manager import routing, ingress
from manager.plan import active, preview, recheck
from manager.state import Grant, now, page, public
from sdk.contract import CHANGES, Refusal, check, digest, new, require


def visible(grant, record):
    require(
        grant.sees(record)
        and (
            not record.get("actor")
            or record["actor"] == grant.actor
            or grant.has("audit", "others")
        ),
        "not_found",
    )
    return public(record)


def operation(db, grant, args):
    if "plan_ref" in args:
        plan = db.get("plan", args["plan_ref"])
        visible(grant, plan)
        if not plan.get("operation_id"):
            return dict(status="not_accepted", plan_ref=args["plan_ref"])
        key = plan["operation_id"]
    else:
        key = args["operation_id"]
    return visible(grant, db.get("operation", key))


def accept(db, site, grant, action, args, request):
    if action == "healthcheck":
        dep = db.get("deployment", args["deployment"])
        grant.check(action, dep)
        require(dep["state"] == "running", "not_running")
        if "incident" in args:
            require(
                db.get("incident", args["incident"])["deployment"] == dep["deployment"],
                "not_found",
            )
        key = "probe-" + digest([grant.actor, request]) if request else new("probe")
        plan = db.get("plan", key, False)
        if plan:
            require(plan["args"] == args, "request_conflict")
        else:
            plan = dict(
                actor=grant.actor,
                action=action,
                plan_ref=key,
                args=args,
                project=dep["project"],
                deployment=dep["deployment"],
                environment=dep["environment"],
                bound=dict(deployed=dep),
            )
    else:
        plan = db.get("plan", args["plan_ref"])
        require(plan["actor"] == grant.actor and plan["action"] == action, "denied")
        grant.approved(action, dict(plan, **plan["args"]))
    if plan.get("operation_id"):
        return visible(grant, db.get("operation", plan["operation_id"]))
    if action != "healthcheck":
        require(plan["expires_at"] >= now(), "plan_expired")
        recheck(db, site, grant, plan)
    for prior in db.pending().values():
        if (
            (prior.get("network_change") and "network" in plan["bound"])
            or prior["project"] == plan["project"]
            or (
                prior.get("environment")
                and prior.get("environment") == plan.get("environment")
            )
        ):
            require(
                False, "outcome_unknown" if prior["status"] == "unknown" else "busy"
            )
    key = new("op")
    plan.update(operation_id=key, site_hash=digest(site))
    op = dict(
        status="queued",
        network_change="network" in plan["bound"],
        created=now(),
        steps=[],
        **{
            k: plan[k]
            for k in (
                "operation_id",
                "plan_ref",
                "actor",
                "project",
                "environment",
                "deployment",
                "action",
            )
            if k in plan
        },
    )
    for k in ("release_id", "data"):
        if k in plan["args"]:
            op[k] = plan["args"][k]
    db.put("plan", plan["plan_ref"], plan)
    db.put("operation", key, op)
    return op


def discover(db, site, grant, args):
    rows = []
    q = args.get("query", "").casefold()
    for kind in ("project", "environment", "deployment"):
        if args.get("kind", kind) != kind:
            continue
        table = site["environments"] if kind == "environment" else db.all(kind)
        for key, data in table.items():
            item = {kind: key}
            for k in (
                "project",
                "environment",
                "name",
                "health",
                "state",
                "revision",
                "capabilities",
                "purpose",
                "observed_at",
            ):
                if k in data:
                    item[k] = data[k]
            if data.get("removed") or not grant.sees(item):
                continue
            if any(
                item.get(k, args[k]) != args[k]
                for k in ("project", "environment")
                if k in args
            ):
                continue
            hosts = set()
            if (
                kind == "deployment"
                and data.get("ingress")
                and data.get("state") != "removed"
            ):
                hosts = {r["domain"] for r in data["ingress"] if not r.get("deny")}
                routes = routing.paths(site, data)
                item.update(
                    domains=sorted(hosts),
                    ingress_status=data.get("ingress_status"),
                    edges=sorted({e for r in routes for e in r["edges"]}),
                    tunnels=sorted({t for r in routes for t in r["tunnels"]}),
                )
            if (
                not q
                or q in str(item).casefold()
                or any(ingress.matches(h, q.rstrip(".")) for h in hosts)
            ):
                rows.append(dict(item, kind=kind))
    return page(rows, grant.actor, args)


def query(db, site, grant, action, args):
    if action == "discover":
        return discover(db, site, grant, args)
    if action == "get_operation":
        return operation(db, grant, args)
    if action == "diagnose":
        if "operation_id" in args:
            op = operation(db, grant, args)
            require(
                "deployment" not in args or op.get("deployment") == args["deployment"],
                "not_found",
            )
        else:
            op = next(
                (
                    v
                    for v in db.all("operation").values()
                    if v.get("deployment") == args["deployment"]
                ),
                None,
            )
            require(op, "not_found")
            visible(grant, op)
        view = args.get("view", "summary")
        require(view in ("summary", "logs", "metrics"))
        if view == "logs":
            require(grant.has("audit", "logs"), "denied")
            return page(
                [s for s in op["steps"] if str(s["at"]) >= args.get("since", "")],
                grant.actor,
                args,
            )
        return dict(
            status=op["status"],
            code=op.get("code"),
            steps=len(op["steps"]),
            duration_ms=op.get("finished", now()) - op["created"],
            recovery=op.get("recovery"),
            **{
                k: op[k]
                for k in ("public_checks", "ingress_error", "ingress_status", "ingress")
                if k in op
            },
            **(
                {
                    "current": routing.paths(
                        site, visible(grant, db.get("deployment", op["deployment"]))
                    )
                }
                if op.get("deployment")
                and db.get("deployment", op["deployment"], False)
                else {}
            ),
        )
    if action == "check_updates":
        dep = db.get("deployment", args["deployment"])
        grant.check(action, dep)
        info = db.get("project", dep["project"])
        source = site["sources"][info["source"]]
        require(args.get("component", "project") == "project", "unknown_component")
        return dict(
            current=dep["version"],
            candidate=source["current"],
            source=info["source"],
            change=dep["version"] != source["current"],
        )
    target = args["target"]
    kind, key = next(iter(target.items()))
    grant.check(action, target)
    if action == "history":
        table = args.get("kind", "operation")
        require(table in ("operation", "release", "backup", "incident"))
        result = []
        for ref, item in db.all(table).items():
            if args.get("ref", ref) != ref:
                continue
            if item.get(kind) != key and not (
                kind == "deployment"
                and table == "release"
                and ref in visible(grant, db.get(kind, key))["versions"]
            ):
                continue
            try:
                result.append(visible(grant, item))
            except Refusal:
                continue
        if "ref" in args:
            require(result, "not_found")
            return result[0]
        return page(result, grant.actor, args)
    if kind == "environment":
        env = site["environments"].get(key)
        require(env, "not_found")
        return dict(
            environment=key,
            **(
                {"network": routing.catalog(site, key, grant)}
                if env.get("ingress")
                else {}
            ),
            **{
                k: env[k]
                for k in ("offline", "capabilities", "available", "observed_at")
                if k in env
            },
        )
    answer = visible(grant, db.get(kind, key))
    if kind == "project":
        answer["endpoints"] = sorted(
            {
                name
                for envname, env in site["environments"].items()
                if grant.has("environments", envname)
                for name in env.get("ingress", {})
                .get("projects", {})
                .get(key, {})
                .get("endpoints", [])
                if grant.has("endpoints", name)
            }
        )
    if kind == "deployment":
        if answer.get("ingress"):
            answer["routes"] = routing.paths(site, answer)
        answer.pop("versions", None)
        answer["maintenance"] = db.get("monitor", key, False)
        answer["maintenance_error"] = db.get("monitor_error", key, False)
        answer["consumers"] = [
            k
            for k, v in active(db).items()
            if grant.sees(v)
            and any(d.get("ref") == key for d in v["bindings"].values())
        ]
        answer["stale"] = now() - answer["observed_at"] > 60000
    answer["pending"] = [
        oid for oid, v in db.pending().items() if v.get(kind) == key and grant.sees(v)
    ]
    return answer


def call(db, actor, action, args, request=None):
    check(action, args)
    with db.atomic():
        site = db.site()
        grant = Grant(site, actor)
        grant.check(action, args)
        if action == "preflight":
            return preview(db, site, grant, args)
        if action in CHANGES or action == "healthcheck":
            return accept(db, site, grant, action, args, request)
        return query(db, site, grant, action, args)
