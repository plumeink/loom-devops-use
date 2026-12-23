"""Resolve only immutable, operator-approved snapshots. Never run a command from a manifest."""

import hashlib
from pathlib import Path

from manager.ingress import validate_endpoints
from sdk.contract import Refusal, digest, fields, label, loads, require, unique


def read_document(path):
    raw = path.read_text(encoding="utf-8-sig")
    require(len(raw) < 2**20, "manifest_too_large")
    if raw.lstrip().startswith("{"):
        return loads(raw)
    try:
        import yaml
    except ImportError:
        raise Refusal("yaml_parser_unavailable") from None

    class Loader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            return unique(self.construct_pairs(node, deep=deep))

        def compose_node(self, parent, index):
            require(not self.check_event(yaml.AliasEvent), "manifest_alias")
            return super().compose_node(parent, index)

    try:
        return yaml.load(raw, Loader)
    except yaml.YAMLError:
        raise Refusal("bad_yaml") from None


def inside(root, relative):
    require(
        isinstance(relative, str)
        and relative
        and not Path(relative).is_absolute()
        and ".." not in Path(relative).parts,
        "invalid_path",
    )
    p = root
    for part in Path(relative).parts:
        p = p / part
        require(
            not p.is_symlink() and not getattr(p, "is_junction", lambda: False)(),
            "invalid_path",
        )
    require(p.resolve().is_relative_to(root.resolve()) and p.exists(), "invalid_path")
    return p


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def snapshot(root):
    require(root.is_dir(), "missing_source")
    paths = {}
    for p in sorted(root.rglob("*")):
        require(
            not p.is_symlink() and not getattr(p, "is_junction", lambda: False)(),
            "invalid_path",
        )
        if not p.is_dir():
            require(p.is_file(), "invalid_path")
            paths[p.relative_to(root).as_posix()] = [p.stat().st_mode & 0o111, sha(p)]
    return digest(paths)


def names(seq):
    require(type(seq) is list and len({label(n) for n in seq}) == len(seq))
    return seq


def order(units):
    remaining = dict(units)
    sequence = []
    while remaining:
        for key, unit in list(remaining.items()):
            if set(unit.get("requires", [])) <= set(sequence):
                sequence.append(key)
                del remaining[key]
                break
        else:
            raise Refusal("cycle_or_missing_unit")
    return sequence


def manifest(root, path, project):
    file = inside(root, path)
    doc = read_document(file)
    fields(doc, "version project artifacts units", "dependencies maintenance endpoints")
    require(
        type(doc["version"]) is int
        and doc["version"] == 1
        and doc["project"] == project,
        "wrong_manifest",
    )
    units, artifacts, deps = doc["units"], doc["artifacts"], doc.get("dependencies", {})
    require(
        type(units) is dict and units and type(artifacts) is dict and type(deps) is dict
    )
    for key, value in artifacts.items():
        label(key)
        fields(value, "kind source", "package version image binary build")
        require(value["source"] in ("registry", "offline", "project"))
        field = {"image": "image", "binary": "binary", "oiapp": "package"}.get(
            value["kind"]
        )
        require(field, "bad_artifact")
        if value["source"] != "project":
            require(
                value.get(field)
                and isinstance(value.get("version"), str)
                and value["version"] not in ("", "latest"),
                "unpinned_version",
            )
        elif field != "package":
            inside(file.parent, value.get("build"))
    templates = {}
    for key, dep in deps.items():
        label(key)
        if dep["kind"] == "environment":
            fields(dep, "kind template mode", "allowed_modes")
            modes = names(dep.get("allowed_modes", [dep["mode"]]))
            require(
                dep["mode"] in modes
                and set(modes) <= {"dedicated", "host", "shared", "external"}
            )
            t = read_document(inside(file.parent, dep["template"]))
            fields(t, "version name provider capabilities", "provision")
            require(t["version"] == 1 and t["provider"] in ("host", "sandbox"))
            names(t["capabilities"])
            if t["provider"] == "host":
                require("provision" not in t and "dedicated" not in modes)
            else:
                require("host" not in modes)
                spec = t.get("provision", {})
                fields(spec, "image", "resources data ready")
                require(artifacts[spec["image"]]["kind"] == "image")
                names(spec.get("ready", []))
                fields(spec.get("resources", {}), "", "cpu memory_mib gpu")
                for n in spec.get("resources", {}).values():
                    require(type(n) is int and n > 0)
                for data, item in spec.get("data", {}).items():
                    label(data)
                    fields(item, "mount retention")
                    require(
                        item["retention"] == "retain"
                        and item["mount"].startswith("/")
                        and ".." not in item["mount"].split("/")
                    )
            templates[key] = t
        else:
            require(dep["kind"] in ("resource", "deployment"))
            fields(
                dep,
                "kind capabilities",
                "ready project version" if dep["kind"] == "deployment" else "ready",
            )
            names(dep["capabilities"])
            names(dep.get("ready", []))
            if dep["kind"] == "deployment":
                label(dep["project"])
    for key, unit in units.items():
        label(key)
        fields(unit, "provider artifact", "bindings requires ready")
        require(
            {"oic": "oiapp", "docker": "image", "native": "binary"}.get(
                unit["provider"]
            )
            == artifacts[unit["artifact"]]["kind"],
            "invalid_provider",
        )
        for slot, dep in unit.get("bindings", {}).items():
            label(slot)
            require(dep in deps, "unknown_dependency")
        names(unit.get("requires", []))
        names(unit.get("ready", []))
    validate_endpoints(doc.get("endpoints", {}), units)
    m = doc.get("maintenance", {})
    fields(m, "", "before_update verify on_failure")
    require(m.get("on_failure", "pause") in ("pause", "rollback"))
    for key in ("before_update", "verify"):
        names(m.get(key, []))
    return dict(document=doc, templates=templates, sequence=order(units))


def bindings(spec, overrides, env, deployed, can_reference):
    deps = spec["document"].get("dependencies", {})
    require(set(overrides) <= deps.keys(), "unknown_binding")
    result, totals = {}, {}
    for key, dep in deps.items():
        template = spec["templates"].get(key, {})
        default = dep.get(
            "mode", "shared" if dep["kind"] == "deployment" else "external"
        )
        item = overrides.get(key, env.get("bindings", {}).get(key, dict(mode=default)))
        fields(item, "mode", "ref")
        mode = item["mode"]
        require(
            mode in dep.get("allowed_modes", [default])
            and mode in env.get("modes", ["host"]),
            "mode_denied",
        )
        caps = set(template.get("capabilities", dep.get("capabilities", [])))
        resource = env
        if mode in ("external", "shared"):
            ref = item.get("ref")
            resources = (
                deployed if dep["kind"] == "deployment" else env.get("resources", {})
            )

            def eligible(k, r):
                return (
                    can_reference(k)
                    and r.get("mode", "shared") == mode
                    and caps <= set(r.get("capabilities", []))
                    and r.get("health") == "healthy"
                    and ("project" not in dep or dep["project"] == r.get("project"))
                    and ("version" not in dep or dep["version"] == r.get("version"))
                )

            if not ref:
                raise Refusal(
                    "binding_required",
                    dependency=key,
                    candidates=[
                        {"mode": mode, "ref": k}
                        for k, v in resources.items()
                        if eligible(k, v)
                    ],
                )
            require(
                label(ref) in resources and eligible(ref, resources[ref]),
                "binding_unavailable",
            )
            resource = resources[ref]
        else:
            require("ref" not in item)
        require(
            caps <= set(resource.get("capabilities", [])),
            "missing_capability",
            missing=sorted(caps - set(resource.get("capabilities", []))),
        )
        require(not resource.get("taken_over"), "in_use")
        if mode == "dedicated":
            for name, n in template["provision"].get("resources", {}).items():
                totals[name] = totals.get(name, 0) + n
                require(
                    totals[name] <= env.get("available", {}).get(name, 0),
                    "quota_exceeded",
                    resource=name,
                )
        result[key] = dict(item)
    return result, totals
