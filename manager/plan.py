"""Build the same immutable proposal for preview, acceptance and the first executor step."""

from manager import ingress, routing
from manager.releases import partial_release
from manager.state import now
from providers.runtime import config_for, resolve, root_for
from sdk.contract import Refusal, digest, new, require
from sdk.manifest import bindings


def deployment_ref(environment, name):
    return "dep-" + digest([environment, name])[:24]


def active(db):
    return {
        key: d for key, d in db.all("deployment").items() if d["state"] != "removed"
    }


def obsolete(db, dep):
    refs = set()
    for d in active(db).values():
        refs.update((d.get("release_id"), d.get("previous")))
    for b in db.all("backup").values():
        refs.add(b["release_id"])
    for op in db.pending().values():
        refs.add(op.get("release_id"))
    return [
        k
        for k, v in db.all("release").items()
        if v["project"] == dep["project"]
        and k in dep["versions"]
        and k not in refs
        and not v.get("pruned")
    ]


def proposal(db, site, grant, action, args, *, project_record=None):
    grant.check("preflight", args)
    members = active(db)
    existing = args.get("deployment")
    dep = members.get(existing)
    if existing:
        require(dep and grant.sees(dep), "not_found")
    if dep and action != "set_ingress":
        require(not ingress.infrastructure(site, dep), "infrastructure_managed")
    project = dep["project"] if dep else args["project"]
    envname = dep["environment"] if dep else args.get("environment")
    info = dict(project=project)
    if envname:
        info.update(
            environment=envname,
            deployment=existing or deployment_ref(envname, args["name"]),
        )
    grant.check("preflight", info)
    model = project_record or db.get("project", project, False)
    if model and model.get("removed"):
        model = None
    effect = dict(
        action=action, target=info, retained=["persistent_data", "backups", "history"]
    )
    lock = dict(
        site=digest(site),
        model=model,
        action=action,
        args=args,
        actor=grant.actor,
        dep=dep,
    )
    bound = {}
    if action == "save_project":
        updating = args["mode"] == "update"
        require(updating == bool(model), "project_conflict")
        require(
            not model or args["expected_revision"] == model["revision"],
            "stale_revision",
        )
        source = site["sources"].get(args["source"])
        require(source and grant.has("sources", args["source"]), "source_denied")
        require(not source.get("github") and not (
            model and site["sources"].get(model["source"], {}).get("github")
        ), "github_managed")
        version = model["revision"] + 1 if model else 1
        record = dict(
            project=project,
            source=args["source"],
            revision=version,
            manifest=args.get("manifest", "deploy/deployment.yaml"),
        )
        first = resolve(site, record, source["current"])
        effect["source_digest"] = first["digest"]
        bound["record"] = record
    else:
        require(model, "unknown_project")
        if action == "remove_project":
            require(args["expected_revision"] == model["revision"], "stale_revision")
            require(
                all(d["project"] != project for d in members.values()), "project_in_use"
            )
        if action in ("publish", "build"):
            require(grant.has("sources", model["source"]), "source_denied")
            candidate = resolve(site, model, args["revision"])
            if action == "publish" and args.get("components"):
                require(dep, "partial_update_requires_existing_deployment")
                previous = db.get("release", dep["release_id"])
                candidate = partial_release(previous, candidate, args["components"])
                effect["components"] = list(candidate["selection"]["components"])
                if candidate["spec"] == previous["spec"]:
                    effect["no_change"] = True
            bound["candidate"] = candidate
            effect["source_digest"] = candidate["digest"]
        if action in ("deploy", "rollback"):
            candidate = db.get("release", args["release_id"])
            require(
                candidate["project"] == project and not candidate.get("pruned"),
                "bad_release",
            )
            require(
                candidate["source"] == model["source"]
                and grant.has("sources", candidate["source"]),
                "source_denied",
            )
            root_for(site, candidate)
            bound["candidate"] = candidate
            if action == "rollback":
                require(args["release_id"] in dep["versions"], "not_recoverable")
    if envname:
        env = site["environments"].get(envname)
        require(env and not env.get("offline"), "environment_offline")
        ref = info["deployment"]
        if not dep:
            require(ref not in members, "deployment_exists")
            dep = dict(
                **info,
                name=args["name"],
                versions={},
                bindings={},
                policy_revision=0,
                revision=0,
                state="new",
                health="unknown",
                policy={},
                capabilities=env.get("slots", {})
                .get(args["name"], {})
                .get("capabilities", []),
            )
        lock["peers"] = [
            d
            for d in members.values()
            if d["environment"] == envname
            or any(b.get("ref") == ref for b in d["bindings"].values())
        ]
        if action in ("deploy", "publish", "rollback"):
            require(not env.get("taken_over"), "in_use")
            spec = candidate["spec"]
            options = args.get("bindings", dep["bindings"])
            if action == "rollback":
                options = dep["versions"][args["release_id"]]

            def visible(k):
                return (
                    grant.sees(members[k])
                    if k in members
                    else grant.has("resources", k)
                )

            selected, totals = bindings(spec, options, env, members, visible)
            require(
                all(grant.has("modes", item["mode"]) for item in selected.values()),
                "binding_denied",
            )
            require(
                all(item.get("ref") != ref for item in selected.values()),
                "self_dependency",
            )
            for resource, n in totals.items():
                used = sum(
                    d.get("reservations", {}).get(resource, 0)
                    for k, d in members.items()
                    if k != ref and d["environment"] == envname
                )
                require(
                    used + n <= env["available"][resource],
                    "quota_exceeded",
                    resource=resource,
                )
            slot = config_for(env, dep["name"], candidate)
            require(
                existing or not slot.get("adopt_only"), "explicit_adoption_required"
            )
            if any(b["mode"] == "dedicated" for b in selected.values()):
                require(slot.get("sandbox"), "sandbox_unavailable")
            if slot.get("data") and dep["state"] != "new":
                require(slot.get("compatible") is True, "migration_review_required")
            if existing:
                previous = db.get("release", dep["release_id"])
                require(
                    spec["sequence"] == previous["spec"]["sequence"],
                    "topology_change_requires_handoff",
                )
                require(selected == dep["bindings"], "binding_change_requires_handoff")
                root_for(site, previous)
            dep.update(bindings=selected, reservations=totals)
            effect.update(
                bindings=selected,
                resources=totals,
                sequence=spec["sequence"],
                previous=dep.get("release_id"),
            )
            if (
                dep.get("release_id")
                and dep["release_id"] == args.get("release_id")
                and dep["health"] == "healthy"
                and dep["state"] == "running"
            ):
                effect["no_change"] = True
        else:
            release = db.get("release", dep["release_id"])
            slot = config_for(env, dep["name"], release)
            if action == "set_policy":
                require(
                    args["expected_revision"] == dep["policy_revision"],
                    "stale_revision",
                )
                edits = args["changes"]
                require(
                    "window" not in edits or edits["window"] in site.get("windows", []),
                    "window_denied",
                )
                require(
                    set(edits.get("auto_update", [])) <= set(slot.get("updates", [])),
                    "component_denied",
                )
                require(
                    set(edits.get("checks", [])) <= slot.get("checks", {}).keys(),
                    "probe_missing",
                )
            if action == "change_runtime":
                if args["intent"] == "scale":
                    require(
                        0 < args["replicas"] <= slot.get("max_replicas", 0)
                        and slot.get("units")
                        and all(
                            v["provider"] == "native"
                            or (
                                v["provider"] == "docker"
                                and len(v.get("members", [])) >= args["replicas"]
                            )
                            for v in slot["units"].values()
                        ),
                        "scale_unsupported",
                    )
                effect["no_change"] = (args["intent"], dep["state"]) in (
                    ("start", "running"),
                    ("stop", "stopped"),
                )
                effect["intent"] = args["intent"]
            if action == "undeploy" or args.get("intent") == "stop":
                require(
                    not any(
                        x.get("ref") == ref
                        for d in members.values()
                        for x in d["bindings"].values()
                    ),
                    "dependency_in_use",
                )
            if action in ("backup", "restore"):
                # Chat's legacy directory is retained for migration checks
                # only. A filesystem snapshot would omit all PostgreSQL data.
                if slot.get("local_service") == "chat":
                    require("db" in slot["units"]["chat"]["config"], "external_backup_required")
                require(args["data"] in slot.get("data", {}), "unknown_data")
                require(
                    dep["state"] == "stopped"
                    or (action == "restore" and args["destination"] == "new"),
                    "stop_writes_first",
                )
                if action == "restore":
                    b = db.get("backup", args["backup_id"])
                    require(
                        b["deployment"] == ref
                        and b["data"] == args["data"]
                        and b["verified"]
                        and b["release_id"] == dep["release_id"],
                        "incompatible_backup",
                    )
                    effect["destination"] = args["destination"]
            if action == "prune":
                effect["candidates"] = obsolete(db, dep)
                effect["no_change"] = not effect["candidates"]
        routing.propose(
            db,
            site,
            grant,
            dep,
            candidate if action in ("publish", "deploy", "rollback") else release,
            action,
            args,
            bound,
            effect,
        )
        bound["deployed"] = dep

    def stable(entry):
        if not entry:
            return entry
        return {
            k: v
            for k, v in entry.items()
            if k
            not in (
                "public_checks",
                "ingress_status",
                "ingress_observed_at",
                "ingress_retry_at",
                "ingress_error",
            )
        }

    pinned = dict(
        lock, dep=stable(lock["dep"]), peers=[stable(v) for v in lock.get("peers", [])]
    )
    effect["fingerprint"] = digest(
        [pinned, effect, dict(bound, deployed=stable(bound.get("deployed")))]
    )
    return dict(
        **info, actor=grant.actor, action=action, args=args, bound=bound, effect=effect
    )


def preview(db, site, grant, args):
    action = args["action"]
    try:
        plan = proposal(db, site, grant, action, args["input"])
        effect = plan["effect"]
        if effect.get("no_change"):
            return dict(state="no_change", **effect)
        if not grant.has("actions", action) or not grant.has(
            "actions", "get_operation"
        ):
            return dict(state="blocked", code="read_only", **effect)
        approval = "approved"
        try:
            grant.approved(action, dict(plan, **args["input"]))
        except Refusal as failure:
            if failure.code != "approval_required":
                raise
            approval = "pending"
        key = new("plan")
        db.put("plan", key, dict(plan, expires_at=now() + 300000, plan_ref=key))
        return dict(
            state="ready",
            plan_ref=key,
            expires_in_seconds=300,
            approval=approval,
            **effect,
        )
    except Refusal as failure:
        return dict(state="blocked", code=failure.code, **failure.details)


def recheck(db, site, grant, plan):
    require(plan["actor"] == grant.actor, "denied")
    grant.approved(plan["action"], dict(plan, **plan["args"]))
    updated = proposal(db, site, grant, plan["action"], plan["args"])
    require(
        updated["effect"]["fingerprint"] == plan["effect"]["fingerprint"], "stale_plan"
    )
