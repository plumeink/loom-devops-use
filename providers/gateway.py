"""Dedicated Nginx gateway. The site owns the mount, targets and certificates.

Bind the whole generated directory read-only, start nginx -c <mount>/nginx.conf.
Reload is a checkpoint. The caller verifies the live application before success.
"""

import hashlib
import ipaddress
import os
import re
import shlex
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from providers.runtime import command, docker
from sdk.contract import Refusal, digest, loads, require


HEADER = "# Managed by loom-devops-use\n"
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"


def _domain(value, wildcard=False):
    require(isinstance(value, str) and len(value) <= 253, "invalid_domain")
    name = value.removeprefix("*.") if wildcard else value
    require(all(re.fullmatch(_LABEL, s) for s in name.split(".")), "invalid_domain")
    return value


def _path(value):
    require(
        isinstance(value, str)
        and (value == "/" or re.fullmatch(r"(?:/[A-Za-z0-9._~-]+)+", value))
        and not {".", ".."}.intersection(value.split("/")),
        "invalid_gateway_path",
    )
    return value


def _redirect(value):
    require(
        isinstance(value, str)
        and (value == "/" or re.fullmatch(r"(?:/[A-Za-z0-9._~-]+)+/?", value)),
        "invalid_redirect",
    )
    base = value[:-1] if value.endswith("/") and value != "/" else value
    require(
        not {".", ".."}.intersection(base.split("/")) and base == _path(base),
        "invalid_redirect",
    )
    return value


def _address(value):
    require(isinstance(value, str), "invalid_upstream")
    name, _, port = value.rpartition(":")
    if name.startswith("[") and name.endswith("]"):
        try:
            require("%" not in name, "invalid_upstream")
            name = "[" + str(ipaddress.IPv6Address(name[1:-1])) + "]"
        except ValueError:
            raise Refusal("invalid_upstream") from None
    else:
        _domain(name)
    require(re.fullmatch("[0-9]{1,5}", port) and 0 < int(port) <= 65535, "invalid_upstream")
    return f"{name}:{int(port)}"


def _literal(value):
    require(isinstance(value, str) and "%" not in value, "invalid_gateway_ip")
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        raise Refusal("invalid_gateway_ip") from None
    return f"[{ip}]" if ip.version == 6 else str(ip)


def _mount_roots(config):
    roots = config.get("unix_mounts", [])
    require(isinstance(roots, list), "invalid_unix_mount")
    config_mount = _path(config.get("mount", "/etc/loom-gateway"))
    mounts = {}
    for item in roots:
        require(isinstance(item, dict) and set(item) == {"source", "destination"},
                "invalid_unix_mount")
        source = _path(item["source"])
        destination = _path(item["destination"])
        require(source != "/" and destination != "/", "invalid_unix_mount")
        require(not _overlaps(destination, config_mount), "gateway_mount_conflict")
        require(all(not _overlaps(destination, existing) for existing in mounts),
                "gateway_mount_conflict")
        mounts[destination] = source
    return mounts


def _overlaps(left, right):
    return left == right or left.startswith(right + "/") or right.startswith(left + "/")


def _unix_mount(path, mounts):
    matches = [destination for destination in mounts
               if path != destination and path.startswith(destination + "/")]
    require(len(matches) == 1, "invalid_unix_listener")
    return matches[0]


def _service(value):
    require(
        isinstance(value, str)
        and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.@-]{0,126}", value),
        "invalid_service",
    )
    return value


def _pool(route, config, pools):
    # split_clients chooses a release group. Balance only within that group.
    # Never expand a missing slot to the default pool.
    key = "pool_" + digest([route["domain"], route["path"]])[:20]
    service = route.get("service")
    if service is not None:
        service = _service(service)
    bindings = route.get("backends", [{"group": "default", "weight": 100}])
    members = route.get("upstreams", {})
    require(isinstance(members, dict) and isinstance(bindings, list) and bindings, "invalid_backends")
    seen_groups, seen_addresses, choices = set(), set(), []
    for i, item in enumerate(bindings):
        name, weight = item["group"], item["weight"]
        require(
            isinstance(name, str) and name and name not in seen_groups
            and type(weight) is int and 0 < weight <= 100, "invalid_backends",
        )
        seen_groups.add(name)
        group = members.get(name, [])
        require(isinstance(group, list), "invalid_backends")
        servers = []
        dynamic = False
        for value in group:
            address = _address(value)
            require(address not in seen_addresses, "duplicate_upstream")
            seen_addresses.add(address)
            resolve = ""
            if "resolver" in config:
                try:
                    ipaddress.ip_address(address.rpartition(":")[0].strip("[]"))
                except ValueError:
                    resolve, dynamic = " resolve", True
            servers.append(f"server {address}{resolve} max_fails=1 fail_timeout=10s;")
        pool = "unavailable"
        if servers:
            pool = f"{key}_{i}"
            pools.append(f"upstream {pool} {{")
            if service is not None:
                pools.append(f"    # loom-service {service}")
            if dynamic:
                # Nginx 1.27.3+ can track a recreated Docker service by name.
                pools.append(f"    zone {pool} 64k;")
                pools.append(f'    resolver {_literal(config["resolver"])} valid=5s;')
            if config.get("balance") == "least_conn":
                pools.append("    least_conn;")
            pools.extend("    " + s for s in sorted(servers))
            pools.append("}")
        choices.append((weight, pool))
    require(sum(w for w, _ in choices) == 100, "invalid_backends")
    if len(choices) == 1 or not seen_addresses:
        return choices[0][1]
    target = "$" + key
    pools.append(f'split_clients "$request_id" {target} {{')
    pools.extend(f"    {weight}% {pool};" for weight, pool in choices[:-1])
    pools.append(f"    * {choices[-1][1]};")
    pools.append("}")
    return target


def _handler(route, config, pools):
    if route.get("deny"):
        return [
            *(["# loom-service " + route["service"]] if "service" in route else []),
            *(
                ['set $loom_service "%s";' % route["service"]]
                if "service" in route
                else []
            ),
            "return 404;",
        ]
    access = route.get("access", "public")
    require(access in ("authenticated", "public"), "invalid_access")
    redirect = route.get("redirect_to")
    if redirect is not None:
        require(access == "public" and redirect == _redirect(redirect), "invalid_redirect")
        ref = route.get("ingress_id")
        headers = []
        if "service" in route:
            headers.append("# loom-service " + route["service"])
            headers.append('set $loom_service "%s";' % route["service"])
        if isinstance(ref, str) and re.fullmatch("ing-[a-f0-9]{24}", ref):
            headers.extend([
                "add_header X-Request-ID $request_id always;",
                f"add_header X-Loom-Route {ref} always;",
            ])
        return [*headers, "return 308 " + redirect + ";"]
    if access == "authenticated":
        require(config.get("auth_file"), "auth_required")
    body_limit = route.get("body_limit")
    if body_limit is not None:
        require(type(body_limit) is int and 0 < body_limit <= 5 * 1024**3,
                "invalid_body_limit")
    timeouts = {}
    for name in ("read_timeout", "send_timeout"):
        value = route.get(name)
        if value is not None:
            require(type(value) is int and 0 < value <= 86400, "invalid_timeout")
            timeouts[name] = value
    prefix = route.get("proxy_prefix")
    if prefix is not None:
        require(prefix != "/" and not prefix.endswith("/") and prefix == _path(prefix),
                "invalid_proxy_prefix")
    fallback = route.get("plain_fallback", False)
    require(type(fallback) is bool, "invalid_plain_fallback")
    exact_only = route.get("exact_only", False)
    prefix_only = route.get("prefix_only", False)
    require(
        type(exact_only) is bool and type(prefix_only) is bool
        and not (exact_only and prefix_only),
        "invalid_path_shape",
    )
    target = _pool(route, config, pools)
    lines = []
    if "service" in route:
        lines.extend([
            f"# loom-service {route['service']}",
            f'set $loom_service "{route["service"]}";',
            f"proxy_set_header X-Loom-Service {route['service']};",
        ])
    ref = route.get("ingress_id")
    if isinstance(ref, str) and re.fullmatch("ing-[a-f0-9]{24}", ref):
        lines.extend([
            # Nginx drops inherited add_header directives when adding a local one.
            "add_header X-Request-ID $request_id always;",
            f"add_header X-Loom-Route {ref} always;",
        ])
    if target == "unavailable":
        return [*lines, "return 503;"]
    if target.startswith("$"):
        lines.append(f"if ({target} = unavailable) {{ return 503; }}")
    if access == "authenticated":
        lines.extend([
            'auth_basic "Private";',
            f'auth_basic_user_file {_path(config["auth_file"])};',
            'proxy_set_header Authorization "";',
        ])
    protocol = route.get("protocol", "http")
    require(protocol in ("http", "https", "websocket"), "invalid_protocol")
    if protocol == "https":
        ca = _path(config.get("upstream_ca", "/etc/ssl/certs/ca-certificates.crt"))
        name = _domain(route["tls_name"]) if "tls_name" in route else "$host"
        lines.extend([
            "proxy_ssl_verify on;",
            "proxy_ssl_server_name on;",
            f"proxy_ssl_name {name};",
            f"proxy_ssl_trusted_certificate {ca};",
        ])
    proto = config.get("forwarded_proto", "$scheme")
    require(proto in ("$scheme", "http", "https"), "invalid_protocol")
    # Set these together: any local proxy_set_header disables inherited ones.
    lines.extend([
        "proxy_set_header Host $host;",
        "proxy_set_header X-Forwarded-Host $host;",
        f"proxy_set_header X-Forwarded-Proto {proto};",
        "proxy_set_header X-Forwarded-For $remote_addr;",
        "proxy_set_header X-Real-IP $remote_addr;",
        'proxy_set_header Forwarded "";',
        'proxy_set_header X-Original-URL "";',
        'proxy_set_header X-Rewrite-URL "";',
        "proxy_set_header Upgrade $loom_upgrade;",
        "proxy_set_header Connection $loom_connection;",
        "proxy_set_header X-Request-ID $request_id;",
        "proxy_pass {}://{}{}$uri$is_args$args;".format(
            "https" if protocol == "https" else "http", target,
            "" if prefix is None else prefix,
        ),
    ])
    for name, value in timeouts.items():
        directive = "proxy_read_timeout" if name == "read_timeout" else "proxy_send_timeout"
        lines.append(f"{directive} {value}s;")
    if body_limit is not None:
        lines.append(f"client_max_body_size {body_limit};")
    if prefix is not None and fallback:
        ref = digest([route["domain"], route["path"]])[:20]
        lines.extend([
            "proxy_intercept_errors on;",
            f"error_page 404 405 = @plain_{ref};",
            f"# loom-fallback {ref} {target}",
        ])
    return lines


def _services(routes):
    return sorted(route.get("service") for route in routes if route.get("service"))


def _vhost(host, paths, config, pools, listener):
    # Native Nginx wildcard names span multiple labels. Restrict ours to one.
    name = host
    if host.startswith("*."):
        suffix = host[2:].replace(".", r"\.")
        name = f'"~^{_LABEL}\\.{suffix}$"'
    lines = ["server {", f"    {listener};", f"    server_name {name};"]
    if config.get("tls"):
        certs = config["tls"]
        cert = certs.get(host) or certs.get("*." + host.partition(".")[2])
        require(cert, "certificate_missing")
        lines.extend([
            f'    ssl_certificate {_path(cert["cert"])};',
            f'    ssl_certificate_key {_path(cert["key"])};',
            "    if ($ssl_server_name != $host) { return 421; }",
        ])
    lines.extend(['    if ($http_host = "") { return 400; }',
                  "    if ($loom_ambiguous) { return 400; }"])
    if "/" not in paths:
        lines.append("    location / { return 404; }")
    for path, route in sorted(paths.items()):
        body = _handler(route, config, pools)
        access = route.get("access", "public")
        exact_only = route.get("exact_only", False)
        prefix_only = route.get("prefix_only", False)
        require(
            type(exact_only) is bool and type(prefix_only) is bool
            and not (exact_only and prefix_only)
            and not ((exact_only or prefix_only) and path == "/"),
            "invalid_path_shape",
        )
        exact_redirect = route.get("exact_redirect_to")
        exact_body = None
        if exact_redirect is not None:
            require(
                access == "public" and path != "/"
                and exact_redirect == _redirect(exact_redirect),
                "invalid_redirect",
            )
            ref = route.get("ingress_id")
            exact_body = []
            if isinstance(ref, str) and re.fullmatch("ing-[a-f0-9]{24}", ref):
                exact_body.extend([
                    "add_header X-Request-ID $request_id always;",
                    f"add_header X-Loom-Route {ref} always;",
                ])
            if "service" in route:
                exact_body.insert(0, "# loom-service " + route["service"])
                exact_body.insert(1, 'set $loom_service "%s";' % route["service"])
            exact_body.append("return 308 " + exact_redirect + ";")
        fallback = []
        marker = next(
            (line for line in body if line.startswith("# loom-fallback ")), None
        )
        if marker:
            ref, target = marker.split()[2:]
            fallback.extend([
                f"    location @plain_{ref} {{",
                *(
                    ["        # loom-service " + route["service"]]
                    if "service" in route
                    else []
                ),
                *(
                    ['        set $loom_service "%s";' % route["service"]]
                    if "service" in route
                    else []
                ),
                *(
                    [f"        proxy_set_header X-Loom-Service {route['service']};"]
                    if "service" in route
                    else []
                ),
                "        proxy_set_header Host $host;",
                "        proxy_set_header X-Forwarded-Host $host;",
                "        proxy_set_header X-Forwarded-Proto "
                + config.get("forwarded_proto", "$scheme")
                + ";",
                "        proxy_set_header X-Forwarded-For $remote_addr;",
                "        proxy_set_header X-Real-IP $remote_addr;",
                '        proxy_set_header Forwarded "";',
                '        proxy_set_header Connection "";',
                f"        proxy_pass http://{target};",
                "    }",
            ])
        if any(line.startswith("proxy_pass ") for line in body):
            # Only ordinary reads may fail over on a transport error. Named
            # locations preserve the original URI and query. No redirects on
            # application responses (proxy_intercept_errors stays off).
            read = "@read_" + digest([host, path])[:20]
            lines.extend([
                f"    location {read} {{",
                "        proxy_next_upstream error timeout;",
                "        proxy_next_upstream_tries 2;",
                "        proxy_next_upstream_timeout 12s;",
                *("        " + line for line in body),
                "    }",
            ])
            body = [f"error_page 418 = {read};", "if ($loom_retryable) { return 418; }", *body]
        if path == "/":
            locations = ["/"]
        elif exact_only:
            locations = ["= " + path]
        elif prefix_only:
            locations = ["^~ " + path + "/"]
        else:
            locations = ["= " + path, "^~ " + path + "/"]
        for location in locations:
            lines.append(f"    location {location} {{")
            lines.extend(
                "        " + line
                for line in (exact_body if exact_body and location.startswith("= ") else body)
            )
            lines.append("    }")
        lines.extend(fallback)
    lines.append("}")
    return lines


def _issuer(hosts, config, pools, listener):
    """Caddy ask endpoint on a private FRP host, never a public catch-all."""
    host = _domain(config["ask_host"])
    require(
        not config.get("tls") and "." in host and host not in hosts
        and "*." + host.partition(".")[2] not in hosts,
        "reserved_host",
    )
    pools.extend(["map $args $loom_issue {", "    default 0;"])
    for name, paths in sorted(hosts.items()):
        if not name.startswith("*.") and any(not route.get("deny") for route in paths.values()):
            pools.append(f'    "domain={name}" 1;')
    pools.append("}")
    return [
        "server {",
        f"    {listener};",
        f"    server_name {host};",
        "    location = /authorize {",
        "        if ($request_method != GET) { return 405; }",
        "        if ($loom_ambiguous) { return 400; }",
        "        if ($loom_issue = 0) { return 403; }",
        "        return 204;",
        "    }",
        "    location / { return 404; }",
        "}",
    ]


def render(routes, config):
    """Generate the complete site, including explicit deny-by-default rules."""
    port = config.get("listen", 8080)
    pid_file = config.get("pid_file", "/tmp/loom-gateway.pid")
    access_log = config.get("access_log", "/dev/stdout")
    kind = config.get("kind", "docker")
    host_mode = kind == "systemd"
    require(type(port) is int and 0 < port <= 65535, "invalid_listener")
    _path(pid_file)
    _path(access_log)
    require(kind in ("docker", "systemd"), "invalid_gateway_kind")
    if host_mode:
        require(
            "container" not in config
            and re.fullmatch(r"[A-Za-z0-9@._-]+\.service", config.get("unit", ""))
            and pid_file.startswith("/run/"),
            "invalid_gateway_service",
        )
    require(config.get("balance", "round_robin") in ("round_robin", "least_conn"), "invalid_balance")
    tls = config.get("tls")
    require("tls" not in config or isinstance(tls, dict) and tls, "certificate_missing")
    bind = _literal(config["bind"]) + ":" if "bind" in config else ""
    listener = f"listen {bind}{port}" + (" ssl" if tls else "")
    unix_mounts = _mount_roots(config) if not host_mode else {}
    unix = []
    seen_unix = set()
    for item in config.get("unix_listeners", []):
        require(isinstance(item, dict), "invalid_unix_listener")
        require(set(item) == {"path", "upstream"}, "invalid_unix_listener")
        path = _path(item["path"])
        require(
            (host_mode or _unix_mount(path, unix_mounts))
            and path not in seen_unix,
            "invalid_unix_listener",
        )
        seen_unix.add(path)
        unix.append((path, _address(item["upstream"])))
    hosts = {}
    for route in routes:
        if "service" in route:
            _service(route["service"])
        host = _domain(route["domain"], wildcard=True)
        path = _path(route.get("path", "/"))
        paths = hosts.setdefault(host, {})
        require(path not in paths, "domain_conflict")
        paths[path] = dict(route, path=path)
    pools, servers = [], []
    for host, paths in sorted(hosts.items()):
        servers.extend(_vhost(host, paths, config, pools, listener))
    if "ask_host" in config:
        servers.extend(_issuer(hosts, config, pools, listener))
    service_log = "$loom_service " if _services(routes) else ""
    default_tls = "ssl_reject_handshake on; " if tls else ""
    prefix = HEADER + r"""worker_processes 1;
pid """ + pid_file + r""";
error_log stderr warn;
events { worker_connections 2048; }
http {
    server_tokens off;
    absolute_redirect off;
    server_names_hash_bucket_size 512;
    map_hash_bucket_size 512;
    log_format loom '$request_id $host """ + service_log + r"""$status $upstream_addr $upstream_status';
    access_log """ + access_log + r""" loom;
    proxy_http_version 1.1;
    proxy_read_timeout 3600s;
    proxy_send_timeout 3600s;
    proxy_connect_timeout 5s;
    proxy_next_upstream off;
    proxy_buffering off;
    proxy_request_buffering off;
    proxy_hide_header X-Request-ID;
    proxy_hide_header X-Loom-Route;
    add_header X-Request-ID $request_id always;
    map $http_upgrade $loom_upgrade { default ""; websocket websocket; }
    map $loom_upgrade $loom_connection { default close; websocket upgrade; }
    map "$request_method:$http_upgrade" $loom_retryable { default 0; GET: 1; HEAD: 1; }
    map $request_uri $loom_ambiguous {
        default 0;
        "~*^[^?]*(?:%2f|%5c|%00|%25|%2e|;|\\\\|//)" 1;
        "~^[^?]*/[.][.]?(?:/|[?]|$)" 1;
    }
"""
    unix_servers = []
    for path, target in sorted(unix):
        unix_servers.extend([
            "server {",
            f"    listen unix:{path};",
            "    access_log off;",
            "    location / {",
            '        proxy_set_header Connection "";',
            f"        proxy_pass http://{target};",
            "    }",
            "}",
        ])
    default = f"server {{ {listener} default_server; {default_tls}return 404; }}"
    return prefix + "".join(
        f"    {line}\n" for line in [*pools, default, *unix_servers, *servers]
    ) + "}\n"


def _directory(config):
    root = Path(config["directory"])
    require(root.is_absolute() and root.is_dir() and not root.is_symlink(), "invalid_gateway_directory")
    return root.resolve(strict=True)


def _managed(path):
    require(path.is_file() and not path.is_symlink(), "gateway_not_initialized")
    data = path.read_bytes()
    require(data.startswith(HEADER.encode()), "gateway_unmanaged")
    return data


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def current_hash(config):
    return _hash(_managed(_directory(config) / "nginx.conf"))


def _target(config, root):
    if config.get("kind") == "systemd":
        return _systemd_target(config, root)
    # Pin the actual container ID for both validation and reload. A reused
    # container name must never make us reload an unrelated gateway.
    name = config["container"]
    mount = _path(config.get("mount", "/etc/loom-gateway"))
    require(
        mount != "/" and isinstance(name, str)
        and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", name),
        "invalid_gateway_container",
    )
    identity = docker(
        "container", "inspect", "--format", "{{.Id}} {{json .Mounts}}", name, timeout=10
    )
    cid, _, entries = identity.partition(" ")
    require(re.fullmatch("[a-f0-9]{64}", cid), "gateway_identity_changed")
    binds = loads(entries)
    matches = [m for m in binds if m["Destination"] == mount]
    require(
        len(matches) == 1 and matches[0]["Type"] == "bind" and not matches[0]["RW"]
        and matches[0]["Source"] == config.get("host_directory", str(root))
        and not any(m["Destination"].startswith(mount + "/") for m in binds),
        "gateway_mount_changed",
    )
    for destination, source in _mount_roots(config).items():
        socket_matches = [m for m in binds if m["Destination"] == destination]
        require(
            len(socket_matches) == 1
            and socket_matches[0]["Type"] == "bind"
            and socket_matches[0]["RW"] is True
            and socket_matches[0]["Source"] == source,
            "gateway_unix_mount_changed",
        )
    return cid, mount


def _systemd_target(config, root):
    unit = config.get("unit", "")
    binary = config.get("binary", "/usr/sbin/nginx")
    require(
        re.fullmatch(r"[A-Za-z0-9@._-]+\.service", unit)
        and isinstance(binary, str)
        and not any(c.isspace() for c in binary),
        "invalid_gateway_service",
    )
    executable = Path(binary)
    require(
        executable.is_absolute() and executable.is_file() and not executable.is_symlink()
        and os.access(executable, os.X_OK),
        "invalid_gateway_service",
    )
    active = root / "nginx.conf"
    rows = {}
    for line in command(
        ["systemctl", "show", unit,
         "--property=ActiveState,SubState,MainPID,ExecStart,PIDFile"],
        timeout=10,
    ).splitlines():
        key, _, value = line.partition("=")
        rows[key] = value
    pid = rows.get("MainPID", "")
    exec_start = re.match(
        r"\{\s*path=(.*?)\s*;\s*argv\[\]=(.*?)\s*;",
        rows.get("ExecStart", ""),
    )
    argv = []
    if exec_start:
        try:
            argv = shlex.split(exec_start.group(2), posix=os.name != "nt")
        except ValueError:
            pass
    config_options = [index for index, value in enumerate(argv) if value == "-c"]
    require(
        rows.get("ActiveState") == "active"
        and rows.get("SubState") == "running"
        and pid.isdigit()
        and int(pid) > 0
        and rows.get("PIDFile") == config.get("pid_file")
        and exec_start is not None
        and exec_start.group(1) == binary
        and argv
        and argv[0] == binary
        and len(config_options) == 1
        and config_options[0] + 1 < len(argv)
        and argv[config_options[0] + 1] == str(active),
        "gateway_identity_changed",
    )
    return int(pid)


def _write(root, data):
    with tempfile.NamedTemporaryFile(dir=root, prefix="candidate-", delete=False) as stream:
        path = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            path.unlink(missing_ok=True)
            raise
    # Only contains generated configuration. The container may run unprivileged.
    path.chmod(0o644)
    return path


@contextmanager
def _lock(root):
    # Different local processes (including the recovery CLI) share the mount.
    with (root / ".gateway.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Refusal("gateway_busy") from None
        yield


def _activate(config, data, expected_hash):
    root = _directory(config)
    with _lock(root):
        return _switch(root, config, data, expected_hash, config.get("drain_timeout"))


def _switch(root, config, data, expected_hash, timeout=None):
    active = root / "nginx.conf"
    old = _managed(active)
    old_hash, new_hash = _hash(old), _hash(data)
    require(expected_hash is None or old_hash == expected_hash, "gateway_drift")
    result = dict(digest=new_hash, previous=old_hash, changed=new_hash != old_hash)
    if not result["changed"]:
        return result

    host = config.get("kind") == "systemd"
    target = _target(config, root)
    workers = None
    if timeout is not None:
        require(type(timeout) is int and 0 < timeout <= 300, "invalid_drain_timeout")
        workers = _workers(config)
        require(workers, "gateway_offline")
    restore = root / ("previous-" + old_hash)
    candidate = _write(root, data)

    def reload_gateway():
        if host:
            _systemd_target(config, root)
            command(["systemctl", "reload", config["unit"]], timeout=10)
        else:
            cid, mount = target
            docker(
                "exec", cid, "nginx", "-c", mount + "/nginx.conf", "-s", "reload",
                timeout=10,
            )

    try:
        if host:
            command(
                [config["binary"], "-t", "-q", "-c", str(candidate)], timeout=15
            )
        else:
            cid, mount = target
            docker(
                "exec", cid, "nginx", "-t", "-q", "-c", mount + "/" + candidate.name,
                timeout=15,
            )
        require(current_hash(config) == old_hash and _hash(_managed(candidate)) == new_hash,
                "gateway_drift")
        _write(root, old).replace(restore)
        require(current_hash(config) == old_hash, "gateway_drift")
        candidate.replace(active)
        try:
            reload_gateway()
            if workers:
                _wait_new_generation(config, workers, timeout)
        except Refusal:
            # Rolling back the file alone would leave the live config uncertain.
            try:
                require(current_hash(config) == new_hash, "gateway_drift")
                _write(root, old).replace(active)
                reload_gateway()
            except (Refusal, OSError):
                raise Refusal("outcome_unknown") from None
            raise
    finally:
        candidate.unlink(missing_ok=True)
    return result


def apply(routes, config, expected_hash=None):
    """Test the complete next configuration before replacing the live file."""
    return _activate(config, render(routes, config).encode(), expected_hash)


def rollback(config, previous, expected_hash):
    """Restore a specific checkpoint only if nobody has advanced the gateway."""
    require(isinstance(previous, str) and re.fullmatch("[a-f0-9]{64}", previous)
            and expected_hash, "invalid_gateway_checkpoint")
    data = _managed(_directory(config) / ("previous-" + previous))
    require(_hash(data) == previous, "invalid_gateway_checkpoint")
    return _activate(config, data, expected_hash)


def _workers(config):
    # Wait for the previous generation to finish all long-lived requests.
    if config.get("kind") == "systemd":
        master = _systemd_target(config, _directory(config))
        rows = command(["ps", "-o", "pid=", "--ppid", str(master)], timeout=10)
        return {
            int(pid) for pid in rows.split() if pid.isdigit()
        }
    cid, _ = _target(config, _directory(config))
    rows = docker("top", cid, "-eo", "pid,args", timeout=10)
    return set(re.findall(r"(?m)^\s*(\d+)\s+nginx: worker process\b", rows))


def _wait_generation(config, old, timeout):
    deadline = time.monotonic() + timeout
    while True:
        current = _workers(config)
        if current and not current.intersection(old):
            return
        require(time.monotonic() < deadline, "drain_timeout")
        time.sleep(0.2)


def _wait_new_generation(config, old, timeout):
    deadline = time.monotonic() + timeout
    while True:
        if _workers(config) - old:
            return
        require(time.monotonic() < deadline, "drain_timeout")
        time.sleep(0.2)


@contextmanager
def drain(config, address):
    """Keep a member out of every route while replacing or restarting it."""
    target = re.escape(_address(address).encode())
    line = rb"(?m)^        server " + target + rb"(?: resolve)? max_fails=1 fail_timeout=10s;$"
    timeout = config.get("drain_timeout", 30)
    require(type(timeout) is int and 0 < timeout <= 300, "invalid_drain_timeout")
    root = _directory(config)
    with _lock(root):
        original = _managed(root / "nginx.conf")
        drained, count = re.subn(line, b"        server 127.0.0.1:1 down;", original)
        before = _hash(original)
        if not count:
            require(b"server " + _address(address).encode() + b" " not in original,
                    "gateway_drift")
            yield
            require(current_hash(config) == before, "gateway_drift")
            return
        old = _workers(config)
        require(old, "gateway_offline")
        result = _switch(root, config, drained, before)
        try:
            _wait_generation(config, old, timeout)
            yield
        finally:
            try:
                workers = _workers(config)
                _switch(root, config, original, result["digest"])
                require(current_hash(config) == before, "gateway_drift")
                _wait_generation(config, workers, timeout)
            except (Refusal, OSError):
                raise Refusal("outcome_unknown") from None
