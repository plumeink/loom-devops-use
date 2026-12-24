"""Bounded HTTPS probes. No caller-controlled destinations, redirects or credentials."""

import http.client
import socket
import ssl
from pathlib import Path

from manager.ingress import path
from sdk.contract import Refusal, require


def _request(host, address, target, *, credential=None, ca_file=None, port=443):
    # Keep the approved address fixed even if the DNS answer changes mid-request.
    ctx = ssl.create_default_context(cafile=ca_file)
    conn = http.client.HTTPSConnection(host, timeout=5, context=ctx)
    try:
        with socket.create_connection((address, port), timeout=5) as raw:
            conn.sock = ctx.wrap_socket(raw, server_hostname=host)
            headers = {"Connection": "close", "Cache-Control": "no-cache"}
            if credential:
                headers["Authorization"] = credential
            conn.request("GET", target, headers=headers)
            resp = conn.getresponse()
            return resp.status, resp.getheader("X-Loom-Route"), resp.read(65536)
    except (OSError, http.client.HTTPException):
        raise Refusal("business_not_ready") from None
    finally:
        conn.close()


def business(site, dep, observations):
    policy = site["environments"][dep["environment"]]["ingress"]["projects"][
        dep["project"]
    ]
    for row in observations:
        services = sorted({
            service
            for route in dep["ingress"]
            if not route.get("deny") and route.get("domain") == row["domain"]
            for service in (route.get("service", route.get("endpoint")),)
            if service is not None
        })
        if "services" in row:
            require(set(row["services"]) == set(services), "service_assignment_mismatch")
        edge = site["network"]["edges"][row["edge"]]
        verified = []
        for route in dep["ingress"]:
            if route.get("deny") or route["domain"] != row["domain"]:
                continue
            probe = policy.get("probes", {}).get(
                route["endpoint"], policy.get("probe", {})
            )
            target = probe.get("path", route["path"])
            # A probe is an exact GET target. Keep the final slash of a UI
            # directory without relaxing the route key or following redirects.
            if isinstance(target, str) and len(target) > 1 and target.endswith("/"):
                require(len(target) <= 1024 and not target.endswith("//"), "invalid_ingress_path")
                path(target[:-1])
            else:
                path(target)
            require(
                target == route["path"]
                or target.startswith(route["path"].rstrip("/") + "/"),
                "invalid_probe",
            )
            options = {}
            if edge.get("ca_file"):
                options["ca_file"] = edge["ca_file"]
            if edge.get("tls_port"):
                options["port"] = edge["tls_port"]
            status, actual, body = _request(
                row["sample"], edge["address"], target, **options
            )
            require(actual == route["ingress_id"], "wrong_route")
            if route["access"] == "authenticated":
                require(status == 401, "auth_not_enforced")
                require(probe.get("authorization_file"), "authenticated_probe_missing")
                credential = Path(probe["authorization_file"]).read_bytes().strip()
                require(
                    credential.startswith(b"Basic ")
                    and b"\r" not in credential
                    and b"\n" not in credential
                    and len(credential) <= 4096,
                    "invalid_probe",
                )
                status, actual, body = _request(
                    row["sample"],
                    edge["address"],
                    target,
                    credential=credential,
                    **options,
                )
                require(actual == route["ingress_id"], "wrong_route")
            require(
                status == probe.get("status", 200)
                and probe.get("contains", "").encode() in body,
                "business_not_ready",
            )
            verified.append(dict(
                ingress_id=actual,
                service=route.get("service", route.get("endpoint")),
                status=status,
                path=target,
            ))
        require(verified, "missing_probe")
        row.update(services=services, business="passed", requests=verified)
