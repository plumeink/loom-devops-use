"""Per-component update candidates follow the documented check_updates contract."""

from datetime import datetime, timezone
from pathlib import Path
import re

from sdk.contract import Refusal, label
from sdk.manifest import inside, manifest, read_document, sha, snapshot


ARTIFACT = re.compile(r"[0-9a-f]{64}")
IMAGE = re.compile(r"sha256:[0-9a-f]{64}")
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
        if isinstance(auto_update, list) and name not in auto_update:
            conditions.append(_condition("component_not_in_auto_update"))
        if window and not window["open"]:
            conditions.append(_condition("outside_maintenance_window"))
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
