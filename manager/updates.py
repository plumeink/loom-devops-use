"""Per-component update candidates follow the documented check_updates contract."""

from datetime import datetime, timezone
from pathlib import Path
import re

from providers import oic
from sdk.contract import Refusal, label
from sdk.manifest import inside, manifest, read_document, sha, snapshot


ARTIFACT = re.compile(r"[0-9a-f]{64}")
IMAGE = re.compile(r"sha256:[0-9a-f]{64}")
ENV_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,125}")
REGISTRY_LIMIT = 20
UNRESOLVED = {
    "compose": "candidate_image_unresolved",
    "oiapp": "candidate_package_unresolved",
    "bundle": "candidate_package_unresolved",
}


class CandidateError(Exception):
    """A candidate cannot be reported without guessing."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def revision_digest(site, project, revision):
    """Digest of an approved revision as registered by the site, or None."""
    source = site.get("sources", {}).get(project.get("source")) if project else None
    entry = (source or {}).get("revisions", {}).get(revision)
    if not isinstance(entry, dict) or not isinstance(entry.get("digest"), str):
        return None
    return entry["digest"]


def _condition(code, **details):
    row = {"code": code}
    if details:
        row["details"] = details
    return row


def _version_key(version):
    parts = []
    for part in re.split(r"(\d+)", version):
        if part.isdigit():
            parts.append((0, int(part), ""))
        elif part:
            parts.append((1, 0, part))
    return parts


def _registry_result(origin, candidates, conditions, *, total=None, truncated=False):
    return dict(
        source=origin.get("name") if isinstance(origin, dict) else None,
        candidates=candidates,
        total=len(candidates) if total is None else total,
        truncated=truncated,
        conditions=[dict(code=code) for code in conditions],
    )


def _registry_origin(conf, digest):
    origins = conf.get("registry_releases") if isinstance(conf, dict) else None
    if not isinstance(origins, dict) or not origins:
        return None, None
    origin = origins.get(digest)
    if not isinstance(origin, dict):
        return None, "registry_origin_missing"
    for key in ("name", "package", "publisher", "endpoint", "instance_ref", "instance_id"):
        if not isinstance(origin.get(key), str) or not origin[key]:
            return origin, "registry_origin_invalid"
    return origin, None


def _registry_read(conf, origin):
    read = conf.get("registry_read") if isinstance(conf, dict) else None
    if not isinstance(read, dict):
        return None, "registry_read_not_configured"
    if read.get("url") != origin.get("endpoint"):
        return None, "registry_source_mismatch"
    token = read.get("token_env")
    if (not isinstance(token, str) or not ENV_NAME.fullmatch(token)
            or token == "LOOM_DEVOPS_DATABASE_URL"):
        return None, "registry_read_not_configured"
    try:
        label(read.get("channel"))
    except Refusal:
        return None, "registry_read_not_configured"
    if read.get("ois_id") and read["ois_id"] != origin.get("instance_id"):
        return None, "registry_source_mismatch"
    return dict(read, ois_id=origin["instance_id"]), None


def _registry_query(conf, origin, current):
    read, condition = _registry_read(conf, origin)
    if condition:
        return _registry_result(origin, [], [condition])
    try:
        host = oic.invoke(conf, "get_host")
        platform = host.get("platform") if isinstance(host, dict) else None
        arch = host.get("arch") if isinstance(host, dict) else None
        if not isinstance(platform, str) or not isinstance(arch, str):
            return _registry_result(origin, [], ["registry_target_unavailable"])
        result = oic.instance_call(
            dict(read, ois_id=origin["instance_id"]),
            origin["instance_ref"],
            "registry",
            "list_versions",
            dict(
                name=origin["package"],
                publisher=origin["publisher"],
                platform=platform,
                arch=arch,
                kind="app",
                limit=100,
            ),
        )
    except Refusal as error:
        if error.code == "management_rejected":
            return _registry_result(origin, [], ["registry_rejected"])
        if error.code == "management_not_connected":
            return _registry_result(origin, [], ["registry_not_connected"])
        if error.code == "invalid_management_origin":
            return _registry_result(origin, [], ["registry_read_not_configured"])
        return _registry_result(origin, [], ["registry_unavailable"])
    except (OSError, ValueError, TypeError, KeyError):
        return _registry_result(origin, [], ["registry_unavailable"])
    items = result.get("items") if isinstance(result, dict) else None
    if not isinstance(items, list):
        return _registry_result(origin, [], ["registry_invalid_response"])
    approved = conf.get("releases") if isinstance(conf.get("releases"), dict) else {}
    matching = []
    seen = set()
    deprecated = False
    invalid_metadata = False
    for item in items:
        if not isinstance(item, dict):
            continue
        if (item.get("source") != origin["name"]
                or item.get("name") != origin["package"]
                or item.get("publisher") != origin["publisher"]
                or item.get("kind") != "app"
                or item.get("platform") != platform
                or item.get("arch") != arch):
            continue
        if item.get("deprecated") is True:
            deprecated = True
            continue
        sha = item.get("sha256")
        version = item.get("version")
        size = item.get("size_bytes")
        excluded = isinstance(sha, str) and (
            sha in approved or sha == current or sha in seen
        )
        if (not isinstance(sha, str) or not ARTIFACT.fullmatch(sha)
                or not isinstance(version, str) or not 0 < len(version) <= 128
                or version != version.strip() or "\n" in version
                or type(size) is not int or size <= 0
                or excluded):
            if not excluded:
                invalid_metadata = True
            continue
        seen.add(sha)
        matching.append(dict(
            version=version,
            digest=sha,
            publisher=origin["publisher"],
            platform=platform,
            arch=arch,
        ))
    matching.sort(key=lambda row: _version_key(row["version"]), reverse=True)
    truncated = bool(result.get("next_cursor")) or len(matching) > REGISTRY_LIMIT
    conditions = []
    if invalid_metadata:
        conditions.append("registry_invalid_metadata")
    if deprecated:
        conditions.append("registry_candidate_deprecated")
    if not matching and not deprecated and not invalid_metadata:
        conditions.append("registry_no_candidates")
    if truncated:
        conditions.append("registry_candidates_truncated")
    return _registry_result(
        origin,
        matching[:REGISTRY_LIMIT],
        conditions,
        total=len(matching),
        truncated=truncated,
    )


def _read(root, name):
    try:
        return read_document(inside(root, name))
    except (OSError, RuntimeError, ValueError, AttributeError, TypeError, Refusal):
        return None


def _source(site, project):
    if not isinstance(project, dict):
        return None
    source = site.get("sources", {}).get(project.get("source"))
    return source if isinstance(source, dict) else None


def _verified_root(entry):
    path = entry.get("path")
    expected = entry.get("digest")
    if not isinstance(path, str) or not path:
        raise CandidateError("candidate_unavailable")
    if not isinstance(expected, str) or not ARTIFACT.fullmatch(expected):
        raise CandidateError("candidate_unavailable")
    try:
        root = Path(path).resolve(strict=True)
    except (OSError, RuntimeError):
        raise CandidateError("candidate_unavailable") from None
    try:
        if snapshot(root) != expected:
            raise CandidateError("candidate_snapshot_changed")
    except CandidateError:
        raise
    except (OSError, RuntimeError, ValueError, AttributeError, TypeError, Refusal):
        raise CandidateError("candidate_unavailable") from None
    return root


def _compose_units(root):
    roll = _read(root, "rollout.json")
    if not isinstance(roll, dict) or not isinstance(roll.get("steps"), list):
        raise CandidateError("candidate_unavailable")
    try:
        label(roll.get("project"))
        if sha(inside(root, "compose.yaml")) != roll.get("compose_sha256"):
            raise CandidateError("candidate_unavailable")
    except CandidateError:
        raise
    except (OSError, RuntimeError, ValueError, AttributeError, TypeError, Refusal):
        raise CandidateError("candidate_unavailable") from None
    units = {}
    for step in roll["steps"]:
        if not isinstance(step, dict):
            raise CandidateError("candidate_unavailable")
        name = step.get("service")
        image = step.get("image")
        try:
            label(name)
        except Refusal:
            raise CandidateError("candidate_unavailable") from None
        if name in units:
            raise CandidateError("candidate_unavailable")
        if isinstance(image, str) and IMAGE.fullmatch(image):
            units[name] = dict(kind="compose", digest=image)
    if not units:
        raise CandidateError("candidate_unavailable")
    return units


def _manifest_units(root, project):
    path = project.get("manifest")
    if not isinstance(path, str) or not path:
        raise CandidateError("candidate_unavailable")
    try:
        spec = manifest(root, path, project["project"])
    except (OSError, RuntimeError, ValueError, AttributeError, TypeError, KeyError, Refusal):
        raise CandidateError("candidate_unavailable") from None
    document = spec["document"]
    artifacts = document.get("artifacts")
    units = document.get("units")
    if not isinstance(artifacts, dict) or not isinstance(units, dict):
        raise CandidateError("candidate_unavailable")
    resolved = {}
    for name, unit in units.items():
        if not isinstance(unit, dict) or unit.get("provider") != "oic":
            continue
        artifact = artifacts.get(unit.get("artifact"))
        if not isinstance(artifact, dict):
            continue
        kind = "bundle" if str(artifact.get("package", "")).startswith("bundle:") else "oiapp"
        version = artifact.get("version")
        if isinstance(version, str) and ARTIFACT.fullmatch(version):
            resolved[name] = dict(kind=kind, digest=version)
    return resolved


def candidate_units(site, project, revision):
    """Per-unit digests of an approved revision, read without executing anything.

    Raises CandidateError when the revision, snapshot, or manifest cannot be
    verified. A compose revision reports the pinned image of each service; a
    manifest revision reports the package digest of each OIC unit.
    """
    source = _source(site, project)
    if source is None:
        raise CandidateError("candidate_revision_missing")
    if source.get("project") != project.get("project"):
        raise CandidateError("candidate_unavailable")
    entry = (source or {}).get("revisions", {}).get(revision)
    if not isinstance(entry, dict):
        raise CandidateError("candidate_revision_missing")
    root = _verified_root(entry)
    if source.get("format") == "compose":
        return _compose_units(root)
    return _manifest_units(root, project)


def _window(site, policy):
    name = policy.get("window")
    if not name:
        return None
    window = site.get("windows", {}).get(name)
    if not isinstance(window, list):
        return None
    hour = datetime.now(timezone.utc).hour
    return dict(hours=list(window), open=hour in window)


def component_updates(db, site, deployment, candidate_revision):
    """Rows for every managed unit of the running deployment plus conditions."""
    from manager.api import deployment_units

    _, units = deployment_units(db, site, deployment)
    if not units:
        return []
    info = db.get("project", deployment["project"])
    candidate_error = None
    try:
        candidates = candidate_units(site, info, candidate_revision)
    except CandidateError as error:
        candidates = {}
        candidate_error = error.code
    slot = (
        site.get("environments", {})
        .get(deployment.get("environment", ""), {})
        .get("slots", {})
        .get(deployment.get("name", ""), {})
    )
    configured = slot.get("units") if isinstance(slot.get("units"), dict) else {}
    policy = deployment.get("policy") if isinstance(deployment.get("policy"), dict) else {}
    watch = db.get("monitor", deployment["deployment"], False)
    watch = watch if isinstance(watch, dict) else {}
    quarantined = watch.get("quarantine") if isinstance(watch.get("quarantine"), list) else []
    pending = sorted(
        key
        for key, value in db.pending().items()
        if isinstance(value, dict) and value.get("deployment") == deployment["deployment"]
    )
    window = _window(site, policy)
    auto_update = policy.get("auto_update")
    rows = []
    for name in sorted(units):
        item = units[name]
        kind = item.get("kind")
        digest = item.get("digest")
        resolved = (candidates or {}).get(name)
        candidate = resolved.get("digest") if isinstance(resolved, dict) else None
        conditions = []
        if candidate_error:
            conditions.append(_condition(candidate_error))
        elif candidate is None:
            conditions.append(_condition(UNRESOLVED.get(kind, "candidate_package_unresolved")))
        if candidate is not None and candidate == digest:
            conditions.append(_condition("candidate_matches_current"))
        conf = configured.get(name)
        approved = conf.get("releases") if isinstance(conf, dict) and isinstance(conf.get("releases"), dict) else None
        if (
            kind in ("oiapp", "bundle")
            and candidate is not None
            and not (isinstance(approved, dict) and isinstance(approved.get(candidate), str))
        ):
            conditions.append(_condition("candidate_not_approved_for_unit"))
        if candidate_revision in quarantined:
            conditions.append(_condition("candidate_quarantined"))
        if (isinstance(auto_update, list) and "project" not in auto_update
                and name not in auto_update):
            conditions.append(_condition("component_not_in_auto_update"))
        if window and not window["open"]:
            conditions.append(_condition("outside_maintenance_window"))
        if pending:
            conditions.append(_condition("deployment_busy", operations=pending))
        if slot.get("adopt_only"):
            conditions.append(_condition("slot_adopt_only"))
        blocking = {row["code"] for row in conditions} - {"candidate_matches_current"}
        row = dict(
            component=name,
            kind=kind,
            current=item.get("version"),
            digest=digest,
            source=info.get("source"),
            candidate=candidate,
            change=candidate is not None and candidate != digest,
            stable=not blocking,
            conditions=conditions,
        )
        origin, origin_error = _registry_origin(conf, digest)
        if origin_error:
            row["registry"] = _registry_result(origin, [], [origin_error])
        elif origin:
            row["registry"] = _registry_query(conf, origin, digest)
        rows.append(row)
    return rows
