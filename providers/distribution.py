"""Private, immutable ZIP store and pinned Registry publications for an approved lane."""

import hashlib
import io
import os
from pathlib import Path
import re
import stat
import tempfile
import zipfile

from sdk.contract import Refusal, compact, fields, loads, require
from providers import oic

LIMIT = 1024 * 1024


def regular(path, limit=LIMIT):
    # Only open direct children of an operator-defined, fixed directory.
    mode = path.lstat().st_mode
    require(stat.S_ISREG(mode) and not path.is_symlink(), "invalid_source_file")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    with os.fdopen(os.open(path, flags), "rb") as f:
        info = os.fstat(f.fileno())
        require(
            stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "invalid_source_file"
        )
        blob = f.read(limit + 1)
    require(0 < len(blob) <= limit, "invalid_source_size")
    return blob


def stash(path, data):
    path.parent.mkdir(mode=0o700, exist_ok=True)
    if path.exists():
        require(regular(path) == data, "stored_package_changed")
        return
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def entries(data, proposal):
    require(hashlib.sha256(data).hexdigest() == proposal["sha256"], "digest_mismatch")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        require(
            z.namelist() == ["app.yaml", "worker.py"]
            and not z.comment
            and all(
                i.compress_type == zipfile.ZIP_STORED
                and i.file_size <= LIMIT
                and stat.S_ISREG(i.external_attr >> 16)
                and not i.flag_bits
                and not i.extra
                for i in z.infolist()
            ),
            "invalid_archive",
        )
        manifest, worker = (
            z.read("app.yaml").decode("utf8"),
            z.read("worker.py").decode("utf8"),
        )
    doc = loads(manifest)
    fields(doc, "version app runtime exports actions")
    require(
        type(doc["version"]) is int
        and doc["version"] == 1
        and doc["app"] == dict(code=proposal["package"], version=proposal["version"])
        and doc["runtime"] == dict(command=["python3", "-B", "worker.py"])
        and doc["exports"] == proposal["exports"]
        and type(doc["actions"]) is dict
        and sorted(doc["actions"]) == proposal["exports"]["actions"],
        "unexpected_manifest",
    )
    return {"app.yaml": manifest, "worker.py": worker}


def intake(db, config, request_id):
    name = config["package"]
    directory = Path(config["project_dir"])
    require(
        directory.is_absolute() and not directory.is_symlink(),
        "invalid_project_directory",
    )
    proposal = loads(regular(directory / ("request-" + request_id + ".json"), 65536))
    fields(proposal, "request_id package version sha256 exports action sample")
    fields(proposal["sample"], "input expected")
    require(
        proposal["request_id"] == request_id
        and proposal["package"] == name
        and proposal["exports"] == dict(actions=config["actions"])
        and proposal["action"] == config["action"]
        and type(proposal["sample"]["input"]) is dict
        and isinstance(proposal["version"], str)
        and re.fullmatch("[0-9][A-Za-z0-9_.+-]{0,62}", proposal["version"])
        and isinstance(proposal["sha256"], str)
        and re.fullmatch("[0-9a-f]{64}", proposal["sha256"]),
        "request_out_of_scope",
    )
    filename = proposal["sha256"] + ".zip"
    blob = regular(directory / (name + "-" + filename))
    entries(blob, proposal)
    stash(db.path / "review" / filename, blob)
    return proposal, len(blob)


def approved_blob(db, row):
    path = db.path / "review" / (row["proposal"]["sha256"] + ".zip")
    data = regular(path)
    entries(data, row["proposal"])
    return data


def publish(db, config, row):
    r = config["registry"]
    p = row["proposal"]
    sha = p["sha256"]
    data = approved_blob(db, row)
    stash(db.path / "artifacts" / (sha + ".zip"), data)
    manifest = dict(
        name=p["package"],
        version=p["version"],
        publisher=r["publisher"],
        platform=config["platform"],
        arch=config["arch"],
    )
    ref = dict(store=r["store"], file_id=sha, size_bytes=len(data), sha256=sha)
    artifact = dict(url=row["url"], file_ref=ref)
    # The Registry guarantees exact duplicate publication returns the same
    # release. On a lost response independently resolve the fixed coordinate.
    try:
        oic.instance_call(
            r,
            r["instance_ref"],
            r["instance"],
            "publish_package",
            dict(manifest=manifest, artifact_ref=artifact),
        )
    except Refusal as error:
        if error.code != "outcome_unknown":
            raise
    got = oic.instance_call(
        {**r, "token_env": r["read_token_env"]},
        r["instance_ref"],
        r["instance"],
        "resolve_package",
        dict(**manifest, kind="app"),
    )
    expected = dict(
        **manifest,
        kind="app",
        source=r["source"],
        manifest=manifest,
        sha256=sha,
        size_bytes=len(data),
        deprecated=False,
        **artifact,
    )
    require(all(got.get(k) == v for k, v in expected.items()), "registry_mismatch")
    return manifest


def target(config, rows):
    r, t = config["registry"], config["target"]
    releases, origins = {}, {}
    for row in rows:
        p = row["proposal"]
        sha = p["sha256"]
        releases[sha] = row["url"]
        origins[sha] = dict(
            name=r["name"],
            version=p["version"],
            package=p["package"],
            kind="app",
            publisher=r["publisher"],
            instance_ref=r["instance_ref"],
            endpoint=r["url"],
            instance_id=r["ois_id"],
            size_bytes=row["bytes"],
        )
    return dict(
        **t,
        exports=rows[0]["proposal"]["exports"],
        package=config["package"],
        releases=releases,
        registry_releases=origins,
    )


def verify_host(conf, config):
    view = oic.invoke(conf, "get_host")
    require(
        view.get("host") == conf["host"]
        and view.get("platform") == config["platform"]
        and view.get("arch") == config["arch"],
        "wrong_target",
    )


def probe(conf, row):
    p, check = row["proposal"], row["probe"]
    result = oic.instance_call(
        {**conf, "token_env": conf["consumer_token_env"]},
        oic.instance_ref(conf["channel"], conf["host"], conf["instance"], p["package"]),
        conf["instance"],
        p["action"],
        check["input"],
    )
    require(compact(result) == compact(check["expected"]), "probe_mismatch")
    return result


def artifact_server(root, port):
    """Serve reviewed artifacts only to a private local distribution network."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            try:
                require(re.fullmatch(r"/[0-9a-f]{64}\.zip", self.path))
                blob = regular(root / "artifacts" / self.path[1:])
                require(hashlib.sha256(blob).hexdigest() == self.path[1:65])
            except (Refusal, OSError):
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(len(blob)))
            self.end_headers()
            self.wfile.write(blob)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
