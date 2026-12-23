"""Prepare a pinned, single-owner local OIC service for the discovery catalog."""

import argparse
import os
from pathlib import Path
import re
import secrets
import shutil
import time

from providers import oic
from sdk.contract import Refusal, compact, label, require
from sdk.manifest import inside, snapshot

PACKAGES = {"registry": "registry", "chat": "loom-chat"}
READ = "search_packages get_package list_versions resolve_package search_bundles get_bundle"
WRITE = "publish_package publish_bundle deprecate_package"
CHAT = ("list_scopes get_scope open_dm send_message get_message read_history create_group "
        "invite_member remove_member set_member_permissions leave_group")


def service(channel, app, credential, actions, *, events=()):
    require(re.fullmatch(r"[A-Z][A-Z0-9_]{0,125}", credential)
            and credential != "LOOM_DEVOPS_DATABASE_URL", "invalid_token_env")

    def member(name, kind):
        return dict(name=name, source=dict(channel=channel, app=app, **{kind: name}))

    item = dict(access=dict(credential_env=credential),
                actions=[member(a, "action") for a in actions.split()])
    if events:
        item["events"] = [member(e, "event") for e in events]
    return item


def _package(kind, source, dest):
    """Copy only the release payload. Never include a checkout, DB or site secret."""
    dest.mkdir()
    if kind == "registry":
        exe = "runtime/oiapp-registry" + (".exe" if os.name == "nt" else "")
        (dest / "runtime").mkdir()
        shutil.copyfile(inside(source, "app.yaml"), dest / "app.yaml")
        shutil.copyfile(inside(source, exe), dest / exe)
        (dest / exe).chmod(0o755)
        require(exe in (dest / "app.yaml").read_text(encoding="utf8"), "invalid_registry_package")
        return
    for name in ("chat.py", "server.py", "schema.sql", "core_db.py", "oiapp/worker.py"):
        shutil.copyfile(inside(source, name), dest / Path(name).name)
    shutil.copyfile(Path(__file__).with_name("chat_runner.py"), dest / "chat_runner.py")
    spec = inside(source, "oiapp/app.yaml").read_text(encoding="utf8")
    command = "[python, -B, -X, utf8, worker.py]"
    require(spec.count(command) == 1, "invalid_chat_package")
    runtime = ["python" if os.name == "nt" else "python3", "-B", "-X", "utf8", "chat_runner.py"]
    (dest / "app.yaml").write_text(spec.replace(command, compact(runtime)), encoding="utf8")


def _path(name):
    path = Path(name).absolute()
    require(path.resolve() == path and path.parent != path, "invalid_path")
    return path


def _chat_secret(token):
    if not token.exists():
        with open(token, "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
            f.write(secrets.token_hex(32) + "\n")
    require(token.is_file() and (os.name == "nt" or token.stat().st_mode & 0o077 == 0)
            and 32 <= token.stat().st_size <= 4096, "official_secret_missing")


def generate(args):
    kind = args.service
    package = PACKAGES[kind]
    env, revision = label(args.environment), label(args.revision)
    project = label(args.project or package)
    source = label(project + "-src")
    name = label(args.slot or project)
    instance = label(args.instance or package)
    svc = label(args.service_name or kind)
    channel = label(args.channel)
    read_env = args.credential_env or ("LOOM_" + kind.upper() + "_SERVICE")
    oic.valid_origin(args.ois)
    out, data, receipts = map(_path, (args.out, args.data_dir, args.receipt_dir))
    paths = (out, data, receipts)
    require(not out.exists() and all(not a.is_relative_to(b) for i, a in enumerate(paths)
            for j, b in enumerate(paths) if i != j), "invalid_path")
    local = dict(binary=str(_path(args.oic)), config=str(_path(args.config)),
                 host=label(args.host), channel=channel, state_dir=str(receipts))
    require(all(Path(local[k]).is_file() for k in ("binary", "config")), "invalid_path")
    if args.user:
        local["user"] = args.user
    services = {}
    if kind == "registry":
        services[svc] = service(channel, instance, read_env, READ)
        cfg = dict(source=label(args.registry_source or env), state_dir=str(data))
        if args.publisher or args.artifact_origin:
            require(args.publisher and args.artifact_origin, "publisher_origin_required")
            for origin in args.artifact_origin:
                oic.valid_origin(origin)
            writer = label(svc + "-publish")
            var = args.publisher_env
            require(read_env != var, "invalid_token_env")
            services[writer] = service(channel, instance, var, WRITE)
            cfg.update(artifact_origins=[x.rstrip("/") for x in args.artifact_origin],
                       publishers={f"consumer:{writer}:{var}": label(args.publisher)})
    else:
        services[svc] = service(channel, instance, read_env, CHAT, events=["message_received"])
        require(type(args.port) is int and 0 < args.port <= 65535, "invalid_port")
        token = _path(args.chat_token_file)
        require(not any(token.is_relative_to(p) for p in paths), "invalid_data_path")
        cfg = dict(operator=f"consumer:{svc}:{read_env}",
                   actor=dict(issuer=label(args.issuer or env), subject=label(args.subject)),
                   port=args.port, deployment=project, view_id=instance,
                   db=str(data / "coverage.sqlite"), token_file=str(token))
    out.mkdir(mode=0o700, parents=True)
    root = out / "source"
    package_dir = root / "package"
    (root / "deploy").mkdir(parents=True)
    _package(kind, Path(args.payload).resolve(strict=True), package_dir)
    pin = snapshot(package_dir)
    spec = dict(version=1, project=project,
                artifacts={kind: dict(kind="oiapp", source="offline", package=package, version=pin)},
                units={kind: dict(provider="oic", artifact=kind)},
                maintenance=dict(on_failure="rollback"))
    (root / "deploy/deployment.yaml").write_text(compact(spec), encoding="utf8")
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    receipts.mkdir(mode=0o700, parents=True, exist_ok=True)
    if kind == "chat":
        _chat_secret(token)
    probe = dict(url=args.ois, token_env=read_env, channel=channel, service=svc)
    probe["timeout_seconds"] = 5
    if args.ca_file:
        ca = _path(args.ca_file)
        require(args.ois.startswith("https://") and ca.is_file(), "invalid_probe_ca")
        probe["ca_file"] = str(ca)
    if args.ois.startswith("https://"):
        for spec in services.values():
            spec["access"]["require_https"] = True
    conf = dict(provider="oic", local=local, instance=instance, package=package,
                releases={pin: str(package_dir / "app.yaml")}, config=cfg)
    slot = dict(project=project, source=source, local_service=kind, consumer=probe,
                capabilities=[kind], data=dict(db=str(data)), units={kind: conf})
    src = dict(project=project, official=kind, current=revision,
               revisions={revision: dict(path=str(root), digest=snapshot(root))})
    patch = dict(sources={source: src}, environments={env: dict(slots={name: slot})})
    (out / "site.patch.json").write_text(compact(patch) + "\n", encoding="utf8")
    (out / "ois.patch.json").write_text(compact(dict(services=services)) + "\n", encoding="utf8")
    return patch


def validate(slot, release):
    kind = slot["local_service"]
    doc = release["spec"]["document"]
    require(kind in PACKAGES and release.get("official") == kind
            and (release["source"], release["project"]) == (slot["source"], slot["project"])
            and release["spec"]["sequence"] == [kind] and set(slot["units"]) == {kind}
            and doc["units"] == {kind: dict(provider="oic", artifact=kind)}
            and set(doc["artifacts"]) == {kind} and not doc.get("endpoints"),
            "official_site_mismatch")
    conf = slot["units"][kind]
    probe = slot["consumer"]
    oic.valid_origin(probe["url"])
    require(probe["channel"] == conf["local"]["channel"] and
            conf["package"] == doc["artifacts"][kind]["package"] == PACKAGES[kind],
            "official_site_mismatch")
    data = _path(slot["data"]["db"])
    cfg = conf["config"]
    if kind == "registry":
        require(str(data) == cfg["state_dir"], "official_site_mismatch")
    else:
        require(str(data / "coverage.sqlite") == cfg["db"]
                and cfg["operator"] == "consumer:" + probe["service"] + ":" + probe["token_env"]
                and not _path(cfg["token_file"]).is_relative_to(data), "official_site_mismatch")


def before_action(site, slot, dep, release, intent):
    validate(slot, release)
    if intent in ("stop", "undeploy"):
        return
    kind = slot["local_service"]
    conf = slot["units"][kind]
    require(dep.get("replicas", 1) == 1 and not dep.get("ingress")
            and site["sources"][slot["source"]].get("official") == kind, "official_site_mismatch")
    data = _path(slot["data"]["db"])
    require(data.is_dir(), "invalid_data_path")
    require(os.environ.get(slot["consumer"]["token_env"]), "official_secret_missing")
    if kind == "chat":
        secret = _path(conf["config"]["token_file"])
        require(secret.is_file() and (os.name == "nt" or secret.stat().st_mode & 0o077 == 0),
                "official_secret_missing")
    for env, record in site["environments"].items():
        for key, other in record.get("slots", {}).items():
            if (env, key) == (dep["environment"], dep["name"]):
                continue
            for path in other.get("data", {}).values():
                path = Path(path).resolve()
                require(not path.is_relative_to(data) and not data.is_relative_to(path),
                        "overlapping_data_paths")
            for unit in other.get("units", {}).values():
                if unit.get("local", {}).get("config") == conf["local"]["config"]:
                    require(unit["package"] != conf["package"] and unit["instance"] != conf["instance"],
                            "official_site_mismatch")


def check_ready(slot):
    """Use the published read API and check its pinned source, including OIS routing."""
    kind = slot["local_service"]
    conf = slot["units"][kind]
    probe = slot["consumer"]
    registry = kind == "registry"
    deadline = time.monotonic() + 10
    while True:
        try:
            result = oic.service_call(probe, probe["service"], conf["instance"],
                                      "search_packages" if registry else "list_scopes",
                                      {"keyword": "", "limit": 1} if registry else {"limit": 1})
            if registry:
                require(result.get("source") == conf["config"]["source"], "official_site_mismatch")
            require(isinstance(result.get("items" if registry else "scopes"), list),
                    "official_site_mismatch")
            return
        except Refusal as exc:
            if exc.code not in ("management_rejected", "outcome_unknown"):
                raise
            require(time.monotonic() < deadline, "official_service_unavailable")
            time.sleep(0.35)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="service", required=True)
    for kind in PACKAGES:
        p = subs.add_parser(kind)
        for key in ("environment", "revision", "oic", "config", "host", "channel", "ois",
                    "out", "payload", "receipt-dir", "data-dir"):
            p.add_argument("--" + key, required=True)
        for key in ("project", "slot", "instance", "service-name", "credential-env", "user", "ca-file"):
            p.add_argument("--" + key)
        if kind == "registry":
            p.add_argument("--registry-source")
            p.add_argument("--publisher")
            p.add_argument("--publisher-env", default="LOOM_REGISTRY_PUBLISH")
            p.add_argument("--artifact-origin", action="append")
        else:
            p.add_argument("--chat-token-file", required=True)
            p.add_argument("--issuer")
            p.add_argument("--subject", default="one")
            p.add_argument("--port", type=int, default=7841)
    try:
        generate(parser.parse_args())
    except Refusal as exc:
        parser.error(exc.code)


if __name__ == "__main__":
    main()
