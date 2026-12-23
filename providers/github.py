"""Import a public GitHub snapshot without a checkout, credentials or host hooks."""

from contextlib import closing
import gzip
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
import re
import shutil
import stat
import tarfile
import tempfile
import time
import zlib

from sdk.contract import Refusal, compact, label, require
from sdk.manifest import manifest, snapshot


MAX_DOWNLOAD = 32 << 20
MAX_ARCHIVE = 128 << 20
MAX_ENTRIES = 10000
MAX_SECONDS = 90
MANIFEST = "deployment.yaml"
STATIC = ".loom-static"


def canonical(url):
    """Only repository URLs. Never forward a submitted authority or query."""
    require(isinstance(url, str), "invalid_github_url")
    match = re.fullmatch(
        r"https://github\.com/([a-z0-9][a-z0-9-]{0,38})/([a-z0-9._-]{1,104})/?",
        url, re.ASCII | re.IGNORECASE,
    )
    require(match, "invalid_github_url")
    owner, repo = match.groups()
    repo = re.sub(r"(?i)\.git$", "", repo)
    require(not owner.endswith("-") and "--" not in owner and 0 < len(repo) <= 100
            and repo not in (".", "..") and not repo.lower().endswith(".git"),
            "invalid_github_url")
    return f"https://github.com/{owner}/{repo}"


def _commit(value):
    require(isinstance(value, str) and re.fullmatch("[a-fA-F0-9]{40}", value),
            "invalid_github_revision")
    return value.lower()


def _copy(src, dst, limit, deadline):
    size = 0
    while block := src.read1(65536):
        require(time.monotonic() < deadline, "github_timeout")
        size += len(block)
        require(size <= limit, "github_source_too_large")
        dst.write(block)
    return size


def _download(slug, revision, output, deadline):
    # A direct HTTPS connection has no redirects, ambient proxy or auth handlers.
    try:
        with closing(HTTPSConnection("codeload.github.com", timeout=15)) as conn:
            conn.request("GET", f"/{slug}/tar.gz/{revision or 'HEAD'}",
                         headers={"User-Agent": "Loom-DevOps"})
            with conn.getresponse() as response:
                require(response.status == 200, "github_unavailable")
                length = response.length
                require(length is None or length <= MAX_DOWNLOAD, "github_source_too_large")
                size = _copy(response, output, MAX_DOWNLOAD, deadline)
                require(length is None or size == length, "github_incomplete_download")
    except TimeoutError:
        raise Refusal("github_timeout") from None
    except (HTTPException, OSError):
        raise Refusal("github_unavailable") from None


def _parts(name):
    require(len(name) <= 1024, "invalid_github_path")
    parts = name.split("/")
    require(len(parts) <= 40, "invalid_github_path")
    for part in parts:
        require(
            part and len(part.encode("utf8")) <= 255
            and not part.endswith((".", " "))
            and not re.search(r'[\\:*?"<>|\x00-\x1f\x7f]', part)
            and not re.match(r"(?i)^(?:aux|prn|nul|con|com[1-9]|lpt[1-9])(?:\.|$)", part)
            and part.casefold() not in (".git", MANIFEST, STATIC),
            "invalid_github_path",
        )
    return parts


def _unpack(archive, root, revision, deadline):
    # GitHub's git archive carries the resolved commit in the global PAX header.
    sha = _commit(archive.pax_headers.get("comment"))
    require(revision is None or sha == revision, "github_revision_changed")
    seen = set()
    prefix = None
    for entry in archive:
        require(time.monotonic() < deadline, "github_timeout")
        require(len(seen) < MAX_ENTRIES, "github_source_too_large")
        require(entry.type in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE)
                and not entry.sparse and 0 <= entry.size <= MAX_ARCHIVE,
                "invalid_github_entry")
        parts = _parts(entry.name)
        key = entry.name.casefold()
        if prefix is None:
            prefix = parts[0]
        require(parts[0] == prefix and key not in seen and (len(parts) > 1 or entry.isdir()),
                "invalid_github_path")
        seen.add(key)
        target = root.joinpath(*parts[1:])
        if entry.isdir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(entry) as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst)
            target.chmod(0o755 if entry.mode & 0o111 else 0o644)
    require(any(root.iterdir()), "empty_github_source")
    return sha


def _direct(path):
    info = path.lstat()
    require(not stat.S_ISLNK(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            "invalid_github_path")
    return info


def fetch(url, destination, *, revision=None):
    """Publish a complete tree into an empty or absent site-owned directory."""
    slug = canonical(url).removeprefix("https://github.com/")
    if revision is not None:
        revision = _commit(revision)
    dst = Path(destination)
    deadline = time.monotonic() + MAX_SECONDS
    try:
        if dst.exists() or dst.is_symlink():
            require(stat.S_ISDIR(_direct(dst).st_mode) and not any(dst.iterdir()),
                    "github_destination_not_empty")
        with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
            root = Path(tmp) / "source"
            root.mkdir(mode=0o700)
            with tempfile.TemporaryFile(dir=tmp) as data, tempfile.TemporaryFile(dir=tmp) as raw:
                _download(slug, revision, data, deadline)
                data.seek(0)
                # Bound all inflated bytes, including tar metadata, before parsing.
                with gzip.GzipFile(fileobj=data, mode="rb") as gzip_stream:
                    _copy(gzip_stream, raw, MAX_ARCHIVE, deadline)
                raw.seek(0)
                with tarfile.open(fileobj=raw, mode="r:") as archive:
                    sha = _unpack(archive, root, revision, deadline)
            if dst.exists():
                dst.rmdir()
            root.rename(dst)
            return sha
    except (OSError, EOFError, ValueError, tarfile.TarError, zlib.error, OverflowError, RecursionError):
        raise Refusal("invalid_github_archive") from None


def _docker_port(dockerfile, port):
    # Trusted projects only. Keep this subset small even when a port is supplied.
    # Docker's --network=none applies to RUN, not frontend or image resolution.
    require(0 < dockerfile.stat().st_size <= 1 << 20, "invalid_dockerfile")
    allowed = set(b"from arg copy run env label workdir user entrypoint cmd "
                  b"healthcheck stopsignal shell expose".split())
    stages, exposes, pending = set(), [], bytearray()
    count = 0
    for raw in dockerfile.read_bytes().removeprefix(b"\xef\xbb\xbf").splitlines():
        line = raw.strip()
        if not line or line.startswith(b"#"):
            require(not re.match(rb"(?i)#\s*(syntax|escape)\s*=", line), "unsupported_dockerfile")
            continue
        if line.endswith(b"\\"):
            pending.extend(line[:-1])
            continue
        words = (bytes(pending) + line).lower().split()
        pending.clear()
        op, args = words[0], words[1:]
        require(args and op in allowed, "unsupported_dockerfile")
        if op == b"from":
            stages.add(str(count).encode())
            if len(args) >= 3 and args[-2] == b"as":
                stages.add(args[-1])
            count += 1
            exposes.clear()
        elif op == b"run":
            require(not args[0].startswith(b"--"), "unsupported_dockerfile")
        elif op == b"copy":
            for arg in args:
                if not arg.startswith(b"--"):
                    break
                if arg.startswith(b"--from"):
                    require(arg.removeprefix(b"--from=") in stages, "unsupported_dockerfile")
        elif op == b"expose":
            exposes.extend(args)
    require(count and not pending, "invalid_dockerfile")
    if port is not None:
        return port
    match = len(exposes) == 1 and re.fullmatch(rb"(\d{1,5})(?:/tcp)?", exposes[0])
    require(match, "github_port_required")
    return int(match[1])


def _static(root, image):
    require(isinstance(image, str) and re.fullmatch(
        r"[a-z0-9][a-z0-9._:/-]*(?:@sha256:[0-9a-f]{64}|:(?!latest$)[A-Za-z0-9_][A-Za-z0-9_.-]*)",
        image,
    ), "invalid_static_image")
    # Isolate Docker's build files from repository-controlled ignore rules.
    context = root / STATIC
    context.mkdir()
    shutil.copytree(root, context / "public", ignore=shutil.ignore_patterns(".*"))
    (context / "Dockerfile").write_bytes(
        f"FROM {image}\nCOPY public/ /usr/share/nginx/html/\n".encode()
    )


def prepare(root, project, *, port=None, static_image, allow_dockerfile=False):
    """Create the site's own single-unit manifest inside a fresh imported tree."""
    root = Path(root)
    label(project)
    require(root.is_dir() and stat.S_ISDIR(_direct(root).st_mode), "missing_source")
    for path in root.rglob("*"):
        _parts(path.relative_to(root).as_posix())
        info = _direct(path)
        require(stat.S_ISDIR(info.st_mode) or (stat.S_ISREG(info.st_mode) and info.st_nlink == 1),
                "invalid_github_entry")
    dockerfile = root / "Dockerfile"
    if dockerfile.is_file():
        require(allow_dockerfile is True, "github_dockerfile_disabled")
        kind, build = "dockerfile", "."
        port = _docker_port(dockerfile, port)
    else:
        require((root / "index.html").is_file(), "unsupported_github_project")
        require(port is None or type(port) is int and port == 80, "invalid_port")
        kind, build, port = "static", STATIC, 80
        _static(root, static_image)
    require(type(port) is int and 1 <= port <= 65535, "invalid_port")
    # Site state is private (umask 0077). Set container-readable permissions only
    # inside the build context, preserving executable files for Docker projects.
    for path in (root / build).rglob("*"):
        executable = kind == "dockerfile" and path.stat().st_mode & 0o111
        path.chmod(0o755 if path.is_dir() or executable else 0o644)
    doc = dict(
        version=1, project=project,
        artifacts=dict(web=dict(kind="image", source="project", build=build)),
        units=dict(web=dict(provider="docker", artifact="web")),
        endpoints=dict(web=dict(unit="web", protocol="http", port=port, health="/", default=True)),
        maintenance=dict(on_failure="rollback"),
    )
    with (root / MANIFEST).open("xb") as output:
        output.write(compact(doc).encode())
    manifest(root, MANIFEST, project)
    return dict(kind=kind, port=port, health="/", manifest=MANIFEST, digest=snapshot(root))
