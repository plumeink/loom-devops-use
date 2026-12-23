"""Operator-managed GitHub projects, logical environments and site-owned replica pools.

An intake plan never runs a repository command. Confirmation enrolls the exact
snapshot and submits a normal publish in a single site journal transaction.
"""
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

from manager.ingress import domain, matches
from manager.plan import deployment_ref, proposal
from manager.state import Grant, now
from sdk.contract import check, digest, fields, label, new, require

ACTIONS = ("preview_github", "publish_github", "configure_environment")


def _id(value):
    require(isinstance(value, str) and re.fullmatch(
        r"[a-z0-9](?:[a-z0-9-]{0,46}[a-z0-9])?", value
    ), "bad_reference")
    return value


def _catalog(db):
    return db.get("catalog", "github", False) or dict(environments={}, projects={}, slots={})


def _enabled(grant, host):
    return grant.local or (host in grant.data.get("github_hosts", [])
                           and grant.has("environments", host))


def _manage(grant):
    return grant.local or grant.data.get("manage_environments") is True


def _allow(grant, key, item):
    values = grant.data.setdefault(key, [])
    if not grant.has(key, item):
        values.append(item)


def _project_id(repository):
    name = re.sub("[^a-z0-9-]+", "-", repository.rsplit("/", 1)[1].lower())
    return _id(name.strip("-")[:48].rstrip("-"))


def _matches(pattern, host):
    # A delegated label suffix can keep tenants on the same wildcard DNS
    # record separate. Expand only the specific approved host into ingress.
    if pattern.startswith("*-"):
        suffix = domain("x" + pattern[1:])[1:]
        return host.endswith(suffix) and "." not in host[:-len(suffix)]
    return matches(domain(pattern), host)


def materialize(site, data):
    """Project one consistent PG catalog snapshot onto a fresh site document."""
    pools = site["github"]
    envs = site["environments"]
    operators = [Grant(site, actor) for actor in site.get("grants", {})]
    for name, record in sorted(data["environments"].items()):
        base = record["host"]
        require(base in pools and base in envs, "environment_offline")
        if name != base:
            require(name not in envs, "environment_conflict")
            template = envs[base]
            envs[name] = dict(slots={}, ingress=dict(
                allowed_edges=template["ingress"]["allowed_edges"], projects={}),
                offline=template.get("offline", False),
                taken_over=template.get("taken_over", False))
            for edge in site["network"]["edges"].values():
                if base in edge.get("tunnels", {}):
                    edge["tunnels"][name] = edge["tunnels"][base]
            for grant in operators:
                if _enabled(grant, base):
                    _allow(grant, "environments", name)
        envs[name]["purpose"] = record["purpose"]
    for project, source in sorted(data["projects"].items()):
        base = source["host"]
        key = source["source"]
        require(base in pools and key not in site["sources"], "project_conflict")
        site["sources"][key] = dict(project=project, current=source["commit"], github=True,
                                    revisions=source["revisions"])
        for grant in operators:
            if _enabled(grant, base):
                _allow(grant, "projects", project)
                _allow(grant, "sources", key)
    for allocation in sorted(data["slots"].values(), key=lambda r: r["deployment"]):
        name, project = allocation["name"], allocation["project"]
        env = envs[allocation["environment"]]
        base = allocation["host"]
        pool = pools[base]
        node = pool["slots"][allocation["index"]]
        require(digest(node) == allocation["location"], "replica_slot_changed")
        require(name not in env["slots"] and project not in env["ingress"]["projects"],
                "environment_conflict")
        members = [dict(name=key) for key in ("blue", "green")]
        conf = dict(provider="docker", members=members, network=node["network"],
                    container_port=data["projects"][project]["port"], wait=30,
                    internal=True, restricted=True)
        env["slots"][name] = dict(project=project, units=dict(web=conf), max_replicas=2)
        env["ingress"]["projects"][project] = dict(
            domains=allocation["domains"], endpoints=["web"], default_access="public",
            groups=dict(default=["blue", "green"], blue=["blue"], green=["green"]))
        for grant in operators:
            if _enabled(grant, base):
                _allow(grant, "deployments", allocation["deployment"])
                for host in allocation["domains"]:
                    if any(_matches(pattern, host) for pattern in pool["domains"]):
                        _allow(grant, "domains", host)
    return site


def _environments(site, data, grant):
    result = {}
    for host, pool in site.get("github", {}).items():
        if not _enabled(grant, host):
            continue
        names = [host] + sorted(n for n, d in data["environments"].items()
                                if d["host"] == host and n != host)
        total = len(pool["slots"])
        for name in names:
            env = site["environments"][name]
            meta = data["environments"].get(name, {})
            result[name] = dict(
                environment=name, base=name == host, host=host, revision=meta.get("revision", 0),
                purpose=env.get("purpose", ""), capacity=meta.get("capacity", total),
                paused=meta.get("paused", False), domains=pool["domains"],
                used=sum(r["environment"] == name for r in data["slots"].values()),
                remaining=total - sum(r["host"] == host for r in data["slots"].values()),
                dockerfile=pool.get("allow_dockerfile") is True,
                offline=bool(env.get("offline") or env.get("taken_over")))
    return result


def choices(db, site, grant):
    if not site.get("github") or not all(grant.has("actions", a) for a in
            ("save_project", "build", "deploy", "publish", "set_ingress", "get_operation")):
        return
    data = _catalog(db)
    envs = _environments(site, data, grant)
    if not envs:
        return
    registered = db.all("project")
    projects = [
        {k: p[k] for k in ("project", "repository", "commit", "kind", "port", "host")}
        for p in data["projects"].values()
        if p["host"] in envs and grant.has("projects", p["project"])
        and not registered.get(p["project"], {}).get("removed")
    ]
    return dict(environments=list(envs.values()), projects=projects, can_manage=_manage(grant))


def configure(db, actor, args):
    fields(args, "environment base purpose capacity paused expected_revision")
    with db.atomic():
        site = db.site()
        grant = Grant(site, actor)
        host, name = label(args["base"]), _id(args["environment"])
        require(_manage(grant) and _enabled(grant, host) and host in site.get("github", {}),
                "denied")
        grant.check("preflight", dict(environment=host))
        data = _catalog(db)
        envs = _environments(site, data, grant)
        current = envs.get(name, {})
        require((name not in site["environments"] or current.get("host") == host),
                "environment_conflict")
        revision = args["expected_revision"]
        require(type(revision) is int and revision == current.get("revision", 0),
                "stale_revision")
        maximum = len(site["github"][host]["slots"])
        capacity = args["capacity"]
        require(type(capacity) is int and 0 < capacity <= maximum
                and capacity >= current.get("used", 0)
                and (name != host or capacity == maximum), "invalid_capacity")
        purpose = args["purpose"]
        require(type(args["paused"]) is bool and isinstance(purpose, str)
                and len(purpose) <= 120 and all(c.isprintable() for c in purpose))
        require(not db.pending(), "busy")
        record = dict(host=host, revision=revision + 1, capacity=capacity,
                      purpose=purpose.strip(), paused=args["paused"])
        data["environments"][name] = record
        db.put("catalog", "github", data)
        db.put("environment_change", new("env"), dict(
            environment=name, actor=actor, at=now(), **record))
        return _environments(db.site(), data, grant)[name]


def _authorize(site, data, actor, key):
    grant = Grant(site, actor)
    name = key["environment"]
    host = data["environments"].get(name, {}).get("host", name)
    require(host in site.get("github", {}) and _enabled(grant, host), "denied")
    for action in ("preflight", "status", "get_operation", "build", "deploy"):
        grant.check(action, dict(environment=host))
    for action in ("save_project", "publish", "set_ingress"):
        grant.approved(action, dict(environment=host))
    env = site["environments"][host]
    require(not env.get("offline") and not env.get("taken_over"), "environment_offline")
    require(not data["environments"].get(name, {}).get("paused"), "admissions_paused")
    pool = site["github"][host]
    require(not key["domain"].startswith("*") and any(
        _matches(p, key["domain"]) for p in pool["domains"]), "domain_denied")
    return host, pool

def _allocate(db, site, data, actor, key, version):
    """Apply an allocation to an in-memory catalog, never to site.json."""
    host, pool = _authorize(site, data, actor, key)
    project, env, domain_name = key["project"], key["environment"], key["domain"]
    source, name = "github-" + project, "git-" + project
    model = db.get("project", project, False)
    record = dict(project=project, source=source, revision=1, manifest=version["manifest"])
    previous = data["projects"].get(project)
    if model and model.get("removed") and previous:
        model = None
    require(not model or (previous and model == record), "project_conflict")
    if previous:
        require(previous["repository"].casefold() == key["repository"].casefold()
                and previous["host"] == host, "project_conflict")
        require(previous["port"] == version["port"], "endpoint_migration_required")
    else:
        require(not any(s["project"] == project for s in site["sources"].values()),
                "project_conflict")
    ref = deployment_ref(env, name)
    slots = data["slots"]
    allocation = slots.get(ref)
    if not allocation:
        used = {v["index"] for v in slots.values() if v["host"] == host}
        capacity = data["environments"].get(env, {}).get("capacity", len(pool["slots"]))
        require(sum(v["environment"] == env for v in slots.values()) < capacity, "pool_full")
        index = next((i for i in range(len(pool["slots"])) if i not in used), None)
        require(index is not None, "pool_full")
        location = pool["slots"][index]
        require(not any(
            c.get("network") == location["network"]
            for e in site["environments"].values()
            for slot in e.get("slots", {}).values() for c in slot.get("units", {}).values()
        ), "replica_slot_changed")
        for item in slots.values():
            row = site["github"][item["host"]]["slots"][item["index"]]
            require(row["network"] != location["network"], "replica_slot_changed")
        allocation = slots[ref] = dict(
            environment=env, deployment=ref, name=name, project=project, host=host,
            index=index, location=digest(location), domains=[])
    require(not any(
        domain_name in rule.get("domains", ())
        for e in site["environments"].values()
        for rule in e.get("ingress", {}).get("projects", {}).values()
    ), "domain_conflict")
    require(all(domain_name not in a["domains"] for r, a in slots.items() if r != ref),
            "domain_conflict")
    if domain_name not in allocation["domains"]:
        allocation["domains"].append(domain_name)
    commit = version["commit"]
    revisions = previous["revisions"] if previous else {}
    row = dict(path=str(db.path / "github" / version["digest"]), digest=version["digest"])
    require(revisions.get(commit, row) == row, "source_changed")
    revisions[commit] = row
    data["projects"][project] = dict(
        host=host, project=project, source=source, repository=key["repository"],
        kind=version["kind"], port=version["port"], commit=commit, revisions=revisions)
    expanded = materialize(site, data)
    grant = Grant(expanded, actor)
    grant.approved("save_project", record)
    dep = db.get("deployment", ref, False)
    updating = bool(dep and dep["state"] != "removed")
    require(not updating or dep["project"] == project, "project_conflict")
    args = dict(revision=commit)
    if updating:
        args["deployment"] = ref
    else:
        args.update(project=project, environment=env, name=name)
    if not updating or not any(r["domain"] == domain_name and r["path"] == "/"
                               and not r.get("deny") for r in dep.get("ingress", [])):
        args["ingress"] = [dict(domain=domain_name)]
    check("publish", args, preflight=True)
    plan = proposal(db, expanded, grant, "publish", args, project_record=record)
    grant.approved("publish", plan)
    return expanded, record, plan, updating


def _expire(db, root, data):
    # Never delete a registered revision. Unconfirmed caches are private to
    # the site, addressed by digest, and expire well after any preview.
    retained = {r["digest"] for p in data["projects"].values() for r in p["revisions"].values()}
    for item in root.iterdir():
        if (item.name not in retained and re.fullmatch("[a-f0-9]{64}", item.name)
                and item.is_dir() and not item.is_symlink()
                and item.stat().st_mtime < time.time() - 3600):
            shutil.rmtree(item)


def preview(db, actor, args):
    from providers import github

    fields(args, "repository environment domain", "port project")
    url = github.canonical(args["repository"])
    target = dict(repository=url, environment=label(args["environment"]),
                  project=_id(args["project"]) if "project" in args else _project_id(url),
                  domain=domain(args["domain"]))
    if "port" in args:
        require(type(args["port"]) is int and 0 < args["port"] <= 65535, "invalid_port")
    with db.atomic():
        base_site = db.base_site()
        _, pool = _authorize(base_site, _catalog(db), actor, target)
        policy_hash = digest(base_site)
    cache = db.path / "github"
    cache.mkdir(mode=0o700, exist_ok=True)
    # No database transaction or writer lock during remote I/O.
    with tempfile.TemporaryDirectory(dir=cache) as folder:
        root = Path(folder) / "source"
        commit = github.fetch(url, root)
        version = github.prepare(root, target["project"], port=args.get("port"),
                                 static_image=pool["static_image"],
                                 allow_dockerfile=pool.get("allow_dockerfile", False))
        version.update(commit=commit)
        with db.atomic():
            site = db.base_site()
            require(policy_hash == digest(site), "stale_plan")
            data = _catalog(db)
            _expire(db, cache, data)
            dest = cache / version["digest"]
            if not dest.exists():
                root.rename(dest)
            require(dest.is_dir() and not dest.is_symlink(), "source_changed")
            os.utime(dest, None)
            _, _, plan, updating = _allocate(db, site, data, actor, target, version)
            plan_ref, expires = new("git"), now() + 300000
            db.put("github_preview", plan_ref, dict(
                actor=actor, target=target, version=version, expires_at=expires,
                fingerprint=plan["effect"]["fingerprint"], policy_hash=policy_hash))
            return dict(**target, plan_ref=plan_ref, expires_at=expires, expires_in_seconds=300,
                        deployment=plan["deployment"], name=plan["bound"]["deployed"]["name"],
                        commit=commit, kind=version["kind"], port=version["port"],
                        updating=updating)


def publish(db, actor, args):
    from manager.api import accept, operation

    fields(args, "plan_ref")
    ref = label(args["plan_ref"])
    with db.atomic():
        saved = db.get("github_preview", ref)
        require(saved["actor"] == actor, "denied")
        if db.get("plan", ref, False):
            return operation(db, Grant(db.site(), actor), args)
        require(saved["expires_at"] >= now(), "plan_expired")
        site, data = db.base_site(), _catalog(db)
        require(saved["policy_hash"] == digest(site), "stale_plan")
        require(not db.pending(), "busy")
        expanded, record, plan, _ = _allocate(
            db, site, data, actor, saved["target"], saved["version"])
        require(plan["effect"]["fingerprint"] == saved["fingerprint"], "stale_plan")
        db.put("catalog", "github", data)
        db.put("project", record["project"], record)
        db.put("plan", ref, dict(plan, plan_ref=ref, expires_at=saved["expires_at"]))
        return accept(db, expanded, Grant(expanded, actor), "publish", args, None)


def release_unused(db, ref):
    # A previously live version, a retained deny or an unresolved job still
    # owns the allocation. Only terminal, reconciled removals can free it.
    dep = db.get("deployment", ref, False)
    if dep and (dep["state"] != "removed" or dep.get("ingress")):
        return
    data = _catalog(db)
    if data["slots"].pop(ref, None):
        db.put("catalog", "github", data)


def call(db, actor, action, args):
    return {"preview_github": preview, "publish_github": publish,
            "configure_environment": configure}[action](db, actor, args)
