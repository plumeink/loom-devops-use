"""Wire contract. CLI, the OI worker and HTTP use the same field sets."""

import hashlib
import json
import re
import uuid


class Refusal(Exception):
    def __init__(self, code, **details):
        super().__init__(code)
        self.code, self.details = code, details


def require(ok, code="invalid_input", **details):
    if not ok:
        raise Refusal(code, **details)


def compact(data):
    return json.dumps(
        data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def digest(value):
    return hashlib.sha256(compact(value).encode()).hexdigest()


def new(prefix):
    return prefix + "-" + uuid.uuid4().hex


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(isinstance(key, str) and key not in result, "invalid_or_duplicate_key")
        result[key] = value
    return result


def loads(raw):
    return json.loads(
        raw, object_pairs_hook=unique, parse_constant=lambda _: require(False)
    )


def label(value):
    require(
        isinstance(value, str)
        and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.@-]{0,126}", value),
        "bad_reference",
    )
    return value


def fields(obj, required="", opt=""):
    require(type(obj) is dict)
    missing = set(required.split()) - obj.keys()
    extra = obj.keys() - set((required + " " + opt).split())
    require(
        not missing and not extra,
        "invalid_fields",
        missing=sorted(missing),
        extra=sorted(extra),
    )


GROUPS = {
    "devops-observe": "discover status history get_operation diagnose preflight",
    "devops-release": "build publish deploy rollback",
    "devops-runtime": "change_runtime set_ingress undeploy",
    "devops-maintenance": "check_updates healthcheck backup prune",
    "devops-admin": "save_project remove_project set_policy restore",
}
ACTION_GROUP = {a: g for g, names in GROUPS.items() for a in names.split()}
CHANGES = {
    "save_project": ("mode project source", "manifest expected_revision"),
    "remove_project": ("project expected_revision", ""),
    "build": ("project revision", ""),
    "publish": (
        "revision",
        "deployment project environment name bindings ingress components",
    ),
    "deploy": ("release_id", "deployment project environment name bindings ingress"),
    "rollback": ("deployment release_id", ""),
    "change_runtime": ("deployment intent", "replicas"),
    "set_ingress": ("deployment", "expected_revision add update remove"),
    "undeploy": ("deployment", ""),
    "set_policy": ("deployment expected_revision changes", ""),
    "backup": ("deployment data", ""),
    "restore": ("deployment data backup_id destination", ""),
    "prune": ("deployment", ""),
}
CALLS = {
    "discover": ("", "kind query project environment limit cursor include_choices"),
    "status": ("target", ""),
    "history": ("target", "kind ref limit cursor"),
    "get_operation": ("", "operation_id plan_ref"),
    "diagnose": ("", "deployment operation_id view since limit cursor"),
    "preflight": ("action input", ""),
    "check_updates": ("deployment", "component"),
    "healthcheck": ("deployment", "incident"),
    **{a: ("plan_ref confirm", "") for a in CHANGES},
}


def check(action, args, preflight=False):
    spec = CHANGES if preflight else CALLS
    require(isinstance(action, str) and action in spec, "unknown_action")
    fields(args, *spec[action])
    for key, value in args.items():
        if key == "target":
            fields(value, "", "deployment project environment")
            require(len(value) == 1)
            label(next(iter(value.values())))
        elif key in ("input", "bindings", "changes"):
            require(type(value) is dict)
        elif key == "components":
            require(type(value) is list and 0 < len(value) <= 64, "invalid_components")
            require(all(type(name) is str for name in value), "invalid_components")
            for name in value:
                label(name)
            require(len(set(value)) == len(value), "duplicate_component")
        elif key in ("ingress", "add", "update", "remove"):
            require(type(value) is list and 0 < len(value) <= 64)
            require(all(type(v) is dict for v in value))
        elif key == "include_choices":
            require(type(value) is bool)
        elif key == "confirm":
            require(value is True, "confirmation_required")
        elif key in ("replicas", "limit", "expected_revision"):
            require(
                type(value) is int and value >= (0 if key == "expected_revision" else 1)
            )
        elif key in ("query", "since", "manifest"):
            require(isinstance(value, str) and 0 < len(value) <= 255)
        else:
            label(value)
    if not preflight:
        if action == "get_operation":
            require(len(args) == 1)
        if action == "preflight":
            check(args["action"], args["input"], True)
        if action == "diagnose":
            require(args.get("deployment") or args.get("operation_id"))
        return
    if action in ("publish", "deploy"):
        require(
            set(args) & {"deployment", "project", "environment", "name"}
            in ({"deployment"}, {"project", "environment", "name"}),
            "bad_target",
        )
    if action == "set_ingress":
        require(set(args) & {"add", "update", "remove"}, "empty_change")
        if "update" in args or "remove" in args:
            require("expected_revision" in args, "revision_required")
    if action == "change_runtime":
        require(args["intent"] in ("start", "stop", "restart", "scale"))
        require(("replicas" in args) == (args["intent"] == "scale"))
    if action == "save_project":
        require(
            args["mode"] in ("create", "update")
            and (args["mode"] == "update") == ("expected_revision" in args)
        )
    if action == "set_policy":
        opts = args["changes"]
        fields(opts, "", "window auto_update checks on_failure")
        require(opts and opts.get("on_failure", "pause") in ("pause", "rollback"))
        for key in ("checks", "auto_update"):
            require(type(opts.get(key, [])) is list)
            for name in opts.get(key, []):
                label(name)
    if action == "restore":
        require(args["destination"] in ("new", "replace"))
