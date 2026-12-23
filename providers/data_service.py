"""Single-writer PostgreSQL and Redis slots owned by the site administrator."""

import argparse
import re
import time
from pathlib import Path

from providers import runtime as rt
from sdk.contract import Refusal, compact, fields, label, require
from sdk.manifest import snapshot

# Only these image families have the on-disk layouts and probes used below.
TAGS = {"postgres": r"17(?:\.[0-9]+)?", "redis": r"7(?:\.[0-9]+){0,2}"}
DATA = {"postgres": "/var/lib/postgresql/data", "redis": "/data"}
SECRET = {"postgres": "/run/pg-password", "redis": "/run/redis.conf"}
PROBE = {
    "postgres": ("pg_isready", "-q", "-h", "127.0.0.1", "-U", "postgres"),
    # The secret is read inside the container only. Require authentication even
    # if a replacement configuration accidentally enables anonymous access.
    "redis": ("sh", "-ec", """
        redis-cli --raw ping 2>&1 | grep -q '^NOAUTH '
        REDISCLI_AUTH=$(awk '$1 == "requirepass" {print $2}' /run/redis.conf)
        test -n "$REDISCLI_AUTH"
        export REDISCLI_AUTH
        redis-cli --raw ping | grep -qx PONG
    """),
}


def document(engine, project, tag):
    require(engine in TAGS and isinstance(tag, str)
            and re.fullmatch(TAGS[engine] + r"(?:-[a-z0-9][a-z0-9.-]*)?", tag),
            "unsupported_database_version")
    return dict(
        version=1, project=label(project),
        artifacts={engine: dict(kind="image", source="offline", image=engine, version=tag)},
        units={engine: dict(provider="docker", artifact=engine)},
        maintenance=dict(on_failure="rollback"),
    )


def _paths(conf, data):
    paths = []
    for value in (data, conf.get("secret_file")):
        # Docker --mount uses CSV and accepts no relative site paths here.
        require(isinstance(value, str) and not re.search(r'[,"\x00-\x1f]', value),
                "invalid_data_path")
        path = Path(value)
        try:
            require(path.is_absolute() and path.parent != path
                    and path.resolve(strict=True) == path, "invalid_data_path")
        except (OSError, RuntimeError):
            raise Refusal("invalid_data_path") from None
        paths.append(path)
    folder, secret = paths
    require(folder.is_dir() and secret.is_file() and not secret.is_relative_to(folder),
            "invalid_data_path")
    return folder, secret


def _network(name):
    require(isinstance(name, str) and len(name) <= 63
            and re.fullmatch("[a-z0-9]+(?:-[a-z0-9]+)*", name), "invalid_data_network")
    return name


def validate(slot, release):
    """Only the generated manifest shape can use a secret or persistent data."""
    engine = slot.get("data_service")
    require(engine in TAGS and release.get("official") == engine
            and slot.get("source") == release["source"]
            and slot.get("project") == release["project"], "data_source_mismatch")
    doc = release["spec"]["document"]
    tag = doc.get("artifacts", {}).get(engine, {}).get("version")
    require(doc == document(engine, slot["project"], tag)
            and release["spec"]["sequence"] == [engine], "invalid_data_manifest")
    fields(slot.get("units"), engine)
    fields(slot.get("data"), "db")
    conf = slot["units"][engine]
    fields(conf, "provider network secret_file")
    require(conf["provider"] == "docker", "invalid_provider")
    _network(conf["network"])
    _paths(conf, slot["data"]["db"])


def _isolated(site, dep, network, data, secret):
    # Do not reuse a bridge delegated to untrusted GitHub projects, even if
    # its allocation is currently idle. Each data slot owns one data tree.
    for pool in site.get("github", {}).values():
        require(all(member["network"] != network for member in pool["slots"]),
                "shared_data_network")
    for environment, env in site["environments"].items():
        for name, peer in env.get("slots", {}).items():
            if (environment, name) == (dep["environment"], dep["name"]):
                continue
            if "data_service" in peer:
                conf = peer["units"][peer["data_service"]]
                require(conf["network"] != network, "shared_data_network")
                require(not Path(conf["secret_file"]).is_relative_to(data),
                        "overlapping_data_paths")
            for other in peer.get("data", {}).values():
                path = Path(other)
                require(not data.is_relative_to(path) and not path.is_relative_to(data)
                        and not secret.is_relative_to(path), "overlapping_data_paths")


def _owned(name, labels, mounts, network):
    row = rt.current(name)
    if not row:
        return None
    actual = row["Config"].get("Labels") or {}
    require(row.get("Name") == "/" + name and re.fullmatch("[a-f0-9]{64}", row.get("Id", ""))
            and all(actual.get(k) == v for k, v in labels.items())
            and actual.get("loom.image") == row["Image"], "foreign_container")
    host = row["HostConfig"]
    require(host["NetworkMode"] == network and not host.get("PortBindings")
            and not host.get("PublishAllPorts")
            and set(row["NetworkSettings"]["Networks"]) == {network}, "data_network_changed")
    found = row["Mounts"]
    require(len(found) == len(mounts) and all(m["Type"] == "bind" for m in found)
            and {m["Destination"]: (m["Source"], m["RW"]) for m in found} == mounts,
            "data_mount_changed")
    return row


def _run(engine, name, labels, mounts, network, image):
    args = ["run", "-d", "--name", name, "--network", network, "--network-alias", engine,
            "--pull", "never", "--security-opt", "no-new-privileges",
            "--restart", "unless-stopped", "--label", "loom.image=" + image]
    for key, value in labels.items():
        args.extend(("--label", key + "=" + value))
    for target, (source, writable) in mounts.items():
        mode = "" if writable else ",readonly"
        args.extend(("--mount", f"type=bind,source={source},target={target}{mode}"))
    if engine == "postgres":
        return rt.docker(*args, "-e", "POSTGRES_PASSWORD_FILE=" + SECRET[engine], image)
    return rt.docker(*args, image, "redis-server", SECRET[engine],
                     "--dir", "/data", "--appendonly", "yes", "--protected-mode", "yes")


def _probe(engine, cid):
    until = time.monotonic() + 60
    while True:
        try:
            rt.docker("exec", cid, *PROBE[engine], timeout=6)
            return
        except Refusal as exc:
            if exc.code != "provider_failed":
                raise
            require(time.monotonic() < until, "health_failed")
            time.sleep(0.5)


def action(site, slot, dep, release, engine, intent):
    validate(slot, release)
    require(intent in ("apply", "start", "restart", "probe", "stop", "undeploy")
            and dep.get("replicas", 1) == 1 and not dep.get("ingress"), "unsupported_data_operation")
    source = site["sources"][release["source"]]
    require(engine == slot["data_service"] == source.get("official") and not source.get("github")
            and source["project"] == dep["project"] == slot["project"], "data_source_mismatch")
    tag = release["spec"]["document"]["artifacts"][engine]["version"]
    image = release["artifacts"][engine]
    require(re.fullmatch(r"sha256:[a-f0-9]{64}", image)
            and site.get("pins", {}).get(engine + ":" + tag) == image, "image_changed")
    conf = slot["units"][engine]
    network = conf["network"]
    data, secret = Path(slot["data"]["db"]), Path(conf["secret_file"])
    _isolated(site, dep, network, data, secret)
    mounts = {DATA[engine]: (str(data), True), SECRET[engine]: (str(secret), False)}
    prefix = re.sub(r"[^a-zA-Z0-9-]", "-", dep["environment"])
    name = prefix + "-" + rt.docker_name(dep["deployment"], engine)
    labels = {"loom.deployment": name, "loom.owner": dep["deployment"],
              "loom.project": dep["project"], "loom.unit": engine}
    row = _owned(name, labels, mounts, network)
    if intent not in ("stop", "undeploy"):
        info = rt.docker("network", "inspect", "--format",
                         "{{.Internal}} {{.Driver}} {{.Name}}", network)
        require(info == "true bridge " + network, "invalid_data_network")
        require(rt.image_id(image) == image, "image_changed")
    if row and (intent in ("stop", "undeploy") or row["Image"] != image):
        require(intent in ("stop", "undeploy", "apply"), "wrong_image")
        if row["State"]["Running"]:
            rt.docker("stop", "--time", "60", row["Id"])
        if intent != "stop":
            rt.docker("rm", row["Id"])
            row = None
    if intent in ("stop", "undeploy"):
        return
    if not row:
        require(intent == "apply", "data_container_missing")
        cid = _run(engine, name, labels, mounts, network, image)
    else:
        cid = row["Id"]
        if intent == "restart":
            rt.docker("restart", "--time", "60", cid)
        elif intent != "probe" and not row["State"]["Running"]:
            rt.docker("start", cid)

    def check_running():
        current = _owned(name, labels, mounts, network)
        require(current and current["Id"] == cid and current["Image"] == image
                and current["State"]["Running"], "health_failed")

    # Check the same container on both sides of the probe. A failed apply is
    # recovered by the standard executor, using the prior release and data.
    check_running()
    _probe(engine, cid)
    check_running()


def generate(args):
    """Write a new immutable source tree and a separate site configuration patch."""
    engine = args.engine
    project, source = label(args.project or engine), label(args.source or engine)
    revision = label(args.revision or args.tag)
    environment, name = label(args.environment), label(args.slot)
    doc = document(engine, project, args.tag)
    require(re.fullmatch(r"sha256:[a-f0-9]{64}", args.image_id), "bad_image")
    conf = dict(provider="docker", network=_network(args.network), secret_file=args.secret_file)
    data, secret = _paths(conf, args.data_dir)
    conf["secret_file"] = str(secret)
    out = Path(args.out).resolve()
    require(not out.is_relative_to(data) and not secret.is_relative_to(out), "invalid_data_path")
    slot = dict(project=project, source=source, data_service=engine, capabilities=[engine],
                units={engine: conf}, data=dict(db=str(data)))
    out.mkdir(parents=True, exist_ok=False)
    root = out / "source"
    (root / "deploy").mkdir(parents=True)
    (root / "deploy" / "deployment.yaml").write_text(compact(doc) + "\n", encoding="utf8")
    revisions = {revision: dict(path=str(root), digest=snapshot(root))}
    if args.image_ref:
        require(re.fullmatch(engine + r"@sha256:[a-f0-9]{64}", args.image_ref), "bad_image")
        revisions[revision]["image_ref"] = args.image_ref
    patch = dict(
        sources={source: dict(project=project, official=engine, current=revision,
                              revisions=revisions)},
        pins={engine + ":" + args.tag: args.image_id},
        environments={environment: dict(slots={name: slot})},
    )
    (out / "site.patch.json").write_text(compact(patch) + "\n", encoding="utf8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", choices=TAGS)
    for flag in ("environment", "slot", "network", "data-dir", "secret-file",
                 "tag", "image-id", "out"):
        parser.add_argument("--" + flag, required=True)
    for flag in ("project", "source", "revision", "image-ref"):
        parser.add_argument("--" + flag)
    args = parser.parse_args()
    try:
        generate(args)
    except Refusal as exc:
        parser.error(exc.code)
    except OSError:
        parser.error("Choose a new writable output directory.")


if __name__ == "__main__":
    main()
