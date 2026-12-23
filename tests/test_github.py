"""Offline GitHub import and the ordinary manifest, replica and build contracts."""

import io
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from providers import github, runtime
from sdk.contract import Refusal
from sdk.manifest import snapshot


URL = "https://github.com/Test-Org/site"
REV = "abcd012345" * 4
IMAGE = "nginx@sha256:" + "e" * 64


def archive(*entries, sha=REV):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz",
                      pax_headers={"comment": sha} if sha else {}) as tar:
        for name, kind in [("site-HEAD/", tarfile.DIRTYPE), *entries]:
            item = tarfile.TarInfo(name)
            item.type = kind
            if item.isreg():
                content = name.encode()
                item.size = len(content)
                tar.addfile(item, io.BytesIO(content))
            else:
                tar.addfile(item)
    return data.getvalue()


class PublicGitHub(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "checkout"
        conn = patch.object(github, "HTTPSConnection")
        self.https = conn.start()
        self.addCleanup(conn.stop)

    def respond(self, data, status=200, length=None):
        response = io.BytesIO(data)
        response.status, response.length = status, length
        self.https.return_value.getresponse.return_value = response

    def test_only_repository_urls_and_commit_ids(self):
        for suffix in ("", "/", ".git", ".git/"):
            self.assertEqual(github.canonical(URL + suffix), URL)
        for url in (
            None, 42, "http://github.com/o/r", "git@github.com:o/r",
            "https://github.com.other.com/o/r", "https://token@github.com/o/r",
            "https://github.com:443/o/r", "https://github.com/o/..",
            "https://github.com/o/%2f", URL + "/tree/main", URL + "?token=x",
            URL + "#fragment", URL + "\n", URL + "\\path",
        ):
            with self.subTest(url=url), self.assertRaisesRegex(Refusal, "invalid_github_url"):
                github.fetch(url, self.root)
        for revision in ("", "HEAD", REV[:7], REV + "/", 42):
            with self.assertRaisesRegex(Refusal, "invalid_github_revision"):
                github.fetch(URL, self.root, revision=revision)
        self.https.assert_not_called()

    def test_direct_codeload_default_and_pinned(self):
        path = "site-HEAD/样式/中文.css"
        content = archive((path, tarfile.REGTYPE), sha=REV.upper())
        for revision in (None, REV.upper()):
            dst = self.root if revision is None else self.base / "existing"
            if revision:
                dst.mkdir()
            self.respond(content, length=len(content))
            self.assertEqual(github.fetch(URL + ".git/", dst, revision=revision), REV)
            self.https.assert_called_with("codeload.github.com", timeout=15)
            self.https.return_value.request.assert_called_with(
                "GET", "/Test-Org/site/tar.gz/" + (REV if revision else "HEAD"),
                headers={"User-Agent": "Loom-DevOps"},
            )
            self.assertEqual((dst / "样式/中文.css").read_bytes(), path.encode())
        with self.assertRaisesRegex(Refusal, "github_destination_not_empty"):
            github.fetch(URL, self.root)
        self.assertEqual(self.https.call_count, 2)

    def test_refuse_redirect_bad_commit_or_corrupt_data(self):
        for payload, status, code in (
            (b"", 302, "github_unavailable"),
            (b"", 404, "github_unavailable"),
            (archive(sha=None), 200, "invalid_github_revision"),
            (archive(sha="a" * 40), 200, "github_revision_changed"),
            (archive(), 200, "empty_github_source"),
            (archive()[:-4], 200, "invalid_github_archive"),
            (b"junk", 200, "invalid_github_archive"),
        ):
            self.respond(payload, status)
            with self.assertRaisesRegex(Refusal, code):
                github.fetch(URL, self.root, revision=REV)
            self.assertEqual(list(self.base.iterdir()), [])
        self.https.return_value.getresponse.side_effect = TimeoutError()
        with self.assertRaisesRegex(Refusal, "github_timeout"):
            github.fetch(URL, self.root)

    def test_download_inflation_entry_and_time_budgets(self):
        payload = archive(("site-HEAD/text", tarfile.REGTYPE))
        self.respond(payload, length=len(payload) + 1)
        with self.assertRaisesRegex(Refusal, "github_incomplete_download"):
            github.fetch(URL, self.root)
        for name in ("MAX_DOWNLOAD", "MAX_ARCHIVE", "MAX_ENTRIES", "MAX_SECONDS"):
            self.respond(payload)
            with self.subTest(name=name), patch.object(github, name, 0), self.assertRaises(Refusal):
                github.fetch(URL, self.root)
            self.assertEqual(list(self.base.iterdir()), [])

    def test_unsafe_members_cannot_escape_or_leave_partial_source(self):
        self.root.mkdir()
        files = [
            (name, tarfile.REGTYPE)
            for name in (
                "different/file", "site-HEAD/../file", "site-HEAD/foo/../../file",
                "/absolute/file", "site-HEAD/dir\\file", "site-HEAD/C:/file",
                "site-HEAD/.git/config", "site-HEAD/deployment.yaml",
                "site-HEAD/.loom-static/Dockerfile", "site-HEAD/INDEX.html",
                "site-HEAD/nul", "site-HEAD/a\x01b", "site-HEAD/bad.",
            )
        ]
        files.extend(("site-HEAD/link", kind) for kind in (
            tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE,
        ))
        for entry in files:
            self.respond(archive(("site-HEAD/index.html", tarfile.REGTYPE), entry))
            with self.subTest(entry=entry), self.assertRaises(Refusal):
                github.fetch(URL, self.root)
            self.assertEqual(list(self.base.iterdir()), [self.root])
            self.assertEqual(list(self.root.iterdir()), [])

    def release(self, info):
        self.assertEqual(info["digest"], snapshot(self.root))
        source = dict(project="example", revisions={REV: dict(path=str(self.root), digest=info["digest"])})
        site = dict(sources=dict(repo=source))
        project = dict(source="repo", manifest=info["manifest"], project="example")
        release = runtime.resolve(site, project, REV)
        self.assertEqual(release["spec"]["sequence"], ["web"])
        self.assertEqual(release["spec"]["document"]["endpoints"], dict(
            web=dict(unit="web", protocol="http", port=info["port"], health="/", default=True)))
        conf = dict(provider="docker", container_port=info["port"], network="test-apps",
                    members=[dict(name="blue", port=18001), dict(name="green", port=18002)])
        slot = dict(project="example", units=dict(web=conf))
        self.assertEqual(runtime.config_for(dict(slots=dict(www=slot)), "www", release), slot)
        return site, release

    def test_static_context_and_manifest_integrity(self):
        self.respond(archive(*[(f"site-HEAD/{name}", tarfile.REGTYPE) for name in
                               ("index.html", ".dockerignore", ".env", "assets/主页.css")]))
        github.fetch(URL, self.root)
        with patch.object(Path, "chmod", autospec=True, side_effect=Path.chmod) as chmod:
            info = github.prepare(self.root, "example", static_image=IMAGE)
        self.assertEqual((info["kind"], info["port"], info["health"]), ("static", 80, "/"))
        site, release = self.release(info)
        context = self.root / release["spec"]["document"]["artifacts"]["web"]["build"]
        chmod.assert_any_call(context / "public", 0o755)
        chmod.assert_any_call(context / "public/assets", 0o755)
        chmod.assert_any_call(context / "public/index.html", 0o644)
        chmod.assert_any_call(context / "public/assets/主页.css", 0o644)
        self.assertEqual((context / "Dockerfile").read_text(),
                         f"FROM {IMAGE}\nCOPY public/ /usr/share/nginx/html/\n")
        files = {p.relative_to(context).as_posix() for p in context.rglob("*") if p.is_file()}
        self.assertEqual(files, {"Dockerfile", "public/index.html", "public/assets/主页.css"})
        (context / "public/index.html").write_text("changed")
        with self.assertRaisesRegex(Refusal, "source_changed"):
            runtime.root_for(site, release)

    def test_dockerfile_requires_opt_in_and_uses_runtime_build(self):
        self.root.mkdir()
        (self.root / "assets").mkdir()
        (self.root / "Dockerfile").write_bytes(
            b"FROM scratch AS base\nEXPOSE 80\nFROM scratch\nCOPY --from=base /file /file\nEXPOSE 8080/tcp\n"
        )
        (self.root / "index.html").touch()
        for value in (False, 1):
            with self.assertRaisesRegex(Refusal, "github_dockerfile_disabled"):
                github.prepare(self.root, "example", static_image=IMAGE, allow_dockerfile=value)
        with patch.object(Path, "chmod", autospec=True, side_effect=Path.chmod) as chmod:
            info = github.prepare(self.root, "example", static_image=None, allow_dockerfile=True)
        chmod.assert_any_call(self.root / "assets", 0o755)
        self.assertEqual((info["kind"], info["port"]), ("dockerfile", 8080))
        site, release = self.release(info)
        with patch.object(runtime, "docker") as docker, patch.object(runtime, "image_id"):
            runtime.build(site, release)
            self.assertEqual(docker.call_args.args[:2], ("build", "--network=none"))
            self.assertEqual(Path(docker.call_args.args[-1]), self.root.resolve())

    def test_unsupported_build_features_rejected_even_with_port_override(self):
        self.root.mkdir()
        for instruction in (
            b"# syntax = other/frontend", b"#escape=\x60", b"ADD https://example.com/file /file",
            b"VOLUME /data", b"ONBUILD RUN true", b"RUN --network=host true",
            b"RUN \\\n  --mount=type=cache,target=/tmp true", b"COPY --from=unknown /file /file",
        ):
            (self.root / "Dockerfile").write_bytes(b"FROM scratch\n" + instruction + b"\n")
            with self.subTest(instruction=instruction):
                with self.assertRaisesRegex(Refusal, "unsupported_dockerfile"):
                    github.prepare(self.root, "example", static_image=None, allow_dockerfile=True, port=8001)
            self.assertFalse((self.root / "deployment.yaml").exists())

    def test_explicit_port_required_when_expose_ambiguous(self):
        self.root.mkdir()
        (self.root / "Dockerfile").write_bytes(b"FROM scratch\nEXPOSE 8001 8002\n")
        for port in (None, 0, 65536, True, "8001"):
            with self.assertRaises(Refusal):
                github.prepare(self.root, "example", static_image=None, allow_dockerfile=True, port=port)
        info = github.prepare(self.root, "example", static_image=None, allow_dockerfile=True, port=8001)
        self.assertEqual(info["port"], 8001)

    def test_refuse_unsupported_sources_and_untrusted_config(self):
        self.root.mkdir()
        with self.assertRaisesRegex(Refusal, "unsupported_github_project"):
            github.prepare(self.root, "example", static_image=IMAGE)
        (self.root / "index.html").touch()
        for image in (None, "nginx", "nginx:latest", IMAGE + "\nRUN anything"):
            with self.assertRaisesRegex(Refusal, "invalid_static_image"):
                github.prepare(self.root, "example", static_image=image)
        with self.assertRaisesRegex(Refusal, "invalid_port"):
            github.prepare(self.root, "example", static_image=IMAGE, port=8080)
        path = self.root / "deployment.yaml"
        path.write_text("foreign")
        with self.assertRaisesRegex(Refusal, "invalid_github_path"):
            github.prepare(self.root, "example", static_image=IMAGE)
        self.assertEqual(path.read_text(), "foreign")

    def test_linked_source_is_refused_before_preparation(self):
        self.root.mkdir()
        external = self.base / "external"
        external.touch()
        (self.root / "index.html").hardlink_to(external)
        with self.assertRaisesRegex(Refusal, "invalid_github_entry"):
            github.prepare(self.root, "example", static_image=IMAGE)
        self.assertEqual(list(self.root.iterdir()), [self.root / "index.html"])
