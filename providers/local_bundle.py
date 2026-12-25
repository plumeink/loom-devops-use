"""Control one preassigned OIC Bundle through the local operator interface."""

import re
import time
from pathlib import Path

from providers.local_oic import _absolute, _cli, _hex, _save, _transition_revision
from sdk.contract import Refusal, digest as fingerprint, loads, require
from sdk.manifest import snapshot


def validate(conf, package, digest):
    require(isinstance(conf, dict) and package.startswith("bundle:"), "package_not_approved")
    local = conf.get("local")
    releases = conf.get("releases")
    service = conf.get("service")
    adoption = conf.get("adoption")
    require(
        conf.get("provider") == "oic" and not conf.get("url") and not conf.get("argv")
        and isinstance(local, dict)
        and all(_absolute(local.get(k)) for k in ("binary", "config"))
        and ("state_dir" not in local or _absolute(local["state_dir"]))
        and ("user" not in local or isinstance(local["user"], str)
             and re.fullmatch("[a-zA-Z_][a-zA-Z0-9_.-]{0,127}", local["user"]))
        and conf.get("package") == package
        and re.fullmatch("bundle:[a-z0-9][a-z0-9-]*", package)
        and isinstance(conf.get("instance"), str)
        and re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", conf["instance"])
        and isinstance(service, dict) and isinstance(service.get("name"), str)
        and isinstance(service.get("actions"), list) and service["actions"]
        and isinstance(conf.get("bundle_packages"), list) and conf["bundle_packages"]
        and len(set(conf["bundle_packages"])) == len(conf["bundle_packages"])
        and all(isinstance(name, str) and re.fullmatch("[a-z0-9][a-z0-9-]*", name)
                for name in conf["bundle_packages"])
        and isinstance(conf.get("inputs", {}), dict)
        and isinstance(releases, dict) and _hex(digest)
        and _absolute(releases.get(digest)) and Path(releases[digest]).name == "bundle.yaml",
        "package_not_approved",
    )
    for key in (local.get("host"), local.get("channel")):
        require(isinstance(key, str) and re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", key),
                "bad_reference")
    require(adoption is None or (
        isinstance(adoption, dict) and set(adoption) == {"sha256", "revision"}
        and _hex(adoption["sha256"]) and _hex(adoption["revision"])
    ), "invalid_adoption")


def reconcile(conf, intent, package, digest):
    validate(conf, package, digest)
    require(intent in ("apply", "probe", "start", "stop", "restart"), "unsupported_intent")
    try:
        _reconcile(conf, intent, package, digest)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise Refusal("invalid_provider_response") from None


def _reconcile(conf, intent, package, digest):
    local, instance, service = conf["local"], conf["instance"], conf["service"]
    settings = conf.get("inputs", {})
    releases, packages = conf["releases"], sorted(conf["bundle_packages"])
    source = Path(releases[digest])
    directory = Path(local.get("state_dir", Path(local["config"]).parent / ".loom-devops-oic"))
    slot = fingerprint([local["config"], local["host"], local["channel"], package])
    path = directory / (slot + ".json")
    require(directory.resolve() == directory and not path.is_symlink(), "invalid_path")
    binding = fingerprint([local.get("user"), instance, service, packages, conf.get("inputs", {})])
    record = loads(path.read_bytes()) if path.exists() else {}
    require(not record or record["binding"] == binding, "unexpected_instance")

    def call(*args, **kwargs):
        return _cli(local, *args, **kwargs)

    status = call("status")
    require(status.get("running") and status["service"] == "oic", "provider_offline")
    host = status["status"]
    require(host["host_id"] == local["host"] and host["channel_id"] == local["channel"],
            "unexpected_host")

    def installed():
        return call("inspect", package) is not None

    def package_rows(view):
        rows = view.get("packages")
        require(isinstance(rows, list) and sorted(row.get("name") for row in rows) == packages,
                "unexpected_package")
        return rows

    def check_instance(row):
        declaration = row.get("service")
        require(row.get("instance_id") == instance and row.get("package") in packages
                and row.get("owner") == "local" and _hex(row.get("revision"))
                and isinstance(declaration, dict) and declaration.get("name") == service["name"]
                and set(declaration.get("actions") or []) == set(service["actions"])
                and all(isinstance(row.get(key), bool)
                        for key in ("ready", "registered", "published", "autostart")),
                "unexpected_instance")

    def inspect(transition=False):
        view = call("inspect", package)
        match = next((item for item in record.get("packages", [])
                      if view.get("sha256") == item["sha256"] and item["digest"] in releases), None)
        require(match and view.get("host") == local["host"]
                and view.get("channel") == local["channel"]
                and view.get("bundle") == package.removeprefix("bundle:"), "unexpected_package")
        for row in package_rows(view):
            require(row.get("source") == str(Path(releases[match["digest"]])), "unexpected_package")
        record["packages"] = [match]
        rows = view.get("instances")
        require(isinstance(rows, list) and len(rows) == 1, "unexpected_instance")
        check_instance(rows[0])
        if not transition:
            require(record.get("revision") == rows[0]["revision"], "unexpected_instance")
        return match["digest"], rows[0]

    def change(action, running):
        try:
            row = call("app", action, instance)
        except Refusal:
            # OIC commits the desired state and revision before launching or
            # retiring the worker, so a timeout may follow a real transition.
            _, after = inspect(transition=True)
            previous = record.get("revision")
            if after and after["revision"] != previous:
                require(after["autostart"] is running
                        and after["revision"] == _transition_revision(after, settings, previous),
                        "unexpected_instance")
                record["revision"] = after["revision"]
                _save(path, record)
            raise
        check_instance(row)
        require(row["autostart"] is running, "unexpected_instance")
        record["revision"] = row["revision"]
        _save(path, record)
        return row

    if installed():
        if not record:
            adoption = conf.get("adoption")
            require(adoption and intent == "apply", "explicit_adoption_required")
            view = call("inspect", package)
            rows = view.get("instances")
            require(view.get("sha256") == adoption["sha256"] and isinstance(rows, list)
                    and len(rows) == 1 and source.resolve() == source and source.is_file()
                    and snapshot(source.parent) == digest, "unexpected_package")
            require(view.get("host") == local["host"] and view.get("channel") == local["channel"]
                    and view.get("bundle") == package.removeprefix("bundle:"), "unexpected_package")
            for row in package_rows(view):
                require(row.get("source") == str(source), "unexpected_package")
            check_instance(rows[0])
            require(rows[0]["revision"] == adoption["revision"], "unexpected_instance")
            record.update(binding=binding,
                          packages=[dict(digest=digest, sha256=adoption["sha256"])],
                          revision=adoption["revision"])
            _save(path, record)
        old, row = inspect()
    else:
        require(intent == "apply" and not record, "not_installed")
        require(source.resolve() == source and source.is_file()
                and snapshot(source.parent) == digest, "source_changed")
        receipt = call("install", str(source), settings=conf.get("inputs", {}))
        require(receipt.get("installed") and _hex(receipt.get("sha256")), "install_unverified")
        record.update(binding=binding,
                      packages=[dict(digest=digest, sha256=receipt["sha256"])])
        _, row = inspect(transition=True)
        record["revision"] = row["revision"]
        _save(path, record)
        old = digest

    if old != digest:
        require(intent == "apply", "package_changed")
        require(source.resolve() == source and source.is_file()
                and snapshot(source.parent) == digest, "source_changed")
        plan = call("upgrade", package, str(source), "--dry-run")
        require(_hex(plan.get("sha256")) and plan.get("host") == local["host"]
                and plan.get("channel") == local["channel"]
                and plan.get("bundle") == package.removeprefix("bundle:"), "unexpected_plan")
        for item in package_rows(plan):
            require(item.get("source") == str(source), "unexpected_plan")
        affected = plan.get("instances")
        allowed = conf.get("upgrade_instances")
        require(isinstance(affected, list) and isinstance(allowed, list)
                and instance in allowed and len(allowed) == len(set(allowed))
                and {row.get("instance_id") for row in affected} == set(allowed),
                "unapproved_bundle_instances")
        for item in affected:
            if item.get("owner") == "local" and (item.get("ready") or item.get("autostart")):
                change("stop", False)
        record["packages"] = record["packages"] + [dict(digest=digest, sha256=plan["sha256"])]
        _save(path, record)
        receipt = call("upgrade", package, str(source), "--sha256", plan["sha256"])
        require(receipt.get("installed") and receipt.get("sha256") == plan["sha256"],
                "install_unverified")
        old, row = inspect(transition=True)
        require(old == digest, "package_changed")
        record["revision"] = row["revision"]
        _save(path, record)

    if intent in ("stop", "restart") and (row["ready"] or row["autostart"]):
        row = change("stop", False)
    if intent == "stop":
        return
    if not row["ready"] and intent != "probe":
        row = change("start", True)
    deadline = time.monotonic() + 10
    while True:
        observed, row = inspect()
        require(observed == digest, "package_changed")
        if row["ready"] and row["registered"] and row["published"]:
            return
        require(intent == "probe" or row["autostart"], "service_not_published")
        require(time.monotonic() < deadline, "service_not_published")
        time.sleep(0.2)
