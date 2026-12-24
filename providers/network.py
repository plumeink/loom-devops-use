"""Site-owned DNS, TLS and business tunnels. No caller-supplied provider URLs or commands."""

import hashlib
import ipaddress
import os
import re
import socket
import ssl
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from manager.ingress import domain, matches
from providers.runtime import NoRedirect, docker
from sdk.contract import Refusal, compact, digest, label, loads, require


def _zone(net, host):
    zones = [dict(z, name=domain(z["name"])) for z in net["zones"]]
    options = [z for z in zones if host == z["name"] or host.endswith("." + z["name"])]
    require(options, "domain_not_allowed")
    zone = max(options, key=lambda z: len(z["name"]))
    require(sum(z["name"] == zone["name"] for z in options) == 1, "ambiguous_zone")
    return zone


def _frpc_options(net, conf):
    defaults = net.get("frpc_defaults", {})
    # The presence of a named external tunnel alone must never start a container.
    if conf.get("kind", defaults.get("kind") if "server" in conf else None) == "frpc":
        namespace = net.get("namespace", "")
        require(re.fullmatch("[a-z0-9][a-z0-9-]{0,55}", namespace), "invalid_namespace")
        options = dict(
            network=namespace + "-edge", gateway=namespace + "-gateway", gateway_port=8080
        )
        return {**options, **defaults, **conf}
    return conf


def _resource(net, kind, ref):
    group = {"tunnel": "tunnels", "certificate": "certificates", "dns": "dns_providers"}[kind]
    conf = net.get(group, {}).get(ref)
    require(isinstance(conf, dict), "network_provider_missing")
    if kind == "tunnel":
        conf = _frpc_options(net, conf)
    if kind == "tunnel" and conf.get("kind") == "frpc":
        require(
            all(
                conf.get(k) for k in ("image", "server", "server_port", "remote_port", "token_file")
            )
            and net.get("state_dir"),
            "tunnel_config_missing",
        )
    return conf


def _address(value):
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        raise Refusal("invalid_edge_address") from None


def _cloudflare(conf, name=None, batch=None):
    """Calls only the Cloudflare official API. Do not return raw provider diagnostics."""
    zone = conf.get("zone_id")
    token_env = conf.get("token_env", "")
    require(isinstance(zone, str) and re.fullmatch("[a-fA-F0-9]{32}", zone), "invalid_zone")
    require(
        re.fullmatch("[A-Z_][A-Z_0-9]+", token_env) and token_env != "LOOM_DEVOPS_DATABASE_URL",
        "invalid_token_env",
    )
    token = os.environ.get(token_env)
    require(token and not any(c.isspace() for c in token), "dns_credentials_unavailable")
    base = "https://api.cloudflare.com/client/v4/zones/" + zone + "/dns_records"
    path = (
        "/batch" if batch else "?" + urllib.parse.urlencode({"name.exact": name, "per_page": 100})
    )
    req = urllib.request.Request(
        base + path,
        data=compact(batch).encode() if batch else None,
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
    try:
        with opener.open(req, timeout=8) as response:
            body = loads(response.read(1_048_576))
        require(body["success"] is True, "dns_rejected")
        if batch:
            return
        rows = body["result"]
        info = body.get("result_info", {})
        require(
            isinstance(rows, list)
            and len(rows) < 100
            and info.get("total_count", len(rows)) == len(rows)
            and all(r["name"].lower() == name for r in rows),
            "dns_incomplete_answer",
        )
        return rows
    except urllib.error.HTTPError as e:
        if e.code < 500:
            raise Refusal("dns_rejected") from None
    except (OSError, TypeError, ValueError, KeyError, AttributeError):
        pass
    raise Refusal("outcome_unknown" if batch else "dns_unavailable")


def _mark(conf, host, address, ttl):
    return "loom-devops:" + label(conf["owner"]) + ":" + digest([host, address, ttl])[:24]


def _snapshot(conf, host, zone):
    # A delegated child is a separate authority even if this zone also has glue records.
    node = host
    while node != zone:
        rows = _cloudflare(conf, node)
        require(not any(r["type"] == "NS" for r in rows), "delegated_zone")
        if node == host:
            data = rows
        node = node.partition(".")[2]
        require(node, "invalid_zone")
    if host == zone:
        data = _cloudflare(conf, host)
    records = []
    for r in data:
        require(r["type"] != "CNAME", "domain_conflict")
        if r["type"] in ("A", "AAAA"):
            address = _address(r["content"])
            require(
                r.get("comment") == _mark(conf, host, address, r["ttl"])
                and not r.get("proxied")
                and not r.get("tags"),
                "domain_conflict",
            )
            records.append(dict(id=r["id"], address=address, ttl=r["ttl"], at=r["modified_on"]))
    return sorted(records, key=lambda v: v["id"])


def _values(rows):
    return sorted((v["address"], v["ttl"]) for v in rows)


def _dns_write(conf, step, current, desired):
    host, zone = step["host"], step["zone"]
    require(_snapshot(conf, host, zone) == current, "network_drift")
    to_add = []
    for ip, ttl in sorted(set(_values(desired)) - set(_values(current))):
        to_add.append(
            dict(
                name=host,
                type="AAAA" if ":" in ip else "A",
                content=ip,
                proxied=False,
                ttl=ttl,
                comment=_mark(conf, host, ip, ttl),
            )
        )
    to_delete = [
        dict(id=r["id"]) for r in current if (r["address"], r["ttl"]) not in _values(desired)
    ]
    if to_delete or to_add:
        _cloudflare(conf, batch=dict(deletes=to_delete, posts=to_add))
    try:
        result = _snapshot(conf, host, zone)
        require(_values(result) == _values(desired), "outcome_unknown")
        return result
    except Refusal:
        raise Refusal("outcome_unknown") from None


def _managed_dns(conf, ref, host, zone, edges, strategy, old, services):
    require(
        conf.get("kind") == "cloudflare" and (not edges or strategy != "failover"),
        "missing_capability",
    )
    require(all(e.get("address") for e in edges), "missing_edge_address")
    previous = _snapshot(conf, host, zone)
    ttl = conf.get("ttl", 120)
    require(isinstance(ttl, int) and 60 <= ttl <= 86400, "invalid_dns_ttl")
    ips = sorted({_address(edge["address"]) for edge in edges})
    require(len(ips) == len(edges), "duplicate_edge_address")
    targets = [dict(address=value, ttl=ttl) for value in ips]
    if _values(previous) == _values(targets):
        return None
    # Reuse of an operator-provided wildcard is opt-in. Do not delete or adopt it.
    suffix = host.partition(".")[2]
    if (
        targets
        and not previous
        and host != zone
        and not host.startswith("*.")
        and conf.get("reuse_wildcard")
        and not _cloudflare(conf, host)
    ):
        wildcard = _cloudflare(conf, "*." + suffix)
        # A wildcard owned by a deployment might disappear when it is withdrawn.
        # Only an independently managed, unproxied wildcard is a stable fallback.
        records = [r for r in wildcard if r["type"] in ("A", "AAAA")]
        if (
            all(
                not r.get("proxied") and not (r.get("comment") or "").startswith("loom-devops:")
                for r in records
            )
            and sorted(_address(r["content"]) for r in records) == ips
        ):
            return None
    require(old or not previous, "domain_conflict")
    return dict(
        kind="dns", ref=ref, host=host, zone=zone, before=previous,
        desired=targets, services=services,
    )


def _adapter(conf, action, step, **options):
    """A station-owned adapter returns only a digest-sized CAS revision to the journal."""
    cmd = conf.get("argv")
    require(
        isinstance(cmd, list) and cmd and all(isinstance(v, str) for v in cmd),
        "invalid_network_provider",
    )
    payload = {k: v for k, v in step.items() if k in ("kind", "ref", "host", "desired")}
    env = {
        k: os.environ[k]
        for k in ("PATH", "SYSTEMROOT", "WINDIR", "TMP", "TEMP", "LANG")
        if k in os.environ
    }
    for key in conf.get("env", []):
        require(
            key.upper() != "LOOM_DEVOPS_DATABASE_URL" and key in os.environ,
            "network_credentials_unavailable",
        )
        env[key] = os.environ[key]
    try:
        raw = subprocess.run(
            cmd,
            env=env,
            input=compact(dict(payload, action=action, **options)),
            capture_output=True,
            timeout=min(180, conf.get("timeout", 30)),
            encoding="utf8",
        )
        data = loads(raw.stdout)
        require(raw.returncode == 0 and data.get("ok") is True, "network_rejected")
        rev = data.get("revision")
        require(isinstance(rev, str) and re.fullmatch("[0-9a-f]{64}", rev), "network_bad_revision")
        return rev, data.get("changed") is True
    except (ValueError, AttributeError, OSError, subprocess.TimeoutExpired, TypeError, Refusal):
        raise Refusal("network_unavailable" if action == "check" else "outcome_unknown") from None


def _frpc(net, ref, conf):
    """Only a single, explicitly registered TCP business gateway may be proxied."""
    require(conf.get("purpose") == "business", "reserved_tunnel")
    namespace = label(net["namespace"])
    name = namespace + "-frpc-devops-" + digest(ref)[:12]
    server, target = conf["server"], conf["gateway"]
    require(
        target.startswith(namespace + "-")
        and target.endswith("-gateway")
        and re.fullmatch("[A-Za-z0-9.-]+", server),
        "reserved_tunnel",
    )
    label(target)
    protocol = conf.get("protocol", "tcp")
    require(protocol in ("tcp", "websocket"), "unsupported_tunnel_protocol")
    for key in ("server_port", "remote_port", "gateway_port"):
        port = conf.get(key)
        websocket = key == "server_port" and protocol == "websocket" and port == 80
        require(
            type(port) is int and (websocket or 1024 <= port <= 65535) and port != 65533,
            "reserved_tunnel",
        )
    require(conf["server_port"] != conf["remote_port"], "tunnel_conflict")
    require(
        conf["network"].startswith(namespace + "-")
        and re.fullmatch(r"(?:[a-z0-9][^ \t\n]+@)?sha256:[0-9a-f]{64}", conf["image"]),
        "tunnel_not_pinned",
    )
    tls = dict(enable=True)
    if conf.get("ca_file"):
        tls.update(trustedCaFile="/run/frpc/ca.crt", serverName=conf.get("tls_name", server))
    else:
        require("tls_name" not in conf and "ca_file" not in conf, "missing_tunnel_ca")
    config = dict(
        serverAddr=server,
        serverPort=conf["server_port"],
        loginFailExit=False,
        auth=dict(
            method="token", tokenSource={"type": "file", "file": {"path": "/run/frpc/token"}}
        ),
        transport=dict(tls=tls, protocol=protocol),
        proxies=[
            dict(
                name=name,
                type="tcp",
                localIP=target,
                localPort=conf["gateway_port"],
                remotePort=conf["remote_port"],
            )
        ],
    )
    return name, config


def _container(net, ref, conf):
    name, config = _frpc(net, ref, conf)
    row = docker(
        "ps", "-a", "--no-trunc", "--filter", "name=^/" + name + "$", "--format", "{{.ID}}"
    )
    if not row:
        return None
    labels = loads(docker("inspect", "-f", "{{json .Config.Labels}}", row))
    require((labels or {}).get("loom.tunnel") == digest([name, config, conf]), "foreign_tunnel")
    return row


def _start_tunnel(net, step, conf):
    ref = step["ref"]
    require(not _container(net, ref, conf), "network_drift")
    name, config = _frpc(net, ref, conf)
    folder = Path(net["state_dir"]).resolve()
    mounts = [(Path(conf["token_file"]).resolve(), "token")]
    if conf.get("ca_file"):
        mounts.append((Path(conf["ca_file"]).resolve(), "ca.crt"))
    require(folder.is_dir() and all(src.is_file() for src, _ in mounts), "missing_tunnel_files")
    path = folder / (name + "-" + digest(config)[:16] + ".json")
    if not path.exists():
        with path.open("x", encoding="utf8") as out:
            out.write(compact(config))
        # Readable in the unprivileged client container. Credentials stay in a separate mount.
        path.chmod(0o644)
    require(
        not path.is_symlink() and path.read_text(encoding="utf8") == compact(config),
        "network_drift",
    )
    args = [
        "--pull",
        "never",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--entrypoint",
        conf.get("binary", "/bin/frpc"),
    ]
    for source, target in mounts + [(path, "frpc.json")]:
        require("," not in str(source), "invalid_tunnel_file")
        args.extend(
            ["--mount", "type=bind,source=%s,target=/run/frpc/%s,readonly" % (source, target)]
        )
    image, cfg = conf["image"], "/run/frpc/frpc.json"
    docker("run", "--rm", "--network", "none", *args, image, "verify", "-c", cfg)
    return docker(
        "run",
        "-d",
        "--name",
        name,
        "--network",
        conf["network"],
        "--restart",
        "unless-stopped",
        "--label",
        "loom.tunnel=" + digest([name, config, conf]),
        *args,
        image,
        "-c",
        cfg,
    )


def _is_running(container):
    return docker("inspect", "-f", "{{.State.Running}}", container) == "true"


def _business(net, ref):
    conf = _resource(net, "tunnel", ref)
    require(
        conf.get("purpose") == "business"
        and not re.search(r"(^|[-_.])ssh([-_.]|$)", ref.lower())
        and not any(
            str(conf.get(port)) in ("22", "65533")
            for port in ("server_port", "remote_port", "gateway_port")
        ),
        "reserved_tunnel",
    )
    if conf.get("remote_port") and conf.get("server"):
        for key, config in net["tunnels"].items():
            item = _frpc_options(net, config)
            if key != ref and (conf["server"], conf["remote_port"]) == (
                item.get("server"),
                item.get("remote_port"),
            ):
                raise Refusal("tunnel_conflict")
    return conf


def _hosts(routes):
    hosts = {}
    for r in routes:
        # A deny rule shielding an inherited wildcard must keep its DNS and edge.
        hosts.setdefault(r["domain"], []).append(r)
    return hosts


def _edge_links(net, rows):
    links = set()
    for route in rows:
        for edge in route["edges"]:
            conf = net["edges"][edge]
            ref = conf.get("tunnel")
            if "tunnels" in conf:
                ref = conf["tunnels"].get(route.get("environment"))
                require(ref, "no_route_to_environment")
            if ref:
                links.add(("tunnel", label(ref)))
            if conf.get("certificate"):
                links.add(("certificate", label(conf["certificate"])))
    return sorted(links)


def plan(site, before, after, domains=None):
    """Compile a private resource plan. Include every route sharing the affected names."""
    net = site.get("network", {})
    old, new = _hosts(before), _hosts(after)
    names = (
        set(domains)
        if domains is not None
        else {host for host in (old.keys() | new.keys()) if old.get(host) != new.get(host)}
    )
    result = {"prepare": [], "commit": [], "checks": []}
    prepared = set()
    for host in sorted(names):
        previous, current = old.get(host, []), new.get(host, [])
        if not current and not previous:
            continue
        zone = _zone(net, host)
        refs = current[0]["edges"] if current else []
        policy = (current or previous)[0].get("strategy", "single")
        require(
            all(r["edges"] == refs and r.get("strategy", "single") == policy for r in current),
            "shared_host_policy_conflict",
        )
        for kind, ref in _edge_links(net, current):
            cfg = _business(net, ref) if kind == "tunnel" else _resource(net, kind, ref)
            key = (kind, ref, host if kind == "certificate" else "")
            if key in prepared:
                continue
            prepared.add(key)
            mode = cfg.get("kind", "external")
            if kind == "certificate" and "names" in cfg:
                require(any(matches(domain(n), host) for n in cfg["names"]), "certificate_mismatch")
            step = dict(kind=kind, ref=ref, host=key[2], desired={"state": "ready"})
            if mode == "command":
                rev, change = _adapter(cfg, "check", step)
                if change:
                    result["prepare"].append(dict(step, before=rev))
            elif kind == "tunnel" and mode == "frpc":
                existing = _container(net, ref, cfg)
                if existing:
                    require(_is_running(existing), "tunnel_unavailable")
                else:
                    result["prepare"].append(dict(step, before=None))
            else:
                require(mode == "external", "unknown_network_provider")
        edges = [net["edges"][ref] for ref in refs]
        services = sorted({
            value
            for r in current
            if (value := r.get("service", r.get("endpoint"))) is not None
        })
        dns = zone.get("provider", "external")
        if current and policy == "failover" and dns == "external":
            require(zone.get("failover") is True, "missing_capability")
        if dns != "external":
            conf = _resource(net, "dns", dns)
            if conf.get("kind") == "command":
                step = dict(
                    kind="dns", ref=dns, host=host,
                    desired=dict(edges=refs, strategy=policy, services=services),
                    services=services,
                )
                rev, change = _adapter(conf, "check", step)
                if change:
                    result["commit"].append(dict(step, before=rev))
            else:
                step = _managed_dns(
                    conf, dns, host, zone["name"], edges, policy, previous, services
                )
                if step:
                    result["commit"].append(step)
        if current:
            result["checks"].append(dict(
                domain=host,
                edges=refs,
                strategy=policy,
                services=services,
            ))
    for step in result["prepare"] + result["commit"]:
        step["config"] = digest(_resource(net, step["kind"], step["ref"]))
    return result


def _run(site, steps, journal, save):
    net = site.get("network", {})
    for step in steps:
        cfg = _resource(net, step["kind"], step["ref"])
        require(step["config"] == digest(cfg), "network_drift")
        key = digest(step)
        previous = next((entry for entry in journal if entry.get("step") == key), None)
        if previous:
            require(previous["state"] == "applied", "outcome_unknown")
            continue
        item = dict(step, state="started", step=key)
        journal.append(item)
        if save:
            save()
        if cfg["kind"] == "command":
            item["after"], _ = _adapter(cfg, "apply", step, expected=step["before"])
            actual, changed = _adapter(cfg, "check", step)
            require(actual == item["after"] and not changed, "outcome_unknown")
        elif cfg["kind"] == "cloudflare":
            item["after"] = _dns_write(cfg, step, step["before"], step["desired"])
        elif cfg["kind"] == "frpc":
            item["after"] = _start_tunnel(net, step, cfg)
            require(_is_running(item["after"]), "tunnel_unavailable")
        else:
            raise Refusal("unknown_network_provider")
        item["state"] = "applied"
        if save:
            save()


def prepare(site, plan, journal, save=None):
    _run(site, plan["prepare"], journal, save)


def commit(site, plan, journal, save=None):
    _run(site, plan["commit"], journal, save)


def rollback(site, journal, save=None):
    """Never overwrite external changes. Missing receipts require reconciliation."""
    for item in reversed(journal):
        if item["state"] == "restored":
            continue
        net = site["network"]
        kind, ref = item["kind"], item["ref"]
        cfg = _resource(net, kind, ref)
        require(item["config"] == digest(cfg), "network_drift")
        mode = cfg["kind"]
        if mode == "cloudflare":
            actual = _snapshot(cfg, item["host"], item["zone"])
            if actual != item["before"]:
                require(actual == item.get("after"), "network_drift")
                _dns_write(cfg, item, actual, item["before"])
        elif mode == "frpc":
            actual = _container(net, ref, cfg)
            if actual:
                require(actual == item.get("after"), "network_drift")
                docker("rm", "-f", actual)
        elif mode == "command":
            actual, _ = _adapter(cfg, "check", item)
            if actual != item["before"]:
                require(actual == item.get("after"), "network_drift")
                rev, _ = _adapter(cfg, "restore", item, expected=actual, restore=item["before"])
                require(rev == item["before"], "restore_failed")
        else:
            raise Refusal("unknown_network_provider")
        item["state"] = "restored"
        if save:
            save()


def _tls(host, edge):
    ctx = ssl.create_default_context(cafile=edge.get("ca_file"))
    with socket.create_connection(
        (edge["address"], edge.get("tls_port", 443)), timeout=5
    ) as stream:
        with ctx.wrap_socket(stream, server_hostname=host) as tls:
            expiry = int(ssl.cert_time_to_seconds(tls.getpeercert()["notAfter"]))
            require(expiry >= time.time() + edge.get("min_valid_seconds", 0), "certificate_expires")
            fingerprint = hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()
            return dict(expires_at=expiry, fingerprint=fingerprint)


def _dns_ready(sample, ips, policy):
    try:
        found = {_address(info[4][0]) for info in socket.getaddrinfo(sample, 443)}
    except OSError:
        return False
    return bool(found) and (found == ips or policy == "failover" and found <= ips)


def _wait(probe, deadline, code):
    while True:
        try:
            answer = probe()
            if answer:
                return answer
        except OSError:
            pass
        left = deadline - time.monotonic()
        if left <= 0:
            raise Refusal(code)
        time.sleep(min(left, 1))


def verify(site, plan, domains=None):
    """Verify resolver and SNI separately. Neither proves a public business request."""
    net = site.get("network", {})
    observations = []
    for check in plan.get("checks", []):
        host, refs = check["domain"], check["edges"]
        if domains is not None and host not in domains:
            continue
        sample = "ingress-probe" + host[1:] if host.startswith("*.") else host
        expected = {ref: net["edges"][ref].get("address") for ref in refs}
        ips = {_address(v) for v in expected.values() if v}
        test = not net.get("local_only")
        if test:
            require(len(ips) == len(refs) and ips, "missing_edge_address")
            timeout = max(net["edges"][ref].get("verify_timeout", 0) for ref in refs)
            _wait(
                lambda: _dns_ready(sample, ips, check["strategy"]),
                time.monotonic() + min(120, timeout),
                "dns_not_ready",
            )
        for ref in refs:
            row = dict(
                domain=host, sample=sample, edge=ref, dns="not_checked",
                tls="not_checked", services=check.get("services", []),
            )
            if test and expected[ref]:
                edge = net["edges"][ref]
                receipt = _wait(
                    lambda: _tls(sample, edge),
                    time.monotonic() + min(120, edge.get("verify_timeout", 0)),
                    "tls_not_ready",
                )
                row.update(receipt, dns="passed", tls="passed")
            observations.append(row)
    return observations
