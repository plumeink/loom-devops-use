"""One submission path for the CLI, the management UI and OI."""

import re
from pathlib import Path

from manager import routing, ingress
from manager.catalog import annotate, link_choices
from manager.plan import active, deployment_ref, preview, recheck
from manager.provenance import source_for_project
from manager.state import Grant, now, page, public
from sdk.contract import CHANGES, ACTION_GROUP, Refusal, check, digest, label, new, require
from sdk.manifest import read_document
from manager.updates import component_updates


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
    if "components" in plan["args"]:
        op["components"] = list(plan["args"]["components"])
    db.put("plan", plan["plan_ref"], plan)
    db.put("operation", key, op)
    return op


def deployment_choices(site, grant, projects, deployments):
    """Return only selectable references, never the underlying site configuration."""

    def selectable(key):
        try:
            label(key)
            return True
        except Refusal:
            return False

    sources, slots = [], []
    registered = {
        k: v.get("source")
        for k, v in projects.items()
        if not v.get("removed") and selectable(k)
    }
    for key, source in site.get("sources", {}).items():
        project = source.get("project")
        if not (selectable(key) and selectable(project)):
            continue
        if not (grant.has("projects", project) and grant.has("sources", key)):
            continue
        current_source = registered.get(project) == key
        if source.get("github") and not current_source:
            continue
        if not current_source and not grant.has("actions", "save_project"):
            continue
        retired = set(source.get("retired", []))
        revisions = [
            r for r in source.get("revisions", {}) if r not in retired and selectable(r)
        ]
        item = dict(
            source=key, project=project, registered=current_source, revisions=revisions
        )
        if source.get("current") in revisions:
            item["current"] = source["current"]
        annotate(item, source, grant)
        sources.append(item)

    available = registered.keys() | {s["project"] for s in sources}
    for environment, env in site["environments"].items():
        if env.get("offline") or env.get("taken_over") or not selectable(environment):
            continue
        for name, slot in env.get("slots", {}).items():
            project = slot.get("project")
            if (
                slot.get("adopt_only")
                or project not in available
                or not selectable(name)
            ):
                continue
            ref = deployment_ref(environment, name)
            if ref in deployments and deployments[ref]["state"] != "removed":
                continue
            item = dict(environment=environment, project=project, name=name)
            if grant.sees(dict(item, deployment=ref)):
                slots.append(item)

    intents = ("start", "stop", "restart", "scale")
    return dict(
        sources=sources,
        slots=slots,
        actions=[a for a in ACTION_GROUP if grant.has("actions", a)],
        intents=[i for i in intents if grant.has("intents", i)],
    )


def discover(db, site, grant, args):
    rows = []
    tables = {}
    q = args.get("query", "").casefold()
    for kind in ("project", "environment", "deployment"):
        if args.get("kind", kind) != kind:
            continue
        tables[kind] = site["environments"] if kind == "environment" else db.all(kind)
        for key, data in tables[kind].items():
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
            if kind == "deployment" and ingress.infrastructure(site, data):
                item["infrastructure"] = True
                display = (
                    site["environments"][data["environment"]]["ingress"]["projects"]
                    .get(data["project"], {})
                    .get("display_name")
                )
                if display:
                    item["name"] = display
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
                    routes=routes,
                    route_services=sorted({r["service"] for r in routes}),
                    ingress_status=data.get("ingress_status"),
                    edges=sorted({e for r in routes for e in r["edges"]}),
                    tunnels=sorted({t for r in routes for t in r["tunnels"]}),
                )
            if (
                not q
                or q in str(item).casefold()
                or any(ingress.matches(h, q.rstrip(".")) for h in hosts)
            ):
                if kind == "deployment":
                    services, unit_versions = deployment_units(db, site, data)
                    if services:
                        item["services"] = services
                    if unit_versions:
                        item["unit_versions"] = unit_versions
                rows.append(dict(item, kind=kind))
    result = page(rows, grant.actor, args)
    if (
        args.get("include_choices")
        and args.keys() <= {"limit", "include_choices"}
        and grant.has("actions", "status")
    ):
        if grant.has("actions", "preflight"):
            result["choices"] = deployment_choices(
                site, grant, tables["project"], tables["deployment"]
            )
            if site.get("github"):
                from manager import intake
                catalog = intake.choices(db, site, grant)
                if catalog:
                    result["choices"]["onboarding"] = catalog
        links = link_choices(site, grant)
        if links:
            result.setdefault("choices", {})["links"] = links
    return result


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
        revision = source["current"]
        answer = dict(
            current=dep["version"],
            candidate=revision,
            source=info["source"],
            change=dep["version"] != revision,
        )
        answer["components"] = component_updates(db, site, dep, revision)
        if args.get("component", "project") != "project":
            requested = args["component"]
            rows = [row for row in answer["components"] if row["component"] == requested]
            require(rows, "unknown_component")
            return rows[0]
        return answer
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
        if ingress.infrastructure(site, answer):
            answer["infrastructure"] = True
            display = (
                site["environments"][answer["environment"]]["ingress"]["projects"]
                .get(answer["project"], {})
                .get("display_name")
            )
            if display:
                answer["name"] = display
        services, unit_versions = deployment_units(db, site, answer)
        if services:
            answer["services"] = services
        if unit_versions:
            answer["unit_versions"] = unit_versions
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


_ARTIFACT = re.compile(r"(?:sha256:)?[0-9a-f]{64}")


def _provenance(site, project, digest):
    """Return the registered source of one immutable artifact and how far it is verified."""
    source = source_for_project(site, project)
    record = source.get("provenance", {}).get(digest) if isinstance(source, dict) else None
    if not isinstance(record, dict) or record.get("digest") != digest:
        return {}, "unverified"
    if record.get("repository") and record.get("commit"):
        return record, "verified"
    return record, "partial" if record.get("repository") else "unverified"


def _unit(
    site, project, kind, digest, *, package=None, version=None, members=None,
    host=None, channel=None,
):
    record, status = _provenance(site, project, digest)
    item = dict(kind=kind, digest=digest, provenance_status=status)
    if package:
        item["package"] = package
    if host and channel:
        item.update(host=host, channel=channel)
    if version is not None:
        item["version"] = str(version)
    elif record.get("version"):
        item["version"] = str(record["version"])
    if members:
        item["members"] = list(members)
    for key in ("repository", "commit", "source_path", "package_sha256", "note"):
        if record.get(key):
            item[key] = record[key]
    return item


def deployment_units(db, site, deployment):
    """Per-unit identity. The deployment revision never stands in for a unit version."""
    release = db.get("release", deployment.get("release_id"), False)
    if not isinstance(release, dict) or not isinstance(release.get("spec"), dict):
        return [], {}
    spec = release["spec"]
    project = release.get("project") or deployment.get("project")
    compose = spec.get("compose")
    if isinstance(compose, dict):
        steps = compose.get("steps")
        if not isinstance(steps, list):
            return [], {}
        artifacts = release.get("artifacts")
        artifacts = artifacts if isinstance(artifacts, dict) else {}
        services, versions = [], {}
        for step in steps:
            if not isinstance(step, dict) or "service" not in step:
                continue
            name = step["service"]
            services.append(name)
            digest = artifacts.get(name, step.get("image"))
            if isinstance(digest, str) and _ARTIFACT.fullmatch(digest):
                versions[name] = _unit(site, project, "compose", digest)
        return services, versions
    document = spec.get("document")
    if not isinstance(document, dict):
        return [], {}
    units = document.get("units")
    artifacts = document.get("artifacts")
    sequence = spec.get("sequence")
    if not isinstance(units, dict) or not isinstance(artifacts, dict):
        return [], {}
    if not isinstance(sequence, list):
        sequence = list(units)
    slot = (
        site.get("environments", {})
        .get(deployment.get("environment", ""), {})
        .get("slots", {})
        .get(deployment.get("name", ""), {})
    )
    configured = slot.get("units")
    if not isinstance(configured, dict):
        configured = {}
    services, versions = [], {}
    for name in sequence:
        unit = units.get(name)
        if not isinstance(unit, dict) or unit.get("provider") != "oic":
            continue
        artifact = artifacts.get(unit.get("artifact"))
        conf = configured.get(name)
        if not isinstance(artifact, dict) or not isinstance(conf, dict):
            continue
        services.append(name)
        digest = artifact.get("version")
        if not (isinstance(digest, str) and _ARTIFACT.fullmatch(digest)):
            continue
        version = None
        releases = conf.get("releases")
        if isinstance(releases, dict):
            path = releases.get(digest)
            if isinstance(path, str) and path:
                try:
                    manifest = read_document(Path(path))
                    for section in ("app", "bundle"):
                        value = (manifest.get(section) or {}).get("version")
                        if value is not None:
                            version = value
                            break
                except (OSError, ValueError, Refusal, AttributeError):
                    version = None
        package = artifact.get("package")
        bundle = isinstance(package, str) and package.startswith("bundle:")
        members = conf.get("bundle_packages") if bundle else None
        local = conf.get("local") if isinstance(conf.get("local"), dict) else {}
        versions[name] = _unit(
            site,
            project,
            "bundle" if bundle else "oiapp",
            digest,
            package=package,
            version=version,
            members=members if isinstance(members, list) else None,
            host=conf.get("host") or local.get("host"),
            channel=conf.get("channel") or local.get("channel"),
        )
    return services, versions


def compose_services(db, deployment):
    return deployment_units(db, {}, deployment)[0]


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
