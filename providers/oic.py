"""Run an operator-bound, single-owner OIApp via the target OIC management instance."""

import json
import os
import re
import ssl
from pathlib import Path
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from sdk.contract import Refusal, compact, digest as fingerprint, label, require


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def valid_origin(url):
    base = urlsplit(url)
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


def instance_ref(channel, host, instance, package):
    # OIS binds a registered instance to all four coordinates, including
    # the empty package of a manifest loaded directly by OIC.
    parts = [label(channel), label(host), label(instance), label(package) if package else ""]
    return "inst-" + fingerprint(parts)[:30]


def approved(conf, package, digest):
    valid_origin(conf.get("url", ""))
    require(
        conf.get("package") == package
        and conf.get("instance")
        and conf.get("channel")
        and conf.get("host")
        and conf.get("token_env")
        and isinstance(conf.get("exports", {}).get("actions"), list)
        and conf["exports"]["actions"]
        and set(conf["exports"]) == {"actions"}
        and re.fullmatch("[0-9a-f]{64}", digest)
        and conf.get("releases", {}).get(digest),
        "package_not_approved",
    )


def request_json(conf, path, body=None, method=None):
    valid_origin(conf["url"])
    require(conf["token_env"].upper() != "LOOM_DEVOPS_DATABASE_URL", "invalid_token_env")
    key = os.environ.get(conf["token_env"])
    require(key, "management_not_connected")
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key}
    if conf.get("ois_id"):
        headers["Loom-Expected-Instance"] = conf["ois_id"]
    request = urllib.request.Request(
        conf["url"].rstrip("/") + path,
        compact(body).encode() if body is not None else None,
        headers,
        method=method,
    )
    try:
        handlers = [NoRedirect(), urllib.request.ProxyHandler({})]
        if "ca_file" in conf:
            require(conf["url"].startswith("https://") and Path(conf["ca_file"]).is_absolute(),
                    "invalid_probe_ca")
            tls = ssl.create_default_context(cafile=conf["ca_file"])
            handlers.append(urllib.request.HTTPSHandler(context=tls))
        client = urllib.request.build_opener(*handlers)
        with client.open(request, timeout=conf.get("timeout_seconds", 45)) as response:
            return json.loads(response.read(4 * 1024 * 1024))
    except urllib.error.HTTPError as error:
        raise Refusal(
            "management_rejected" if 400 <= error.code < 500 else "outcome_unknown"
        ) from None
    except (OSError, ValueError):
        raise Refusal("outcome_unknown") from None


def instance_call(conf, ref, app, action, args):
    body = dict(
        instance_ref=ref,
        action=action,
        arguments=args,
        expected_source=dict(channel=conf["channel"], app=app, action=action),
    )
    reply = request_json(conf, "/api/v1/exec", body)
    require(
        isinstance(reply, dict)
        and isinstance(reply.get("result"), dict)
        and not reply.get("error"),
        "management_rejected",
    )
    if conf.get("_receipt"):
        conf["_receipt"](ref, action, reply.get("call_id"), reply["result"])
    return reply["result"]


def invoke(conf, action, **args):
    return instance_call(conf, "oic-" + conf["host"], "oic", action, args)


def reconcile(conf, intent, package, digest):
    """Only an entire pre-assigned slot may be replaced. Never remove another package."""
    approved(conf, package, digest)
    instance = conf["instance"]
    exports = dict(instance_ref=instance, actions=conf["exports"]["actions"])
    releases = conf["releases"]
    source = {"source": releases[digest], "sha256": digest}
    origins = conf.get("registry_releases", {})
    if origins:
        require(digest in origins, "missing_registry_version")
        origin = origins[digest]
        source.update(
            source="/".join([origin["name"], "app", origin["publisher"], package]),
            version=origin["version"],
        )

    def verify_origin(view, sha):
        if origins:
            binding = view.get("registry") or {}
            require(
                sha in origins
                and view.get("version") == origins[sha]["version"]
                and view.get("source") == releases[sha]
                and not binding.get("deprecated")
                and all(binding.get(k) == v for k, v in origins[sha].items()),
                "unexpected_registry_release",
            )

    def call(action, **kwargs):
        return invoke(conf, action, **kwargs)

    def inspect():
        view = call("inspect_app", name=package)
        old = view.get("sha256")
        require(
            old in releases and view.get("source") == releases[old],
            "unexpected_package",
        )
        verify_origin(view, old)
        rows = view.get("instances", [])
        require(
            len(rows) == 1
            and rows[0]["instance_id"] == instance
            and rows[0].get("exports") == exports,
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
            **source,
            instance=dict(name=instance, config=conf.get("config", {})),
        )
        require(
            plan.get("host") == conf["host"]
            and plan.get("channel") == conf["channel"]
            and plan.get("sha256") == digest
            and len(plan.get("instances", [])) == 1
            and plan["instances"][0].get("exports") == exports
            and not plan.get("bundle")
            and [p["name"] for p in plan["packages"]] == [package],
            "unexpected_plan",
        )
        verify_origin(plan["packages"][0], digest)
        receipt = call("install_app", plan_id=plan["plan_id"])
        require(
            receipt.get("installed") and receipt.get("sha256") == digest,
            "install_unverified",
        )
    old, state = inspect()
    if old != digest:
        require(intent == "apply", "package_changed")
        upgrade = dict(name=package, **source)
        plan = call("upgrade_app", **upgrade, dry_run=True)
        require(
            plan["sha256"] == digest
            and plan.get("host") == conf["host"]
            and plan.get("channel") == conf["channel"]
            and [p["name"] for p in plan["packages"]] == [package]
            and [x["instance_id"] for x in plan["instances"]] == [instance],
            "unexpected_plan",
        )
        verify_origin(plan["packages"][0], digest)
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
        require(time.monotonic() < deadline, "instance_not_published")
        time.sleep(0.2)
