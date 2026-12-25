"""Explicit site-owner import of a reviewed Kit rollout. No access to live credentials."""

import argparse
import os
from pathlib import Path

from manager.state import Store, now
from providers.runtime import action, build, config_for, resolve
from sdk.contract import compact, digest, label, loads, new, require
from sdk.manifest import inside, sha, snapshot


def import_maintenance(db, folder, expect, project, current, changed):
    """After Kit has restored traffic and verified a new set of single writers.

    Caller holds leader and atomic throughout handoff. No command here starts a writer.
    A rollback across this checkpoint requires the original offline restore procedure.
    """
    require(
        db.in_transaction
        and current
        and changed
        and len(set(changed)) == len(changed),
        "maintenance_guard_missing",
    )
    return import_bundle(
        db, folder, expect, project, False, maintenance=(current, sorted(changed))
    )


def maintenance_delta(before, after, changed, sequence):
    services = before["services"]
    next_services = after["services"]
    require(
        set(services) == set(next_services)
        and set(changed) <= set(services) - set(sequence),
        "invalid_maintenance_target",
    )
    require({**before, "services": next_services} == after, "topology_changed")
    for name, prior in services.items():
        new_def = next_services[name]
        if name in changed:
            require(
                prior["image"] != new_def["image"]
                and {**prior, "image": new_def["image"]} == new_def,
                "unexpected_maintenance_change",
            )
        else:
            require(prior == new_def, "unexpected_maintenance_change")


def import_bundle(db, folder, expect, project, adopt, maintenance=None):
    root = folder.resolve(strict=True)
    rollfile = inside(root, "rollout.json")
    require(sha(rollfile) == expect, "bundle_digest_mismatch")
    roll = loads(rollfile.read_text(encoding="utf8"))
    require(roll["project"] == label(project), "project_mismatch")
    require(
        {"compose.yaml", "release.lock.json"} <= roll["files"].keys(), "missing_lock"
    )
    for name, value in roll["files"].items():
        require(sha(inside(root, name)) == value, "changed_artifact")
    require(
        set(roll["files"]) | {"rollout.json"} == {f.name for f in root.iterdir()},
        "unexpected_artifact",
    )
    sequence = [s["service"] for s in roll["steps"]]
    spec = loads((root / "compose.yaml").read_text(encoding="utf8"))
    require(
        spec.get("name") == project
        and sequence
        and set(sequence) <= spec["services"].keys(),
        "invalid_sequence",
    )
    protected = {
        name: defn for name, defn in spec["services"].items() if name not in sequence
    }
    retained = {k: v for k, v in spec.items() if k != "services"}
    # A rolling change never upgrades a database or a single-writer service by implication.
    scope = digest([roll.get("state"), protected, retained, sequence])
    env = "host-" + project
    selector = "application"
    ref = "dep-" + digest([env, selector])[:24]
    slot = dict(
        project=project,
        compose=project,
        services=sequence,
        scope=scope,
        adopt_only=True,
        wait=30,
    )
    proposed = dict(path=str(root), digest=snapshot(root))
    cfg = db.path / "site.json"
    site = (
        db.site()
        if cfg.exists()
        else dict(version=1, sources={}, environments={}, grants={})
    )
    require(not db.pending(), "pending_operations")
    old = db.get("deployment", ref, False)
    if old:
        require(
            not adopt and old["project"] == project and old["state"] == "running",
            "not_active",
        )
        previous = site["environments"][env]["slots"][selector]
        source = site["sources"][project]
        require(
            source["format"] == "compose" and source["project"] == project,
            "invalid_binding",
        )
        if maintenance:
            current, changed = maintenance
            require(old["version"] == current and current != expect, "wrong_baseline")
            prior = db.get("release", old["release_id"])
            baseline = source["revisions"][current]
            path = Path(baseline["path"])
            require(
                snapshot(path) == baseline["digest"] == prior["digest"]
                and prior["spec"]["compose"]["state"] == roll["state"]
                and prior["spec"]["compose"]["steps"] == roll["steps"],
                "wrong_baseline",
            )
            maintenance_delta(
                loads(inside(path, "compose.yaml").read_bytes()),
                spec,
                changed,
                sequence,
            )
            for item, value in prior["spec"]["compose"]["files"].items():
                if item not in ("release.lock.json", "compose.yaml"):
                    require(roll["files"].get(item) == value, "changed_runtime")
            previous["scope"] = scope
            source["retired"] = sorted(
                set(source.get("retired", [])) | set(source["revisions"])
            )
        else:
            require(previous.get("scope") == scope, "non_rolling_change")
    else:
        require(
            adopt
            and not maintenance
            and env not in site["environments"]
            and project not in site["sources"]
            and not db.get("project", project, False),
            "explicit_adoption_required",
        )
        source = dict(project=project, format="compose", revisions={})
        site["sources"][project] = source
        site["environments"][env] = dict(slots={selector: slot})
    source["current"] = expect
    source["revisions"][expect] = proposed
    model = dict(project=project, source=project, revision=1, manifest="rollout.json")
    candidate = resolve(site, model, expect)
    config_for(site["environments"][env], selector, candidate)
    if maintenance:
        source["retired"] = [r for r in source["retired"] if r != expect]
    if adopt or maintenance:
        candidate["artifacts"] = build(site, candidate)
        rid = "rel-" + digest(candidate)[:32]
        candidate.update(release_id=rid, created=now())
        dep = dict(
            project=project,
            deployment=ref,
            name=selector,
            environment=env,
            revision=1,
            bindings={},
            versions={rid: {}},
            version=expect,
            state="running",
            release_id=rid,
            policy={},
            policy_revision=0,
            health="healthy",
            observed_at=now(),
        )
        if maintenance:
            dep = dict(
                old,
                revision=old["revision"] + 1,
                versions={rid: old["bindings"]},
                version=expect,
                release_id=rid,
                health="healthy",
                observed_at=now(),
            )
            dep.pop("previous", None)
        for name in sequence:
            action(site, slot, dep, candidate, name, "probe", "adoption")
        op = new("op")
        db.put(
            "operation",
            op,
            dict(
                operation_id=op,
                actor="@local",
                action="maintenance" if maintenance else "adopt",
                status="succeeded",
                deployment=ref,
                environment=env,
                project=project,
                release_id=rid,
                steps=[
                    dict(
                        step="verified_handoff",
                        units=changed,
                        previous=old["release_id"],
                    )
                ]
                if maintenance
                else [],
                created=now(),
                finished=now(),
            ),
        )
        if adopt:
            db.put("project", project, model)
        db.put("release", rid, candidate)
        db.put("deployment", ref, dep)
    tmp = db.path / new("config")
    tmp.write_text(compact(site), encoding="utf8")
    tmp.replace(cfg)
    receipt = dict(deployment=ref, project=project, revision=expect, adopted=adopt)
    if maintenance:
        receipt.update(operation_id=op, release_id=rid, changed=changed)
    return receipt


def rehome_bundle(db, folder, expect, project, environment, selector):
    """Move one adopted Compose deployment without touching its containers."""
    root = folder.resolve(strict=True)
    rollfile = inside(root, "rollout.json")
    require(sha(rollfile) == expect, "bundle_digest_mismatch")
    roll = loads(rollfile.read_text(encoding="utf8"))
    require(roll["project"] == label(project), "project_mismatch")
    for name, value in roll["files"].items():
        require(sha(inside(root, name)) == value, "changed_artifact")
    sequence = [s["service"] for s in roll["steps"]]
    spec = loads((root / "compose.yaml").read_text(encoding="utf8"))
    require(
        spec.get("name") == project
        and sequence
        and set(sequence) <= spec["services"].keys(),
        "invalid_sequence",
    )
    environment = label(environment)
    selector = label(selector)
    require(not db.pending(), "pending_operations")
    site = db.site()
    require(environment in site["environments"], "environment_missing")
    target = site["environments"][environment]
    require(selector not in target.get("slots", {}), "slot_unavailable")
    matches = [
        item
        for item in db.all("deployment").values()
        if item["project"] == project and item["state"] == "running"
    ]
    require(len(matches) == 1, "not_active")
    old = matches[0]
    require(
        old["environment"] != environment or old["name"] != selector,
        "no_change",
    )
    old_env = site["environments"][old["environment"]]
    moved = old_env["slots"][old["name"]]
    require(
        moved.get("adopt_only") is True
        and moved.get("compose") == project
        and moved.get("services") == sequence,
        "not_adopted",
    )
    prior = db.get("release", old["release_id"])
    source = site["sources"].get(project)
    require(
        source
        and source["format"] == "compose"
        and source["project"] == project,
        "invalid_binding",
    )
    candidate = resolve(
        site,
        dict(project=project, source=project, revision=1, manifest="rollout.json"),
        expect,
    )
    require(
        old["version"] == expect
        and source["current"] == expect
        and prior.get("release_id") == old["release_id"]
        and prior.get("digest") == candidate["digest"]
        and prior.get("revision") == candidate["revision"]
        and prior.get("source") == candidate["source"]
        and prior.get("project") == candidate["project"]
        and prior.get("manifest") == candidate["manifest"]
        and prior.get("spec") == candidate["spec"],
        "wrong_baseline",
    )
    artifacts = prior.get("artifacts")
    require(type(artifacts) is dict, "wrong_baseline")
    require(
        old["release_id"] == "rel-" + digest(dict(candidate, artifacts=artifacts))[:32],
        "wrong_baseline",
    )
    old_ref = old["deployment"]
    old_env["slots"].pop(old["name"])
    if (
        old["environment"] != environment
        and not old_env["slots"]
        and set(old_env) == {"slots"}
    ):
        del site["environments"][old["environment"]]
    target.setdefault("slots", {})[selector] = moved
    ref = "dep-" + digest([environment, selector])[:24]
    dep = dict(
        old,
        deployment=ref,
        environment=environment,
        name=selector,
        revision=old["revision"] + 1,
        observed_at=now(),
    )
    op = new("op")
    db.put(
        "operation",
        op,
        dict(
            operation_id=op,
            actor="@local",
            action="adopt",
            status="succeeded",
            deployment=ref,
            environment=environment,
            project=project,
            release_id=old["release_id"],
            steps=[dict(step="relocated_adoption", previous=old_ref)],
            created=now(),
            finished=now(),
        ),
    )
    db.put("deployment", ref, dep)
    db.db.execute(
        "DELETE FROM loom_devops.documents WHERE site_id=%s AND kind='deployment' AND id=%s",
        (db.site_id, old_ref),
    )
    tmp = db.path / new("config")
    tmp.write_text(compact(site), encoding="utf8")
    tmp.replace(db.path / "site.json")
    return dict(
        deployment=ref,
        project=project,
        revision=expect,
        relocated=True,
        previous=old_ref,
    )


if __name__ == "__main__":
    if os.name != "nt":
        os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--expect", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--environment")
    parser.add_argument("--name", default="application")
    parser.add_argument(
        "--rehome",
        action="store_true",
        help="Relocate an adopted Compose deployment without touching containers",
    )
    parser.add_argument(
        "--adopt",
        action="store_true",
        help="Record the current healthy release without restarting",
    )
    params = parser.parse_args()
    from contextlib import closing
    import psycopg

    try:
        with closing(Store(params.state)) as store, store.leader(), store.atomic():
            if params.rehome:
                require(params.environment, "environment_required")
                result = rehome_bundle(
                    store,
                    params.bundle,
                    params.expect,
                    params.project,
                    params.environment,
                    params.name,
                )
            else:
                result = import_bundle(
                    store, params.bundle, params.expect, params.project, params.adopt
                )
        print(compact(result))
    except psycopg.Error:
        raise SystemExit("database_unavailable") from None
