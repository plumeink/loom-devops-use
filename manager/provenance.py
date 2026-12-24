"""Bind verified GitHub sources to immutable artifacts. Metadata only; runtime is untouched."""

import json
import re
import urllib.request
from pathlib import PurePosixPath, PureWindowsPath

from providers import github
from sdk.contract import Refusal, compact, label, new, require
from manager.state import now

COMMIT = re.compile("[0-9a-f]{40}")
ARTIFACT = re.compile(r"(?:sha256:)?[0-9a-f]{64}")
FIELDS = {"digest", "repository", "commit", "version", "source_path", "package_sha256", "note"}


def source_for_project(site, project):
    matches = [
        source
        for source in site.get("sources", {}).values()
        if isinstance(source, dict) and source.get("project") == project
    ]
    return matches[0] if len(matches) == 1 else None


def validate(record):
    """Accept one operator record; the digest is the identity everything else binds to."""
    require(
        isinstance(record, dict)
        and {"digest", "repository"} <= record.keys()
        and record.keys() <= FIELDS,
        "invalid_provenance",
    )
    digest = record["digest"]
    require(isinstance(digest, str) and ARTIFACT.fullmatch(digest), "invalid_artifact_digest")
    item = dict(digest=digest, repository=github.canonical(record["repository"]))
    commit = record.get("commit")
    if commit is not None:
        require(isinstance(commit, str) and COMMIT.fullmatch(commit), "invalid_github_revision")
        item["commit"] = commit
    version = record.get("version")
    if version is not None:
        require(
            isinstance(version, str)
            and 0 < len(version) <= 128
            and version == version.strip()
            and "\n" not in version,
            "invalid_version",
        )
        item["version"] = version
    source_path = record.get("source_path")
    if source_path is not None:
        paths = (PurePosixPath(source_path), PureWindowsPath(source_path)) if isinstance(source_path, str) else ()
        require(
            isinstance(source_path, str)
            and any(path.is_absolute() for path in paths)
            and all(".." not in path.parts for path in paths),
            "invalid_path",
        )
        item["source_path"] = source_path
    package_sha256 = record.get("package_sha256")
    if package_sha256 is not None:
        require(
            isinstance(package_sha256, str) and re.fullmatch("[0-9a-f]{64}", package_sha256),
            "invalid_package_digest",
        )
        item["package_sha256"] = package_sha256
    note = record.get("note")
    if note is not None:
        require(
            isinstance(note, str) and 0 < len(note) <= 256 and note == note.strip()
            and "\n" not in note,
            "invalid_note",
        )
        item["note"] = note
    return item


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def verify_github(item):
    """Resolve the commit through the public API. Any outage or mismatch fails closed."""
    slug = item["repository"].removeprefix("https://github.com/")
    request = urllib.request.Request(
        "https://api.github.com/repos/" + slug + "/commits/" + item["commit"],
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "loom-devops-provenance",
        },
    )
    opener = urllib.request.build_opener(_NoRedirect(), urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=15) as response:
            require(response.status == 200, "github_unavailable")
            body = json.loads(response.read(1 << 20))
    except Refusal:
        raise
    except (OSError, ValueError):
        raise Refusal("github_unavailable") from None
    require(isinstance(body, dict) and body.get("sha") == item["commit"], "github_revision_changed")


def current_artifacts(db, project):
    """Immutable artifacts of the project's running releases, keyed by digest."""
    known = {}
    for dep in db.all("deployment").values():
        if (
            dep.get("project") != project
            or dep.get("state") != "running"
            or not dep.get("release_id")
        ):
            continue
        release = db.get("release", dep["release_id"])
        for value in (release.get("artifacts") or {}).values():
            if isinstance(value, str) and ARTIFACT.fullmatch(value):
                known.setdefault(value, dep["release_id"])
        document = (release.get("spec") or {}).get("document") or {}
        for artifact in (document.get("artifacts") or {}).values():
            value = artifact.get("version") if isinstance(artifact, dict) else None
            if isinstance(value, str) and ARTIFACT.fullmatch(value):
                known.setdefault(value, dep["release_id"])
    return known


def annotate(db, project, records, *, verify=False):
    """Record operator-verified sources for a project's current immutable artifacts.

    Every digest must belong to a running release of the same project, so a stale or
    foreign artifact can never acquire a repository identity here.
    """
    project = label(project)
    require(isinstance(records, dict) and records, "invalid_provenance")
    require(not db.pending(), "pending_operations")
    site = db.base_site()
    source = source_for_project(site, project)
    require(source, "unknown_source")
    known = current_artifacts(db, project)
    require(known, "not_running")
    bound = source.get("provenance")
    require(bound is None or isinstance(bound, dict), "invalid_provenance")
    bound = source.setdefault("provenance", {})
    annotated = []
    for unit, raw in records.items():
        label(unit)
        item = validate(raw)
        require(item["digest"] in known, "artifact_not_current", unit=unit)
        if verify and "commit" in item:
            verify_github(item)
        identity = dict(item, unit=unit, release_id=known[item["digest"]])
        prior = bound.get(item["digest"])
        if prior is not None:
            same_unit = prior.get("unit") == unit and prior.get("release_id") == identity["release_id"]
            stable_fields = ("digest", "repository", "version", "source_path", "package_sha256")
            same_base = same_unit and all(prior.get(k) == item.get(k) for k in stable_fields)
            commit_upgrade = same_base and bool(item.get("commit")) and (
                prior.get("commit") is None or prior.get("commit") == item["commit"]
            )
            require(commit_upgrade, "provenance_conflict")
        record = dict(identity, recorded_at=now())
        bound[item["digest"]] = record
        annotated.append(record)
    tmp = db.path / new("config")
    tmp.write_text(compact(site), encoding="utf8")
    tmp.replace(db.path / "site.json")
    return dict(project=project, annotated=annotated)
