"""Run an operator-bound, single-owner OIApp via the target OIC's published service."""

import json
import os
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from sdk.contract import Refusal, compact, require


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def approved(conf, package, digest):
    base = urlsplit(conf.get("url", ""))
    require(
        base.hostname
        and not (base.query or base.fragment or base.username or base.password)
        and base.path in ("", "/")
        and (
            base.scheme == "https"
            or (base.scheme == "http" and base.hostname in ("127.0.0.1", "::1"))
        ),
        "invalid_management_origin",
    )
    require(
        conf.get("package") == package
        and conf.get("instance")
        and conf.get("channel")
        and conf.get("host")
        and conf.get("token_env")
        and conf.get("service", {}).get("actions")
        and conf["service"].get("name")
        and re.fullmatch("[0-9a-f]{64}", digest)
        and conf.get("releases", {}).get(digest),
        "package_not_approved",
    )


def invoke(conf, action, **args):
    body = dict(
        service="oic-" + conf["host"],
        action=action,
        arguments=args,
        expected_source=dict(channel=conf["channel"], app="oic", action=action),
    )
    key = os.environ.get(conf["token_env"])
    require(key, "management_not_connected")
    request = urllib.request.Request(
        conf["url"].rstrip("/") + "/api/v1/exec",
        compact(body).encode(),
        {"Content-Type": "application/json", "Authorization": "Bearer " + key},
    )
    try:
        client = urllib.request.build_opener(
            NoRedirect(), urllib.request.ProxyHandler({})
        )
        with client.open(request, timeout=45) as response:
            reply = json.loads(response.read(1024 * 1024))
    except urllib.error.HTTPError as error:
        raise Refusal(
            "management_rejected" if 400 <= error.code < 500 else "outcome_unknown"
        ) from None
    except (OSError, ValueError):
        raise Refusal("outcome_unknown") from None
    require(
        isinstance(reply, dict)
        and isinstance(reply.get("result"), dict)
        and not reply.get("error"),
        "management_rejected",
    )
    return reply["result"]


def reconcile(conf, intent, package, digest):
    """Only an entire pre-assigned slot may be replaced. Never remove another package."""
    approved(conf, package, digest)
    instance = conf["instance"]
    service = conf["service"]
    releases = conf["releases"]
    source = releases[digest]

    def call(action, **kwargs):
        return invoke(conf, action, **kwargs)

    def inspect():
        view = call("inspect_app", name=package)
        old = view.get("sha256")
        require(
            old in releases and view.get("source") == releases[old],
            "unexpected_package",
        )
        rows = view.get("instances", [])
        require(
            len(rows) == 1
            and rows[0]["instance_id"] == instance
            and rows[0]["service"]["name"] == service["name"]
            and set(rows[0]["service"]["actions"]) == set(service["actions"]),
            "unexpected_instance",
        )
        return old, rows[0]

    require(
        intent in ("apply", "start", "restart", "probe", "stop", "undeploy"),
        "unsupported_intent",
    )
    found = any(row["name"] == package for row in call("list_apps")["apps"])
    if not found:
        if intent == "undeploy":
            return
        require(intent == "apply", "not_installed")
        plan = call(
            "plan_install",
            source=source,
            sha256=digest,
            instance=dict(name=instance, config=conf.get("config", {})),
            service=service,
        )
        require(
            plan.get("host") == conf["host"]
            and plan.get("channel") == conf["channel"]
            and plan.get("sha256") == digest
            and not plan.get("bundle")
            and [p["name"] for p in plan["packages"]] == [package],
            "unexpected_plan",
        )
        receipt = call("install_app", plan_id=plan["plan_id"])
        require(
            receipt.get("installed") and receipt.get("sha256") == digest,
            "install_unverified",
        )
    old, state = inspect()
    if old != digest:
        require(intent == "apply", "package_changed")
        upgrade = dict(name=package, source=source, sha256=digest)
        plan = call("upgrade_app", **upgrade, dry_run=True)
        require(
            plan["sha256"] == digest
            and [p["name"] for p in plan["packages"]] == [package]
            and all(x["instance_id"] == instance for x in plan["instances"]),
            "unexpected_plan",
        )
        if state["ready"] or state["autostart"]:
            call("stop_instance", instance_id=instance)
        call("upgrade_app", **upgrade)
        old, state = inspect()
        require(old == digest, "package_changed")
    if intent in ("stop", "restart", "undeploy"):
        if state["ready"] or state["autostart"]:
            call("stop_instance", instance_id=instance)
        old, state = inspect()
        require(
            old == digest and not state["ready"] and not state["autostart"],
            "stop_unverified",
        )
        if intent == "undeploy":
            call("remove_instance", instance_id=instance)
            call("uninstall_app", name=package)
            require(
                not any(row["name"] == package for row in call("list_apps")["apps"]),
                "remove_unverified",
            )
            return
        if intent == "stop":
            return
    if not state["ready"] and intent != "probe":
        call("start_instance", instance_id=instance)
    deadline = time.monotonic() + 10
    while True:
        observed, state = inspect()
        require(observed == digest, "package_changed")
        if state["ready"] and state["registered"] and state["published"]:
            return
        require(time.monotonic() < deadline, "service_not_published")
        time.sleep(0.2)
