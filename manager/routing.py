"""Bind deployment intent to site resources and the single site-owned proxy."""

import hashlib

from manager import ingress
from manager.state import now
from providers import checks, gateway, network, replicas
from sdk.contract import Refusal, label, require


def catalog(site, name, grant):
    net = site.get("network", {})
    policy = site["environments"][name].get("ingress", {})
    allowed = [
        policy["projects"][k]
        for k in policy.get("projects", {})
        if grant.has("projects", k)
    ]
    zones, edges, endpoints, tunnels = set(), set(), set(), set()
    services = {}
    for project in allowed:
        endpoints.update(e for e in project["endpoints"] if grant.has("endpoints", e))
        assignments = project.get("endpoint_services", {})
        require(type(assignments) is dict, "invalid_endpoint_service")
        approved = ingress._names(project.get("endpoints", []))
        require(set(assignments) <= approved, "unknown_endpoint")
        for service in assignments.values():
            label(service)
        for endpoint in project["endpoints"]:
            if grant.has("endpoints", endpoint):
                service = assignments.get(endpoint) or endpoint
                label(service)
                services[endpoint] = service
        for pattern in project["domains"]:
            if pattern == "*":
                continue
            if not grant.local and not any(
                s == "*" or ingress.matches(s, pattern) or ingress.matches(pattern, s)
                for s in grant.data.get("domains", [])
            ):
                continue
            rules = ingress._zone(net, pattern)
            zones.add(rules[0]["name"])
            names = set(policy["allowed_edges"])
            for rule in [*rules, project]:
                if "allowed_edges" in rule:
                    names.intersection_update(rule["allowed_edges"])
            edges.update(
                e for e in names if grant.has("edges", e) and e in net["edges"]
            )
    for key in edges:
        node = net["edges"][key]
        link = node.get("tunnels", {}).get(name, node.get("tunnel"))
        if link:
            tunnels.add(link)
    return dict(
        zones=sorted(zones),
        edges=sorted(edges),
        endpoints=sorted(endpoints),
        services=[
            endpoint + " → " + services[endpoint] for endpoint in sorted(services)
        ],
        tunnels=sorted(tunnels),
    )


def paths(site, dep):
    """Only site references and logical member names, never provider credentials or IPs."""
    results = []
    if not dep.get("ingress"):
        return results
    env = site["environments"][dep["environment"]]
    policy = env.get("ingress", {}).get("projects", {}).get(dep["project"], {})
    groups = policy.get("groups", {})
    for r in dep["ingress"]:
        if r.get("deny"):
            continue
        rows = [
            row for row in dep.get("public_checks", []) if row["domain"] == r["domain"]
        ]
        passed = {row.get("edge") for row in rows if row.get("business") == "passed"}
        selected = dep.get("ingress_members", {}).get(r["endpoint"], [])
        enabled = {
            k
            for b in r["backends"]
            for k in (
                groups.get(b["group"], selected)
                if isinstance(groups, dict)
                else selected
            )
        }
        members = (
            sorted(set(selected).intersection(enabled))
            if dep["state"] == "running"
            else []
        )
        item = dict(
            ingress_id=r["ingress_id"],
            domain=r["domain"],
            path=r["path"],
            endpoint=r["endpoint"],
            service=r.get("service", r["endpoint"]),
            members=members,
            edges=r["edges"],
            tunnels=[],
            public_check=dep.get("ingress_status", "pending"),
        )
        for alias in r["edges"]:
            edge = site["network"]["edges"].get(alias, {})
            line = edge.get("tunnels", {}).get(dep["environment"], edge.get("tunnel"))
            if line and line not in item["tunnels"]:
                item["tunnels"].append(line)
        if passed == set(r["edges"]) and dep["state"] == "running":
            item.update(
                public_check="passed", url="https://" + rows[0]["sample"] + r["path"]
            )
        results.append(item)
    return results


def _rows(deps):
    return [
        dict(r, environment=d["environment"])
        for d in deps
        for r in d.get("ingress", [])
    ]


def _targets(site, dep, release, route, verify=False):
    if route.get("deny") or dep["state"] != "running":
        return dict(route, upstreams={})
    shape = release["spec"]["document"]["endpoints"][route["endpoint"]]
    unit = shape["unit"]
    env = site["environments"][dep["environment"]]
    policy = env["ingress"]["projects"][dep["project"]]
    slot = env["slots"][dep["name"]]
    conf = slot.get("units", {}).get(unit, {})
    if "members" in conf:
        members = replicas.backends(site, dep, unit, conf, shape)
        if verify:
            replicas.verify(site, dep, unit, conf, shape)
    else:
        members = slot.get("upstreams", {}).get(
            route["endpoint"], conf.get("upstreams", {})
        )
        require(isinstance(members, dict) and members, "backend_not_configured")
    if verify:
        dep.setdefault("ingress_members", {})[route["endpoint"]] = sorted(members)
    groups = policy.get("groups", {})
    groups = groups if isinstance(groups, dict) else {}
    pools = {}
    for group in route["backends"]:
        name = group["group"]
        selected = groups.get(name, members.keys() if name == "default" else [name])
        pool = [members[k] for k in selected if k in members]
        require(pool, "no_backend_members")
        pools[name] = pool
    result = dict(route, upstreams=pools, protocol=shape["protocol"])
    for key in (
        "tls_name",
        "proxy_prefix",
        "body_limit",
        "read_timeout",
        "send_timeout",
        "redirect_to",
        "exact_redirect_to",
        "plain_fallback",
        "exact_only",
        "prefix_only",
    ):
        if key in shape:
            result[key] = shape[key]
    return result


def _snapshot(db, site, dep, release, others, verify=False):
    records = []
    for d in [*others, dep]:
        if not d.get("ingress"):
            continue
        rel = release if d is dep else db.get("release", d["release_id"])
        records.extend(
            _targets(site, d, rel, r, verify and d is dep) for r in d["ingress"]
        )
    return sorted(records, key=lambda x: (x["domain"], x["path"]))


def propose(db, site, grant, dep, release, action, args, bound, effect):
    if action not in (
        "deploy",
        "publish",
        "rollback",
        "set_ingress",
        "change_runtime",
        "undeploy",
    ):
        return
    recorded = db.all("deployment")
    old = recorded.get(dep["deployment"], {})
    previous = old.get("ingress", [])
    if not previous and "ingress" not in args and action != "set_ingress":
        return
    others = [
        d
        for ref, d in recorded.items()
        if ref != dep["deployment"] and d.get("ingress")
    ]
    if old.get("state") == "removed" and previous:
        require(old["project"] == dep["project"], "domain_conflict")
        dep.update(ingress=previous, ingress_revision=old["ingress_revision"])
    change = args if action == "set_ingress" else {}
    if "ingress" in args:
        change = dict(add=args["ingress"])
    if action == "undeploy":
        active = [
            dict(ingress_id=r["ingress_id"]) for r in previous if not r.get("deny")
        ]
        if active:
            change = dict(remove=active, expected_revision=dep["ingress_revision"])
    endpoints = release["spec"].get("document", {}).get("endpoints", {})
    resolved = ingress.resolve(site, grant, dep, endpoints, others, change)
    if old.get("release_id") and old["state"] != "removed":
        prior = (
            db.get("release", old["release_id"])["spec"]
            .get("document", {})
            .get("endpoints", {})
        )
        for r in previous:
            if not r.get("deny") and action in ("publish", "deploy", "rollback"):
                key = r["endpoint"]
                require(
                    all(
                        prior[key][k] == endpoints[key][k]
                        for k in ("unit", "port", "protocol")
                    ),
                    "endpoint_migration_required",
                )
    if action == "set_ingress":
        effect["no_change"] = not resolved["changed"]
    if resolved["changed"]:
        effect.pop("no_change", None)
    future = dict(dep, ingress=resolved["ingress"])
    if action != "set_ingress":
        future["state"] = (
            "stopped"
            if args.get("intent") == "stop" or action == "undeploy"
            else "running"
        )
    if args.get("intent") == "scale":
        future["replicas"] = args["replicas"]
    proxy = site["network"].get("gateway")
    require(proxy, "gateway_not_configured")
    current = gateway.current_hash(proxy)
    stored = db.get("gateway", "site", False)
    require(not stored or stored["digest"] == current, "gateway_drift")
    # Never activate an unrelated deployment's edited site bindings as a side
    # effect of this operation. Even the first claim must start from a known file.
    old_release = db.get("release", old["release_id"]) if previous else None
    baseline = _snapshot(db, site, old, old_release, others)
    require(
        hashlib.sha256(gateway.render(baseline, proxy).encode()).hexdigest() == current,
        "gateway_drift",
    )
    routes = _snapshot(db, site, future, release, others)
    rendered = gateway.render(routes, proxy)
    affected = sorted({r["domain"] for r in previous + resolved["ingress"]})
    # Stop and scale modify the local pool only. They must still work with
    # a disconnected FRPS or DNS API. Do not create a tunnel on the way down.
    if action == "change_runtime" and args.get("intent") in (
        "stop",
        "scale",
        "restart",
    ):
        resources = {"prepare": [], "commit": [], "checks": []}
    else:
        resources = network.plan(
            site, _rows(recorded.values()), _rows([*others, future]), affected
        )
    bound["network"] = dict(
        resolved,
        resources=resources,
        baseline=current,
        target=hashlib.sha256(rendered.encode()).hexdigest(),
    )
    effect.update(resolved)
    effect["pools"] = [
        {
            "ingress_id": r["ingress_id"],
            "groups": {k: len(v) for k, v in r["upstreams"].items()},
        }
        for r in routes
        if r["ingress_id"] in {i["ingress_id"] for i in resolved["ingress"]}
    ]
    effect["network_steps"] = [
        {"kind": x["kind"], "ref": x["ref"]}
        for stage in ("prepare", "commit")
        for x in resources[stage]
    ]


def _checkpoint(db, op):
    db.put("operation", op["operation_id"], op)


def restore(db, site, op):
    tx = op.get("network_tx")
    if not tx or tx.get("restored"):
        return
    try:
        cfg = site["network"]["gateway"]
        if tx.get("switching"):
            current = gateway.current_hash(cfg)
            if current != tx["before"]:
                require(current == tx["after"], "gateway_drift")
                gateway.rollback(cfg, tx["before"], current)
        network.rollback(site, tx["journal"], lambda: _checkpoint(db, op))
        tx["restored"] = True
        _checkpoint(db, op)
    except Exception:
        raise Refusal("outcome_unknown") from None


def observe(site, dep):
    """An offline FRPS never prevents local routing or changes the release state."""
    routes = [r for r in dep.get("ingress", []) if not r.get("deny")]
    dep.update(public_checks=[], ingress_observed_at=now())
    dep.pop("ingress_error", None)
    dep.pop("ingress_retry_at", None)
    if not routes or dep["state"] != "running":
        dep["ingress_status"] = "disabled"
        return
    if site["network"].get("local_only"):
        dep["ingress_status"] = "local_only"
        return
    unique = {
        r["domain"]: {
            k: r[k]
            for k in ("domain", "edges", "strategy")
        } for r in routes
    }
    for check in unique.values():
        check["services"] = sorted(
            {r.get("service", r["endpoint"]) for r in routes if r["domain"] == check["domain"]}
        )
    for check in unique.values():
        try:
            rows = network.verify(site, {"checks": [check]})
            require(
                rows
                and {r["edge"] for r in rows} == set(check["edges"])
                and all(r["dns"] == r["tls"] == "passed" for r in rows),
                "verification_missing",
            )
            checks.business(site, dep, rows)
            dep["public_checks"].extend(rows)
        except (Refusal, OSError) as e:
            code = getattr(e, "code", "network_unavailable")
            dep["ingress_error"] = code
            dep["public_checks"].append(
                dict(domain=check["domain"], code=code, business="pending")
            )
    pending = "ingress_error" in dep
    dep.update(
        ingress_status="pending" if pending else "verified",
        ingress_retry_at=now() + (15000 if pending else 180000),
    )


def apply(db, site, op, bound, dep, release):
    plan = bound.get("network")
    if not plan:
        return
    others = [
        d
        for ref, d in db.all("deployment").items()
        if ref != dep["deployment"] and d.get("ingress")
    ]
    dep.update(
        ingress=plan["ingress"],
        ingress_revision=plan["ingress_revision"],
        ingress_members={},
    )
    routes = _snapshot(db, site, dep, release, others, verify=True)
    cfg = site["network"]["gateway"]
    require(
        hashlib.sha256(gateway.render(routes, cfg).encode()).hexdigest()
        == plan["target"],
        "stale_plan",
    )
    tx = op["network_tx"] = dict(
        journal=[], before=plan["baseline"], after=plan["target"]
    )

    def save():
        _checkpoint(db, op)

    save()
    network.prepare(site, plan["resources"], tx["journal"], save)
    tx["switching"] = True
    save()
    receipt = gateway.apply(routes, cfg, expected_hash=tx["before"])
    require(receipt["digest"] == tx["after"], "gateway_drift")
    save()
    network.commit(site, plan["resources"], tx["journal"], save)
    dep["gateway_revision"] = receipt["digest"]
    observe(site, dep)
    op["steps"].append(
        dict(
            step="ingress",
            at=now(),
            revision=dep["ingress_revision"],
            status=dep["ingress_status"],
            gateway_changed=receipt["changed"],
        )
    )


def record(db, op, dep):
    if "network_tx" in op:
        db.put("gateway", "site", {"digest": dep["gateway_revision"]})
    if "ingress_status" in dep:
        op["ingress"] = paths(db.site(), dep)
        op.update(
            {
                k: dep[k]
                for k in (
                    "ingress_revision",
                    "ingress_status",
                    "public_checks",
                    "ingress_error",
                )
                if k in dep
            }
        )


def reconcile(db):
    # Observation only. Never replay deployment, provision a tunnel or re-grant access.
    site = db.site()
    if not site.get("network"):
        return
    for dep in db.all("deployment").values():
        if dep.get("ingress_retry_at", float("inf")) > now():
            continue
        key = dep["deployment"]
        if any(op.get("deployment") == key for op in db.pending().values()):
            continue
        observe(site, dep)
        with db.atomic():
            current = db.get("deployment", key)
            if (
                current["revision"] == dep["revision"]
                and current["ingress"] == dep["ingress"]
                and not any(op.get("deployment") == key for op in db.pending().values())
            ):
                db.put("deployment", key, dep)
