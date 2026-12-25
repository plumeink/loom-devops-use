"""Site side adapters. Manifests name capabilities, never host paths or commands."""

import os
import re
import shutil
import ssl
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from providers import oic
from sdk.contract import Refusal, compact, digest, label, loads, require
from sdk.manifest import inside, manifest, sha, snapshot, validate_endpoints


def command(argv, timeout=120, stdin=None):
    try:
        result = subprocess.run(
            argv,
            input=stdin,
            env={k: v for k, v in os.environ.items() if k.upper() != "LOOM_DEVOPS_DATABASE_URL"},
            stdin=None if stdin is not None else subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            text=True,
            encoding="utf8",
            errors="replace",
        )
    except subprocess.TimeoutExpired:
        raise Refusal("outcome_unknown") from None
    except OSError:
        raise Refusal("provider_offline") from None
    require(result.returncode == 0, "provider_failed", exit_code=result.returncode)
    return result.stdout.strip()


def docker(*args, timeout=120):
    return command(["docker", *args], timeout)


def compose_argv():
    try:
        command(["docker", "compose", "version"], timeout=5)
    except Refusal:
        return ["docker-compose"]
    return ["docker", "compose"]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def probe(url, wait=12, *, tls=None):
    parts = urlsplit(url)
    require(
        parts.scheme == ("https" if tls is not None else "http")
        and parts.hostname in ("127.0.0.1", "::1")
        and parts.port
        and not parts.username
        and not parts.password,
        "invalid_probe",
    )
    end = time.monotonic() + min(120, wait)
    handlers = [urllib.request.ProxyHandler({}), NoRedirect]
    if tls is not None:
        require(tls.check_hostname and tls.verify_mode == ssl.CERT_REQUIRED, "invalid_probe_ca")
        handlers.append(urllib.request.HTTPSHandler(context=tls))
    opener = urllib.request.build_opener(*handlers)
    while True:
        try:
            with opener.open(url, timeout=1) as res:
                if 200 <= res.status < 300:
                    return
        except urllib.error.HTTPError as error:
            error.close()
        except OSError:
            pass
        if time.monotonic() >= end:
            raise Refusal("health_failed")
        time.sleep(0.25)


def resolve(site, project, revision):
    source = site["sources"].get(project["source"])
    require(source and source["project"] == project["project"], "unknown_source")
    require(revision not in source.get("retired", []), "offline_restore_required")
    ref = source["revisions"].get(revision)
    require(ref, "unknown_revision")
    root = Path(ref["path"]).resolve(strict=True)
    fingerprint = snapshot(root)
    require(fingerprint == ref["digest"], "source_changed")
    if source.get("format") == "compose":
        roll = loads(inside(root, "rollout.json").read_text(encoding="utf8"))
        require(
            sha(inside(root, "compose.yaml")) == roll["compose_sha256"],
            "compose_changed",
        )
        label(roll["project"])
        seq = [label(step["service"]) for step in roll["steps"]]
        require(seq and len(seq) == len(set(seq)), "bad_rollout")
        for step in roll["steps"]:
            require(
                step.get("url") and re.fullmatch("sha256:[0-9a-f]{64}", step["image"]),
                "unpinned_image",
            )
        spec = dict(
            sequence=seq,
            compose=roll,
            document={
                "maintenance": {"on_failure": "rollback"},
                "endpoints": validate_endpoints(
                    roll.get("endpoints", {}), {label(name): {} for name in seq}
                ),
            },
        )
    else:
        spec = manifest(root, project["manifest"], project["project"])
    release = dict(
        spec=spec,
        digest=fingerprint,
        revision=revision,
        source=project["source"],
        project=project["project"],
        manifest=project["manifest"],
    )
    if source.get("official") in ("registry", "chat") and not source.get("github"):
        release["official"] = source["official"]
    if source.get("official") in ("postgres", "redis") and not source.get("github"):
        release["official"] = source["official"]
        if ref.get("image_ref"):
            require(re.fullmatch(source["official"] + r"@sha256:[a-f0-9]{64}", ref["image_ref"]),
                    "bad_image")
            release["image_ref"] = ref["image_ref"]
    return release


def root_for(site, release):
    source = site["sources"][release["source"]]
    require(
        release["revision"] not in source.get("retired", []), "offline_restore_required"
    )
    rec = source["revisions"][release["revision"]]
    root = Path(rec["path"]).resolve(strict=True)
    require(snapshot(root) == release["digest"], "source_changed")
    return root


def image_id(image):
    result = docker("image", "inspect", "--format", "{{.Id}}", image)
    require(re.fullmatch("sha256:[0-9a-f]{64}", result), "bad_image")
    return result


def composition(root, roll):
    return [
        *compose_argv(),
        "--env-file",
        os.devnull,
        "--project-name",
        roll["project"],
        "-f",
        str(root / "compose.yaml"),
    ]


def build(site, release, only=None):
    root = root_for(site, release)
    spec = release["spec"]
    artifacts = {}
    if "compose" in spec:
        roll = spec["compose"]
        inspected = loads(
            command([*composition(root, roll), "config", "--format", "json"])
        )
        needed = set(spec["sequence"])
        if only is not None:
            require(only and only <= needed, "invalid_components")
            needed = only
        for step in roll["steps"]:
            if step["service"] not in needed:
                continue
            unit = step["service"]
            image = inspected["services"][unit]["image"]
            require(
                image == step["image"] and image_id(image) == image, "image_changed"
            )
            artifacts[unit] = image
    else:
        doc = spec["document"]
        needed = {unit["artifact"] for unit in doc["units"].values()}
        if only is not None:
            require(only and only <= needed, "invalid_components")
            needed = only
        for name in sorted(needed):
            item = doc["artifacts"][name]
            if item["kind"] == "image":
                if item["source"] == "project":
                    path = inside(
                        inside(root, release["manifest"]).parent, item["build"]
                    )
                    tag = "loom-managed:" + digest([release["digest"], name])[:32]
                    docker(
                        "build",
                        "--network=none",
                        "--label",
                        "loom.artifact=" + tag,
                        "-t",
                        tag,
                        str(path),
                        timeout=600,
                    )
                    artifacts[name] = image_id(tag)
                else:
                    key = item["image"] + ":" + item["version"]
                    pin = site.get("pins", {}).get(key)
                    image = release.get("image_ref", key) if item["image"] == release.get("official") else key
                    require(pin and image_id(image) == pin, "image_changed")
                    artifacts[name] = pin
            elif item["kind"] == "oiapp" and item.get("source") == "offline":
                require(
                    re.fullmatch("[0-9a-f]{64}", item["version"]),
                    "package_not_approved",
                )
                artifacts[name] = item["version"]
            else:
                # Only trusted site adapters can create native or OIC artefacts.
                desc = site["sources"][release["source"]]
                reply = adapter(
                    desc.get("builder"),
                    "build",
                    dict(
                        revision=release["revision"],
                        artifact=name,
                        source_digest=release["digest"],
                    ),
                )
                require(
                    re.fullmatch("[0-9a-f]{64}", reply.get("digest", "")),
                    "build_unverified",
                )
                artifacts[name] = reply["digest"]
    root_for(site, release)
    return artifacts


def adapter(config, action, payload):
    require(config and config.get("argv"), "provider_not_configured")
    raw = command(
        config["argv"],
        timeout=min(300, config.get("timeout", 60)),
        stdin=compact(dict(action=action, **payload)),
    )
    try:
        reply = loads(raw)
        require(
            isinstance(reply, dict) and reply.get("ok") is True, "provider_rejected"
        )
        return reply
    except ValueError:
        raise Refusal("provider_invalid_response") from None


def _shape(doc, name):
    endpoints = [v for v in doc.get("endpoints", {}).values() if v["unit"] == name]
    require(len(endpoints) == 1, "unique_replica_endpoint_required")
    return endpoints[0]


def config_for(env, ref, release):
    # One site slot has exactly one owner. A second deployment cannot claim it.
    slot = env.get("slots", {}).get(ref)
    require(slot and slot["project"] == release["project"], "slot_unavailable")
    if "data_service" in slot:
        from providers import data_service
        data_service.validate(slot, release)
        return slot
    if "local_service" in slot:
        from providers import official_apps
        official_apps.validate(slot, release)
    spec = release["spec"]
    if "compose" in spec:
        roll = spec["compose"]
        require(
            slot.get("compose") == roll["project"]
            and slot.get("services") == spec["sequence"],
            "topology_changed",
        )
        return slot
    doc = spec["document"]
    checks = set(
        doc.get("maintenance", {}).get("before_update", [])
        + doc.get("maintenance", {}).get("verify", [])
    )
    for name, unit in doc["units"].items():
        conf = slot.get("units", {}).get(name)
        require(
            conf and conf.get("provider") == unit["provider"],
            "provider_not_configured",
            unit=name,
        )
        checks.update(unit.get("ready", []))
        if unit["provider"] == "docker" and "members" in conf:
            from providers import replicas
            replicas.validate(conf, _shape(doc, name))
        elif unit["provider"] == "docker":
            require(
                conf.get("url")
                and 0 < int(conf["port"]) <= 65535
                and 0 < int(conf["container_port"]) <= 65535,
                "probe_missing",
            )
        elif unit["provider"] == "oic" and conf.get("local"):
            from providers import local_bundle, local_oic
            item = doc["artifacts"][unit["artifact"]]
            require(item["source"] == "offline", "package_not_approved")
            provider = local_bundle if item["package"].startswith("bundle:") else local_oic
            provider.validate(conf, item["package"], item["version"])
        elif unit["provider"] == "oic" and conf.get("url"):
            item = doc["artifacts"][unit["artifact"]]
            require(item["source"] == "offline", "package_not_approved")
            oic.approved(conf, item["package"], item["version"])
        else:
            require(conf.get("argv"), "provider_not_configured")
    require(checks <= slot.get("checks", {}).keys(), "probe_missing")
    return slot


def docker_name(deployment, unit):
    return "ld-" + digest([deployment, unit])[:26]


def current(name):
    # Do not change a foreign container that happens to have our expected name.
    rows = docker("ps", "-a", "--filter", "name=^/" + name + "$", "--format", "{{.ID}}")
    if not rows:
        return None
    row = loads(docker("inspect", rows))[0]
    require(
        (row["Config"]["Labels"] or {}).get("loom.deployment") == name,
        "foreign_container",
    )
    return row


def action(site, slot, dep, release, name, intent, key):
    if "data_service" in slot:
        from providers import data_service
        return data_service.action(site, slot, dep, release, name, intent)
    spec = release["spec"]
    if "compose" in spec:
        roll = spec["compose"]
        root = root_for(site, release)
        args = composition(root, roll)
        if intent == "stop":
            command([*args, "stop", name])
        elif intent == "undeploy":
            command([*args, "rm", "-s", "-f", name])
        else:
            step = next(s for s in roll["steps"] if s["service"] == name)
            if intent != "probe":
                flags = ["--force-recreate"] if intent == "restart" else []
                command([
                    *args,
                    "up",
                    "-d",
                    "--no-deps",
                    "--no-build",
                    "--pull",
                    "never",
                    "--wait",
                    *flags,
                    name,
                ])
            actual = command([*args, "ps", "-q", name])
            require(
                actual
                and docker("inspect", "-f", "{{.Image}}", actual) == step["image"],
                "wrong_image",
            )
            probe(step["url"], slot.get("wait", 15))
        return
    unit = spec["document"]["units"][name]
    conf = slot["units"][name]
    artifact = release["artifacts"][unit["artifact"]]
    if unit["provider"] == "docker" and "members" in conf:
        from providers import replicas
        replicas.action(site, dep, name, conf, intent, artifact, _shape(spec["document"], name))
    elif unit["provider"] == "docker":
        cname = docker_name(dep["deployment"], name)
        row = current(cname)
        if intent == "stop":
            if row and row["State"]["Running"]:
                docker("stop", cname)
            return
        if intent == "undeploy":
            if row:
                docker("rm", "-f", cname)
            return
        if intent != "probe":
            if row and row["Image"] != artifact:
                docker("rm", "-f", cname)
                row = None
            if not row:
                docker(
                    "run",
                    "-d",
                    "--name",
                    cname,
                    "--label",
                    "loom.deployment=" + cname,
                    "--security-opt",
                    "no-new-privileges",
                    "--pull",
                    "never",
                    "-p",
                    "127.0.0.1:%d:%d" % (conf["port"], conf["container_port"]),
                    artifact,
                )
            elif intent == "restart":
                docker("restart", cname)
            elif not row["State"]["Running"]:
                docker("start", cname)
        row = current(cname)
        require(
            row and row["State"]["Running"] and row["Image"] == artifact, "wrong_image"
        )
        probe(conf["url"], slot.get("wait", 12))
    elif unit["provider"] == "oic" and conf.get("local"):
        from providers import local_bundle, local_oic, official_apps
        item = spec["document"]["artifacts"][unit["artifact"]]
        require(artifact == item["version"], "package_changed")
        if "local_service" in slot:
            official_apps.before_action(site, slot, dep, release, intent)
        provider = local_bundle if item["package"].startswith("bundle:") else local_oic
        provider.reconcile(conf, intent, item["package"], artifact)
        if "local_service" in slot and intent not in ("stop", "undeploy"):
            official_apps.check_ready(slot)
    elif unit["provider"] == "oic" and conf.get("url"):
        item = spec["document"]["artifacts"][unit["artifact"]]
        oic.reconcile(conf, intent, item["package"], artifact)
    else:
        adapter(
            conf,
            intent,
            dict(
                unit=name,
                operation=key,
                deployment=dep["deployment"],
                bindings=dep["bindings"],
                artifact=artifact,
                replicas=dep.get("replicas", 1),
            ),
        )
    if intent not in ("stop", "undeploy"):
        verify(slot, unit.get("ready", []))


def verify(slot, names):
    for name in names:
        probe(slot["checks"][name], slot.get("wait", 12))


def backup(site, slot, dep, data, store, backup_id):
    base = Path(slot["data"][data]).resolve(strict=True)
    require(base.is_dir() and not store.resolve().is_relative_to(base), "invalid_path")
    before = snapshot(base)
    dst = store / backup_id
    shutil.copytree(base, dst, symlinks=True)
    require(snapshot(dst) == before == snapshot(base), "backup_inconsistent")
    return dict(
        backup_id=backup_id,
        deployment=dep["deployment"],
        data=data,
        digest=before,
        release_id=dep["release_id"],
        verified=True,
    )


def restore(slot, record, mode, store, ref):
    source = store / record["backup_id"]
    require(snapshot(source) == record["digest"], "backup_changed")
    if mode == "new":
        dst = store.parent / "isolated" / ref
        shutil.copytree(source, dst, symlinks=True)
        require(snapshot(dst) == record["digest"], "restore_failed")
        return
    live = Path(slot["data"][record["data"]]).resolve(strict=True)
    temp = live.with_name(".restoring-" + ref)
    keep = live.with_name(".retained-" + ref)
    shutil.copytree(source, temp, symlinks=True)
    require(snapshot(temp) == record["digest"], "restore_failed")
    live.rename(keep)
    try:
        temp.rename(live)
    except BaseException:
        keep.rename(live)
        raise
