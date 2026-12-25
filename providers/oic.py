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
    bundle = package.startswith("bundle:")
    require(
        conf.get("package") == package
        and conf.get("instance")
        and conf.get("channel")
        and conf.get("host")
        and conf.get("token_env")
        and (bundle or (
            isinstance(conf.get("exports", {}).get("actions"), list)
            and conf["exports"]["actions"]
            and set(conf["exports"]) == {"actions"}
        ))
        and (not bundle or (
            conf.get("service", {}).get("actions")
            and conf["service"].get("name")
            and conf.get("bundle_packages")
            and len(set(conf["bundle_packages"])) == len(conf["bundle_packages"])
            and all(re.fullmatch("[a-z0-9][a-z0-9-]*", name) for name in conf["bundle_packages"])
            and isinstance(conf.get("inputs", {}), dict)
            and not conf.get("registry_releases")
        ))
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


def reconcile_bundle(conf, intent, package, digest):
    """Reconcile one approved Bundle without claiming its delegated instances."""
    bundle = package.removeprefix("bundle:")
    instance = conf["instance"]
    service = conf["service"]
    releases = conf["releases"]
    packages = sorted(conf["bundle_packages"])
    source = {"source": releases[digest], "sha256": digest}

    def call(action, **kwargs):
        return invoke(conf, action, **kwargs)

    def rows(view, key, code):
        value = view.get(key)
        require(type(value) is list and all(type(row) is dict for row in value), code)
        return value

    def package_names(view, code):
        members = rows(view, "packages", code)
        require(all(type(row.get("name")) is str for row in members), code)
        return sorted(row["name"] for row in members)

    def service_matches(row):
        declaration = row.get("service")
        return (
            type(declaration) is dict
            and declaration.get("name") == service["name"]
            and type(declaration.get("actions")) is list
            and set(declaration["actions"]) == set(service["actions"])
        )

    def check_plan(plan, upgrade=False):
        require(
            plan.get("host") == conf["host"]
            and plan.get("channel") == conf["channel"]
            and plan.get("sha256") == digest
            and plan.get("bundle") == bundle
            and package_names(plan, "unexpected_plan") == packages,
            "unexpected_plan",
        )
        if not upgrade:
            instances = rows(plan, "instances", "unexpected_plan")
            require(
                len(instances) == 1
                and instances[0].get("name") == instance
                and instances[0].get("package") in packages
                and service_matches(instances[0]),
                "unexpected_plan",
            )
        if upgrade:
            instances = rows(plan, "instances", "unexpected_plan")
            allowed = conf.get("upgrade_instances")
            require(
                type(allowed) is list
                and all(type(name) is str and name for name in allowed)
                and instance in allowed
                and len(allowed) == len(set(allowed))
                and len(instances) == len(allowed)
                and all(
                    type(row.get("instance_id")) is str
                    and row.get("instance_id")
                    and all(type(row.get(key)) is bool for key in ("ready", "autostart"))
                    for row in instances
                )
                and {row.get("instance_id") for row in instances} == set(allowed)
                and all(row.get("package") in packages for row in instances),
                "unapproved_bundle_instances",
            )
            manager = next(row for row in instances if row["instance_id"] == instance)
            require(service_matches(manager), "unexpected_plan")
        return instances

    def inspect():
        view = call("inspect_app", name=package)
        old = view.get("sha256")
        require(
            old in releases
            and view.get("host") == conf["host"]
            and view.get("channel") == conf["channel"]
            and view.get("bundle") == bundle
            and package_names(view, "unexpected_package") == packages,
            "unexpected_package",
        )
        instances = rows(view, "instances", "unexpected_instance")
        require(
            len(instances) == 1
            and instances[0].get("instance_id") == instance
            and instances[0].get("package") in packages
            and service_matches(instances[0])
            and all(type(instances[0].get(key)) is bool for key in ("ready", "registered", "published", "autostart")),
            "unexpected_instance",
        )
        return old, instances[0]

    found = any(row["name"] == package for row in call("list_apps").get("bundles", []))
    if not found:
        if intent == "undeploy":
            return
        require(intent == "apply", "not_installed")
        plan = call("plan_install", **source, inputs=conf.get("inputs", {}))
        check_plan(plan)
        receipt = call("install_app", plan_id=plan["plan_id"])
        require(receipt.get("installed") and receipt.get("sha256") == digest, "install_unverified")
    old, state = inspect()
    if old != digest:
        require(intent == "apply", "package_changed")
        upgrade = dict(name=package, **source)
        plan = call("upgrade_app", **upgrade, dry_run=True)
        affected = check_plan(plan, upgrade=True)
        for row in affected:
            if row.get("ready") or row.get("autostart"):
                call("stop_instance", instance_id=row["instance_id"])
        call("upgrade_app", **upgrade)
        old, state = inspect()
        require(old == digest, "package_changed")
    if intent in ("stop", "restart", "undeploy"):
        if state["ready"] or state["autostart"]:
            call("stop_instance", instance_id=instance)
        old, state = inspect()
        require(old == digest and not state["ready"] and not state["autostart"], "stop_unverified")
        if intent == "undeploy":
            call("remove_instance", instance_id=instance)
            call("uninstall_app", name=package)
            require(
                not any(row["name"] == package for row in call("list_apps").get("bundles", [])),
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


def reconcile(conf, intent, package, digest):
    """Only an entire pre-assigned slot may be replaced. Never remove another package."""
    approved(conf, package, digest)
    require(
        intent in ("apply", "start", "restart", "probe", "stop", "undeploy"),
        "unsupported_intent",
    )
    if package.startswith("bundle:"):
        return reconcile_bundle(conf, intent, package, digest)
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
