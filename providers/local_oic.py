"""Control one preassigned package on an existing local OIC through its CLI."""

import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

from sdk.contract import Refusal, compact, digest as fingerprint, loads, require
from sdk.manifest import snapshot


def _hex(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)


def _absolute(value):
    return (
        isinstance(value, str) and "\0" not in value
        and Path(value).is_absolute() and ".." not in Path(value).parts
    )


def validate(conf, package, digest):
    require(isinstance(conf, dict), "package_not_approved")
    local = conf.get("local")
    releases = conf.get("releases")
    require(
        conf.get("provider") == "oic" and not conf.get("url") and not conf.get("argv")
        and isinstance(local, dict)
        and all(_absolute(local.get(k)) for k in ("binary", "config"))
        and ("state_dir" not in local or _absolute(local["state_dir"]))
        and ("user" not in local or isinstance(local["user"], str)
             and re.fullmatch("[a-zA-Z_][a-zA-Z0-9_.-]{0,127}", local["user"]))
        and isinstance(conf.get("config", {}), dict)
        and package == conf.get("package")
        and isinstance(releases, dict) and _hex(digest)
        and _absolute(releases.get(digest)) and Path(releases[digest]).name == "app.yaml",
        "package_not_approved",
    )
    for key in (package, conf.get("instance"), local.get("host"), local.get("channel")):
        require(isinstance(key, str) and re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", key),
                "bad_reference")
    for key in (package, conf["instance"]):
        require(len(key) <= 64 and key not in ("oic", "workspace") and not key.startswith("wi_"),
                "bad_reference")
    adoption = conf.get("adoption")
    require(adoption is None or (
        isinstance(adoption, dict)
        and set(adoption) == {"sha256", "revision"}
        and _hex(adoption["sha256"])
        and _hex(adoption["revision"])
    ), "invalid_adoption")


def _execution(local):
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "USERPROFILE", "HOME"}
    options = dict(cwd=Path(local["config"]).parent,
                   env={k: v for k, v in os.environ.items() if k.upper() in allowed})
    if "user" in local:
        require(os.name == "posix", "invalid_oic_user")
        import pwd

        try:
            account = pwd.getpwnam(local["user"])
        except KeyError:
            raise Refusal("invalid_oic_user") from None
        require(account.pw_uid != 0 and os.geteuid() in (0, account.pw_uid), "invalid_oic_user")
        options.update(env={"PATH": "/usr/bin:/bin", "HOME": account.pw_dir}, umask=0o077)
        if os.geteuid() == 0:
            options.update(user=account.pw_uid, group=account.pw_gid, extra_groups=[])
    return options


def _cli(local, *args, settings=None):
    argv = [local["binary"], "--config", local["config"], "--json", "--non-interactive", *args]
    payload = b""
    if settings is not None:
        payload = compact(settings).encode()
        require(len(payload) < 1 << 20, "invalid_input")
        argv.extend(["--input", "-"])
    try:
        result = subprocess.run(
            argv, input=payload, capture_output=True, timeout=35, **_execution(local),
        )
    except subprocess.TimeoutExpired:
        raise Refusal("outcome_unknown") from None
    except OSError:
        raise Refusal("provider_offline") from None
    if result.returncode:
        if args[0] == "inspect" and _not_installed(result.stderr, args[1]):
            return None
        # The CLI wraps loopback errors in one generic code. Only this exact
        # negative lookup proves an instance name is free, including stopped apps.
        if args[:2] == ("app", "inspect") and loads(result.stderr).get("error") == {
            "code": "OIC_CLI_ERROR", "message": 'local control: {"error":"instance not found"}',
        }:
            return None
        raise Refusal("provider_failed")
    result = loads(result.stdout)
    require(isinstance(result, dict), "invalid_provider_response")
    return result


def _not_installed(raw, package):
    """Accept only the CLI's exact negative package/bundle lookup."""
    kind = "bundle" if package.startswith("bundle:") else "package"
    expected = {
        "code": "OIC_CLI_ERROR",
        "message": f'local control: {{"error":"NOT_FOUND: {kind} not installed"}}',
    }
    try:
        return loads(raw).get("error") == expected
    except (ValueError, TypeError, Refusal):
        return False


def _save(path, record):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(compact(record).encode())
    try:
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def _transition_revision(row, settings, previous):
    """Only for ambiguous CLI failures. Reproduce OIC's deviceInstance JSON
    (instances.go) and hashValue (management.go). Any mismatch fails closed.
    """
    state = dict(name=row["instance_id"], package=row["package"], owner="local", autostart=False)
    if settings:
        state["config"] = loads(compact(settings))  # Go sorts map keys, not struct fields.
    if exports := row.get("exports"):
        state["exports"] = {}
        if exports.get("instance_ref"):
            state["exports"]["instance_ref"] = exports["instance_ref"]
        state["exports"]["actions"] = exports["actions"]

    def revision(running, prior):
        state.update(autostart=running, revision=prior)
        raw = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
        for char in "<>&\u2028\u2029":
            raw = raw.replace(char, "\\u%04x" % ord(char))
        return hashlib.sha256(raw.encode()).hexdigest()

    if not previous:
        previous = revision(False, "")
        if not row["autostart"]:
            return previous
    return revision(row["autostart"], previous)


def reconcile(conf, intent, package, digest):
    validate(conf, package, digest)
    require(intent in ("apply", "probe", "start", "stop", "restart", "undeploy"),
            "unsupported_intent")
    try:
        _reconcile(conf, intent, package, digest)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        # Neither CLI diagnostics nor filesystem paths belong in operation history.
        raise Refusal("invalid_provider_response") from None


def _reconcile(conf, intent, package, digest):
    local, instance = conf["local"], conf["instance"]
    releases, settings = conf["releases"], conf.get("config", {})
    source = Path(releases[digest])
    directory = Path(local.get("state_dir", Path(local["config"]).parent / ".loom-devops-oic"))
    slot = fingerprint([local["config"], local["host"], local["channel"], package])
    path = directory / (slot + ".json")
    require(directory.resolve() == directory and not path.is_symlink(), "invalid_path")
    binding = fingerprint([local.get("user"), instance, settings])
    record = loads(path.read_bytes()) if path.exists() else {}
    require(not record or record["binding"] == binding, "unexpected_instance")

    def call(*args, **kwargs):
        return _cli(local, *args, **kwargs)

    status = call("status")
    require(status.get("running") and status.get("service") == "oic", "provider_offline")
    host = status.get("status")
    require(isinstance(host, dict)
            and host.get("host_id") == local["host"]
            and host.get("channel_id") == local["channel"], "unexpected_host")

    def installed():
        return call("inspect", package) is not None

    def check_instance(row):
        require(row["instance_id"] == instance and row["package"] == package
                and row["owner"] == "local" and _hex(row["revision"]), "unexpected_instance")

    def recorded(view):
        return next((item for item in record.get("packages", [])
                     if view["sha256"] == item["sha256"]
                     and item["digest"] in releases
                     and view["source"] == str(Path(releases[item["digest"]]))), None)

    def inspect(*, view=None, transition=False):
        view = view or call("inspect", package)
        # A pending install/upgrade may have committed just before a timeout.
        match = recorded(view)
        require(match and view["name"] == package and not view.get("registry"), "unexpected_package")
        record["packages"] = [match]
        rows = view["instances"]
        require(len(rows) <= 1 and view["references"] == ([instance] if rows else []),
                "unexpected_instance")
        row = rows[0] if rows else None
        if rows:
            check_instance(row)
        if not transition:
            require(record.get("revision") == (row["revision"] if row else None), "unexpected_instance")
        return match["digest"], row

    def remove_instance():
        _, target = inspect()
        require(target and not target["autostart"] and not target["ready"], "stop_unverified")
        try:
            call("app", "remove", instance)
        finally:
            _, remaining = inspect(transition=True)
            if not remaining:
                record.pop("revision")
                _save(path, record)
        require(not remaining, "remove_unverified")

    def package_service():
        return call("inspect", package).get("service")

    def change(*args, running, **kwargs):
        # OIC persists autostart and its new revision before launching the
        # worker. A failed launch can therefore leave a recoverable instance.
        try:
            row = call(*args, **kwargs)
        except Refusal:
            _, after = inspect(transition=True)
            previous = record.get("revision")
            if after and after["revision"] != previous:
                require((not previous or after["autostart"] is running)
                        and after["revision"] == _transition_revision(after, settings, previous),
                        "unexpected_instance")
                record["revision"] = after["revision"]
                _save(path, record)
                if not previous and not after["ready"]:
                    if after["autostart"]:
                        change("app", "stop", instance, running=False)
                    remove_instance()
            raise
        check_instance(row)
        require(row["autostart"] is running, "unexpected_instance")
        record["revision"] = row["revision"]
        _save(path, record)
        return row

    old, row = None, None
    if installed():
        view = call("inspect", package)
        match = recorded(view)
        rows = view.get("instances")
        row = rows[0] if isinstance(rows, list) and len(rows) == 1 else None
        stale_revision = record.get("revision") != (row["revision"] if row else None)
        if intent == "apply" and (not record or match is None or stale_revision):
            adoption = conf.get("adoption")
            require(
                adoption and intent == "apply",
                "unexpected_package" if record else "explicit_adoption_required",
            )
            require(view.get("name") == package and not view.get("registry")
                    and view.get("sha256") == adoption["sha256"]
                    and view.get("source") == str(source)
                    and isinstance(rows, list) and len(rows) == 1
                    and view.get("references") == [instance]
                    and source.resolve() == source and source.is_file()
                    and snapshot(source.parent) == digest,
                    "unexpected_package")
            check_instance(rows[0])
            require(rows[0]["revision"] == adoption["revision"], "unexpected_instance")
            record.update(binding=binding,
                          packages=[dict(digest=digest, sha256=adoption["sha256"])],
                          revision=adoption["revision"])
            _save(path, record)
        old, row = inspect(view=view)
    elif intent == "undeploy":
        path.unlink(missing_ok=True)
        return
    else:
        require(intent == "apply" and not record.get("revision"), "not_installed")

    if old != digest:
        require(intent == "apply", "package_changed")
        if not row:
            require(call("app", "inspect", instance) is None, "unexpected_instance")
        require(source.resolve() == source and source.is_file()
                and not directory.resolve().is_relative_to(source.parent), "invalid_path")
        require(snapshot(source.parent) == digest, "source_changed")
        args = ["upgrade", package, str(source)] if old else ["install", str(source)]
        plan = call(*args, "--dry-run")
        sha = plan["sha256"]
        for item in plan["instances"]:
            check_instance(item)
        require(_hex(sha) and plan["host"] == local["host"] and plan["channel"] == local["channel"]
                and not plan["bundle"] and len(plan["packages"]) == 1
                and plan["packages"][0]["name"] == package and plan["packages"][0]["sha256"] == sha
                and plan["packages"][0]["source"] == str(source)
                and (not plan["instances"] or [i["revision"] for i in plan["instances"]]
                     == ([row["revision"]] if row else [])),
                "unexpected_plan")
        require(snapshot(source.parent) == digest, "source_changed")
        if row and row["autostart"]:
            change("app", "stop", instance, running=False)
        record["binding"] = binding
        record["packages"] = (record["packages"] if old else []) + [dict(digest=digest, sha256=sha)]
        _save(path, record)
        result = call(*args, "--sha256", sha)
        require(result["installed"] and result["sha256"] == sha, "install_unverified")
        old, row = inspect(transition=True)
        require(old == digest, "install_unverified")
        if row:
            require(not row["autostart"] and not (row["ready"] or row["registered"]),
                    "stop_unverified")
            record["revision"] = row["revision"]
            _save(path, record)
            if row.get("service") != package_service():
                remove_instance()
                row = None
        _save(path, record)

    if intent in ("stop", "restart", "undeploy"):
        if row and row["autostart"]:
            change("app", "stop", instance, running=False)
            _, row = inspect()
        require(not row or not (row["ready"] or row["autostart"]), "stop_unverified")
        if intent == "undeploy":
            if row:
                remove_instance()
            call("uninstall", package)
            require(not installed(), "remove_unverified")
            path.unlink()
            return
        if intent == "stop":
            return

    if not row:
        require(intent == "apply", "not_installed")
        require(call("app", "inspect", instance) is None, "unexpected_instance")
        change("run", package, "--name", instance, settings=settings, running=True)
    elif intent != "probe" and not row["ready"]:
        change("app", "start", instance, running=True)
    deadline = time.monotonic() + 10
    while True:
        observed, row = inspect()
        require(observed == digest, "package_changed")
        if row["ready"] and row["registered"]:
            return
        require(row["autostart"] and time.monotonic() < deadline, "service_not_registered")
        time.sleep(0.2)
