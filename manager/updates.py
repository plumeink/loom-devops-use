"""Per-component update candidates follow the documented check_updates contract."""

from datetime import datetime, timezone
from pathlib import Path
import re

from sdk.manifest import read_document


ARTIFACT = re.compile(r"(?:sha256:)?[0-9a-f]{64}")
UNRESOLVED = {
    "compose": "candidate_image_unresolved",
    "oiapp": "candidate_package_unresolved",
    "bundle": "candidate_package_unresolved",
}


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


def _read(root, name):
    try:
        return read_document(Path(root) / name)
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def candidate_units(site, project, revision):
    """Per-unit digests of an approved revision, read without executing anything.

    Returns None when the revision or its approved snapshot cannot be read. A
    compose revision reports the pinned image of each service; a manifest
    revision reports the package digest of each OIC unit.
    """
    if revision_digest(site, project, revision) is None:
        return None
    entry = (
        site.get("sources", {})
        .get(project.get("source"), {})
        .get("revisions", {})
        .get(revision)
    )
    root = entry.get("path") if isinstance(entry, dict) else None
    if not isinstance(root, str) or not root:
        return None
    roll = _read(root, "rollout.json")
    if isinstance(roll, dict):
        steps = roll.get("steps")
        if not isinstance(steps, list):
            return None
        units = {}
        for step in steps:
            if not isinstance(step, dict) or not isinstance(step.get("service"), str):
                continue
            image = step.get("image")
            if isinstance(image, str) and ARTIFACT.fullmatch(image):
                units[step["service"]] = dict(kind="compose", digest=image)
        return units or None
    document = _read(root, "app.json")
    if not isinstance(document, dict):
        return None
    artifacts = document.get("artifacts")
    units = document.get("units")
    if not isinstance(artifacts, dict) or not isinstance(units, dict):
        return None
    resolved = {}
    for name, unit in units.items():
        if not isinstance(unit, dict) or unit.get("provider") != "oic":
            continue
        artifact = artifacts.get(unit.get("artifact"))
        if not isinstance(artifact, dict):
            continue
        kind = "bundle" if str(artifact.get("package", "")).startswith("bundle:") else "oiapp"
        digest = artifact.get("version")
        if isinstance(digest, str) and ARTIFACT.fullmatch(digest):
            resolved[name] = dict(kind=kind, digest=digest)
    return resolved or None


def _window(site, policy):
    name = policy.get("window")
    if not name:
        return None
    window = site.get("windows", {}).get(name)
    if not isinstance(window, list):
        return None
    hour = datetime.now(timezone.utc).hour
    return dict(name=name, hours=list(window), open=hour in window)


def component_updates(db, site, deployment, candidate_revision):
    """Rows for every managed unit of the running deployment plus conditions."""
    from manager.api import deployment_units

    _, units = deployment_units(db, site, deployment)
    if not units:
        return []
    info = db.get("project", deployment["project"])
    candidates = candidate_units(site, info, candidate_revision)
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
        if candidates is None:
            unavailable = revision_digest(site, info, candidate_revision) is not None
            conditions.append(_condition("candidate_unavailable" if unavailable else "candidate_revision_missing"))
        elif candidate is None:
            conditions.append(_condition(UNRESOLVED.get(kind, "candidate_package_unresolved")))
        if candidate is not None and candidate == digest:
            conditions.append(_condition("candidate_matches_current"))
        conf = configured.get(name)
        approved = conf.get("releases") if isinstance(conf, dict) and isinstance(conf.get("releases"), dict) else None
        if candidate is not None and not (isinstance(approved, dict) and isinstance(approved.get(candidate), str)):
            conditions.append(_condition("candidate_not_approved_for_unit"))
        if candidate_revision in quarantined:
            conditions.append(_condition("candidate_quarantined"))
        if isinstance(auto_update, list) and name not in auto_update:
            conditions.append(_condition("component_not_in_auto_update"))
        if window and not window["open"]:
            conditions.append(_condition("outside_maintenance_window", window=window["name"]))
        if pending:
            conditions.append(_condition("deployment_busy", operations=pending))
        if slot.get("adopt_only"):
            conditions.append(_condition("slot_adopt_only"))
        blocking = {row["code"] for row in conditions} - {"candidate_matches_current"}
        rows.append(
            dict(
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
        )
    return rows
