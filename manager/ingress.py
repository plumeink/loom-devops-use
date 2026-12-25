"""Pure ingress planning. No network calls, provider writes or runtime identities."""

import re

from sdk.contract import Refusal, digest, fields, label, require


def domain(value):
    """Canonical ASCII virtual host or a single, leftmost wildcard."""
    require(isinstance(value, str) and 1 <= len(value) <= 1024, "invalid_domain")
    wildcard = value.startswith("*.")
    try:
        name = value.removeprefix("*.").encode("idna").decode("ascii").lower()
        name = name.removesuffix(".")
        parts = name.split(".")
        require(
            len(name) <= (251 if wildcard else 253)
            and len(parts) >= 2
            and not parts[-1].isdigit()
            and all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", x) for x in parts
            ),
            "invalid_domain",
        )
        name.encode("ascii").decode("idna")  # Reject invalid A-labels.
    except UnicodeError:
        raise Refusal("invalid_domain") from None
    return "*." + name if wildcard else name


def matches(pattern, host):
    """Both arguments are normalized. A wildcard matches exactly one label."""
    return host == pattern or (
        pattern.startswith("*.")
        and host.count(".") == pattern.count(".")
        and host.endswith(pattern[1:])
    )


def path(value):
    require(
        isinstance(value, str)
        and len(value) <= 1024
        and (value == "/" or re.fullmatch(r"(?:/[a-zA-Z0-9._~-]+)+", value))
        and not {".", ".."}.intersection(value.split("/")),
        "invalid_ingress_path",
    )
    return value


def redirect_path(value):
    """A normalized ingress path, optionally retaining one trailing slash."""
    require(
        isinstance(value, str)
        and len(value) <= 1024
        and (value == "/" or re.fullmatch(r"(?:/[a-zA-Z0-9._~-]+)+/?", value)),
        "invalid_redirect",
    )
    base = value[:-1] if value.endswith("/") and value != "/" else value
    require(
        not {".", ".."}.intersection(base.split("/")) and base == path(base),
        "invalid_redirect",
    )
    return value


def validate_endpoints(endpoints, units):
    require(type(endpoints) is dict, "invalid_endpoints")
    default = False
    for name, item in endpoints.items():
        label(name)
        fields(
            item,
            "unit protocol port health",
            "default service tls_name proxy_prefix body_limit read_timeout send_timeout "
            "redirect_to exact_redirect_to plain_fallback exact_only prefix_only",
        )
        require(label(item["unit"]) in units, "unknown_endpoint_unit")
        if "service" in item:
            label(item["service"])
        require(item["protocol"] in ("http", "https", "websocket"), "invalid_protocol")
        require(
            type(item["port"]) is int and 1 <= item["port"] <= 65535, "invalid_port"
        )
        path(item["health"])
        tls_name = item.get("tls_name")
        if tls_name is not None:
            require(
                item["protocol"] == "https"
                and isinstance(tls_name, str)
                and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", tls_name),
                "invalid_tls_name",
            )
        prefix = item.get("proxy_prefix")
        if prefix is not None:
            require(
                prefix != "/" and not prefix.endswith("/") and prefix == path(prefix),
                "invalid_proxy_prefix",
            )
        for key in ("body_limit", "read_timeout", "send_timeout"):
            value = item.get(key)
            if value is not None:
                require(type(value) is int and value > 0, "invalid_endpoint_" + key)
        redirect = item.get("redirect_to")
        if redirect is not None:
            redirect_path(redirect)
        redirect = item.get("exact_redirect_to")
        if redirect is not None:
            redirect_path(redirect)
        fallback = item.get("plain_fallback", False)
        require(type(fallback) is bool, "invalid_plain_fallback")
        require(not fallback or prefix is not None, "invalid_plain_fallback")
        exact_only = item.get("exact_only", False)
        prefix_only = item.get("prefix_only", False)
        require(type(exact_only) is bool and type(prefix_only) is bool,
                "invalid_path_shape")
        require(not exact_only or not prefix_only, "invalid_path_shape")
        require(type(item.get("default", False)) is bool, "invalid_default")
        if item.get("default"):
            require(not default, "ambiguous_endpoint")
            default = True
    return endpoints


def _scope(patterns, host):
    require(type(patterns) is list, "invalid_domain_scope")
    return any(p == "*" or matches(domain(p), host) for p in patterns)


def _names(values):
    require(type(values) is list, "invalid_ingress_policy")
    return {label(v) for v in values}


def _zone(network, host):
    # Pick the actual delegated zone before any narrowing rules. No fallback
    # to the parent account if the child cannot serve this request.
    zones = {}
    require(type(network.get("zones")) is list, "invalid_zone")
    for zone in network["zones"]:
        require(type(zone) is dict, "invalid_zone")
        name = domain(zone.get("name"))
        require(not name.startswith("*.") and name not in zones, "invalid_zone")
        zones[name] = zone
    names = [z for z in zones if host == z or host.endswith("." + z)]
    require(names, "zone_not_managed")
    zone = zones[max(names, key=len)]
    rules = {}
    policies = zone.get("policies", [])
    require(type(policies) is list, "invalid_ingress_policy")
    for rule in policies:
        require(type(rule) is dict, "invalid_ingress_policy")
        scope = domain(rule.get("scope"))
        require(scope not in rules, "duplicate_scope")
        rules[scope] = rule
    # Exact overrides apply last, but cannot expand the wildcard policy.
    matching = sorted((p for p in rules if matches(p, host)), key=lambda p: p == host)
    return [zone, *(rules[p] for p in matching)]


def _edges(network, rules, env, project, route, existing, grant):
    allowed = _names(env.get("allowed_edges", []))
    allowed.intersection_update(_names(rules[0].get("allowed_edges", [])))
    preferred = None
    for rule in [*rules, project]:
        if "allowed_edges" in rule:
            allowed.intersection_update(_names(rule["allowed_edges"]))
        preferred = rule.get("default_edge", preferred)
    require(type(network.get("edges")) is dict, "invalid_ingress_policy")
    # An offline edge remains the assigned target. The controller retries
    # verification after it recovers, without switching to a different site.
    available = {
        name
        for name in allowed
        if type(network["edges"].get(name)) is dict
        and not network["edges"][name].get("disabled")
    }
    if "edges" in route:
        edges = route["edges"]
    elif existing:
        edges = existing["edges"]
    elif preferred is not None:
        edges = [preferred]
    else:
        edges = sorted(e for e in available if grant.has("edges", e))
        require(len(edges) <= 1, "ambiguous_edge", edges=edges)
    require(type(edges) is list and edges, "no_route_to_environment")
    require(len({label(e) for e in edges}) == len(edges), "duplicate_edge")
    require(set(edges) <= available, "no_route_to_environment")
    strategy = route.get("strategy", existing.get("strategy") if existing else "single")
    require(
        strategy == "single"
        if len(edges) == 1
        else strategy in ("failover", "active_active"),
        "invalid_edge_strategy",
    )
    return list(edges), strategy


def _backends(project, values):
    require(type(values) is list and values, "invalid_backends")
    groups = project.get("groups", ["default"])
    require(type(groups) in (dict, list), "invalid_backend_group")
    seen, members = set(), set()
    total = 0
    for item in values:
        fields(item, "group weight")
        name, weight = label(item["group"]), item["weight"]
        require(name in groups and name not in seen, "invalid_backend_group")
        if isinstance(groups, dict):
            refs = _names(groups[name])
            require(refs and len(refs) == len(groups[name]), "invalid_backend_group")
            require(refs.isdisjoint(members), "overlapping_groups")
            members.update(refs)
        require(type(weight) is int and 0 < weight <= 100, "invalid_weight")
        seen.add(name)
        total += weight
    require(total == 100, "invalid_weight")
    return [dict(item) for item in values]


def _service(project, endpoints, endpoint):
    """Resolve the operator-assigned logical service for a declared endpoint."""
    mapping = project.get("endpoint_services", {})
    require(type(mapping) is dict, "invalid_endpoint_service")
    approved = _names(project.get("endpoints", []))
    for name, service in mapping.items():
        require(name in endpoints, "unknown_endpoint")
        require(name in approved, "unknown_endpoint")
        label(service)
    service = mapping.get(endpoint) or endpoints[endpoint].get("service") or endpoint
    label(service)
    return service


def infrastructure(site, dep):
    """Whether a deployment only owns shared ingress configuration."""
    return (
        site.get("environments", {})
        .get(dep.get("environment"), {})
        .get("ingress", {})
        .get("projects", {})
        .get(dep.get("project"), {})
        .get("infrastructure")
        is True
    )


def _route(site, dep, project, endpoints, item, grant, existing=None):
    host = domain(item["domain"])
    require(_scope(project.get("domains", []), host), "domain_denied")
    require(
        not host.startswith("*.") or project.get("allow_wildcard") is True,
        "wildcard_denied",
    )
    endpoint = item.get("endpoint")
    allowed = _names(project.get("endpoints", []))
    if "endpoint" not in item:
        names = [
            k for k, v in endpoints.items() if v.get("default") or len(endpoints) == 1
        ]
        require(
            len(names) == 1,
            "ambiguous_endpoint",
            endpoints=sorted(
                k for k in allowed.intersection(endpoints) if grant.has("endpoints", k)
            ),
        )
        endpoint = names[0]
    require(label(endpoint) in endpoints, "unknown_endpoint")
    require(endpoint in allowed, "endpoint_denied")
    rules = _zone(site["network"], host)
    access = project.get("default_access")
    for policy in rules:
        access = policy.get("default_access", access)
    access = item.get("access", access)
    require(access in ("public", "authenticated"), "access_required")
    permitted = project.get("allowed_access", [project.get("default_access")])
    require(type(permitted) is list and access in permitted, "access_denied")
    for policy in rules:
        if "allowed_access" in policy:
            require(access in _names(policy["allowed_access"]), "access_denied")
    env = site["environments"][dep["environment"]]["ingress"]
    edges, strategy = _edges(
        site["network"], rules, env, project, item, existing, grant
    )
    prefix = path(item.get("path", "/"))
    return dict(
        ingress_id="ing-" + digest([dep["deployment"], host, prefix])[:24],
        domain=host,
        path=prefix,
        endpoint=endpoint,
        service=_service(project, endpoints, endpoint),
        access=access,
        edges=edges,
        strategy=strategy,
        backends=_backends(
            project, item.get("backends", [{"group": "default", "weight": 100}])
        ),
    )


def _authorize(grant, dep, route):
    grant.check("set_ingress", dep)
    require(
        grant.local or _scope(grant.data.get("domains", []), route["domain"]), "denied"
    )
    require(grant.has("endpoints", route["endpoint"]), "denied")
    require(all(grant.has("edges", e) for e in route["edges"]), "denied")


def _position(route):
    return route["domain"], route["path"]


def _same_host(a, b):
    require(
        a["edges"] == b["edges"] and a["strategy"] == b["strategy"],
        "shared_host_edge_conflict",
    )


def _wider(rule, routes):
    """Broader segment prefixes, or the wildcard newly exposed by removing the host."""
    host, prefix = _position(rule)
    exact = [(d, r) for d, r in routes if r["domain"] == host]
    if exact:
        parents = [
            (d, r) for d, r in exact if prefix.startswith(r["path"].rstrip("/") + "/")
        ]
        return sorted(parents, key=lambda pair: len(pair[1]["path"]), reverse=True)[:1]
    return [(d, r) for d, r in routes if matches(r["domain"], host)]


def resolve(site, grant, dep, endpoints, other, change):
    """Rebuild the complete route set on each proposal, without mutating inputs."""
    fields(change, "", "deployment expected_revision add update remove")
    require(
        change.get("deployment", dep["deployment"]) == dep["deployment"], "bad_target"
    )
    rev = dep.get("ingress_revision", 0)
    if change:
        require(any(k in change for k in ("add", "update", "remove")), "empty_change")
    if "expected_revision" in change or "update" in change or "remove" in change:
        expected = change.get("expected_revision")
        require(type(expected) is int and expected == rev, "stale_revision")
    for key in ("add", "update", "remove"):
        if key in change:
            require(type(change[key]) is list and change[key], "empty_change")
    previous = dep.get("ingress", [])
    if not previous and not change:
        return dict(ingress=[], ingress_revision=rev, changed=False)
    env = site["environments"][dep["environment"]].get("ingress")
    require(
        type(env) is dict and type(env.get("projects")) is dict,
        "ingress_not_configured",
    )
    project = env["projects"].get(dep["project"])
    require(
        type(project) is dict and type(site.get("network")) is dict,
        "ingress_not_configured",
    )
    foreign = [(d, r) for d in other for r in d.get("ingress", [])]
    before = {r["ingress_id"]: r for r in previous}
    result = dict(before)
    touched = set()
    removed = []
    mutable = "endpoint access edges strategy backends"

    for op in ("update", "remove"):
        for item in change.get(op, []):
            fields(item, "ingress_id", mutable if op == "update" else "fallback")
            ref = label(item["ingress_id"])
            require(ref not in touched, "duplicate_ingress")
            require(ref in before, "not_found")
            touched.add(ref)
            old = before[ref]
            _authorize(grant, dep, old)
            if op == "remove":
                fallback = item.get("fallback", "deny")
                require(fallback in ("deny", "inherit"), "invalid_fallback")
                removed.append((result.pop(ref), fallback))
            else:
                require(len(item) > 1 and not old.get("deny"), "invalid_update")
                result[ref] = dict(old, **item)

    for item in change.get("add", []):
        fields(item, "domain", "path " + mutable)
        host = domain(item["domain"])
        sibling = next(
            (
                r
                for r in [*result.values(), *(r for _, r in foreign)]
                if r["domain"] == host
            ),
            None,
        )
        route = _route(site, dep, project, endpoints, item, grant, sibling)
        ref = route["ingress_id"]
        require(ref not in touched, "duplicate_ingress")
        touched.add(ref)
        if ref in before and before[ref].get("deny"):
            # A retained deny is still owned by this deployment. Reopening it
            # requires an explicit revision and authorization over both sides.
            require(change.get("expected_revision") == rev, "revision_required")
            _authorize(grant, dep, before[ref])
        else:
            require(ref not in before or before[ref] == route, "domain_conflict")
        result[ref] = route

    affected = []
    remaining = foreign + [(dep, r) for r in result.values()]
    for rule, fallback in removed:
        parents = _wider(rule, remaining)
        if parents and fallback == "deny":
            result[rule["ingress_id"]] = dict(rule, deny=True)
        elif parents:
            require(project.get("allow_inherit") is True, "inherit_denied")
            for owner, parent in parents:
                require(grant.sees(owner), "inherit_denied")
                _authorize(grant, owner, parent)
                affected.append(
                    dict(
                        reason="inherit",
                        deployment=owner["deployment"],
                        ingress_id=parent["ingress_id"],
                        access=parent["access"],
                    )
                )

    hosts = {}
    for ref, item in result.items():
        route = (
            item
            if item.get("deny")
            else _route(site, dep, project, endpoints, item, grant)
        )
        result[ref] = route
        host, prefix = _position(route)
        if host in hosts:
            _same_host(hosts[host], route)
        hosts[host] = route
        if route != before.get(ref):
            _authorize(grant, dep, route)
        for owner, peer in foreign:
            if peer["domain"] == host:
                require(peer["path"] != prefix, "domain_conflict")
                _same_host(route, peer)
                if ref not in before:
                    delegated = project.get("shared_paths", {}).get(host, [])
                    require(
                        type(delegated) is list and prefix in delegated,
                        "path_not_delegated",
                    )
            elif matches(peer["domain"], host) and ref not in before:
                require(project.get("allow_override") is True, "override_denied")
                impact = dict(reason="override", domain=host)
                if grant.sees(owner):
                    impact.update(
                        deployment=owner["deployment"],
                        ingress_id=peer["ingress_id"],
                        access=peer["access"],
                    )
                affected.append(impact)

    changed = before != result
    plan = dict(
        ingress=sorted(result.values(), key=_position),
        ingress_revision=rev + int(changed),
        changed=changed,
    )
    if affected:
        plan["affected"] = affected
    return plan
