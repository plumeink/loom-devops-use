"""Read-only catalog links. Host commands and the site database are mocked."""

import subprocess
import threading
import unittest
from contextlib import closing, nullcontext
from http.client import HTTPConnection
from unittest.mock import Mock, patch

from manager import catalog
from manager.api import call
from manager.state import Grant
from sdk.contract import Refusal, compact, loads
from web.server import server_at


class CatalogLinks(unittest.TestCase):
    def setUp(self):
        self.access = dict(actions=["discover", "status"], environments=["team"],
                           catalog_links=["team"])
        self.links = dict(
            db=dict(official="postgres", name="业务数据库", container="private-db"),
            ops=dict(official="oic", name="运维主机", unit="private-ops.service"),
        )
        self.site = dict(grants=dict(reader=self.access), environments=dict(
            team=dict(catalog_links=self.links),
            other=dict(catalog_links=dict(hidden=dict(
                official="postgres", name="其他环境", container="private-other"))),
        ))
        self.db = Mock()
        self.db.site.return_value = self.db.base_site.return_value = self.site
        self.db.atomic.side_effect = nullcontext
        self.db.all.return_value = {}
        self.db.reopen.return_value = self.db
        run = patch("manager.catalog.subprocess.run")
        self.run = run.start()
        self.addCleanup(run.stop)

    def discover(self, **args):
        return call(self.db, "reader", "discover", {"include_choices": True, **args})

    def status(self, **args):
        return catalog.official_status(self.site, Grant(self.site, "reader"), args)

    def test_discovery_is_passive_scoped_and_works_without_preflight(self):
        expected = [
            dict(id="db", environment="team", official="postgres", name="业务数据库"),
            dict(id="ops", environment="team", official="oic", name="运维主机"),
        ]
        self.assertEqual(self.discover()["choices"], dict(links=expected))
        self.assertNotIn("choices", self.discover(environment="team"))
        self.assertNotIn("choices", self.discover(include_choices=False))
        self.access["actions"].append("preflight")
        choices = self.discover()["choices"]
        self.assertEqual(choices["links"], expected)
        self.assertEqual(choices["slots"], [])
        self.assertNotIn("private-", compact(self.discover()))
        self.links.clear()
        self.assertNotIn("links", self.discover()["choices"])
        self.assertEqual(self.status(environment="team"), dict(states={}))
        self.run.assert_not_called()

    def test_both_actions_and_both_scopes_are_required(self):
        for change in (dict(actions=["discover"]), dict(catalog_links=[]), dict(environments=[]),
                       dict(catalog_links=["other"]), dict(environments=["other"])):
            with self.subTest(change=change), patch.dict(self.access, change):
                self.assertNotIn("choices", self.discover())
                with self.assertRaisesRegex(Refusal, "denied"):
                    self.status(environment="team")
        self.access["actions"] = ["status"]
        with self.assertRaisesRegex(Refusal, "denied"):
            self.status(environment="team")
        self.run.assert_not_called()

    def test_rejects_browser_targets_and_skips_invalid_site_entries(self):
        for extra in (dict(container="other"), dict(unit="other.service"), dict(id="db")):
            with self.assertRaisesRegex(Refusal, "invalid_fields"):
                self.status(environment="team", **extra)
        with self.assertRaisesRegex(Refusal, "denied"):
            self.status(environment="other")
        with self.assertRaisesRegex(Refusal, "bad_reference"):
            self.status(environment="*")
        bad = [dict(container=x) for x in ("--help", "host*", "x y", "/host", [])]
        bad += [dict(unit=x) for x in ("--help.service", "*.service", "a?.service",
                                       "a[1].service", "/etc/ops.service", "ops.socket")]
        bad += [dict(container="ok", unit="ok.service"), {}, dict(container="ok", official="other")]
        self.links.clear()
        for i, fields in enumerate(bad):
            self.links[str(i)] = dict(dict(official="oic", name="服务"), **fields)
        self.links["bad key"] = dict(official="oic", name="服务", unit="ok.service")
        self.assertNotIn("choices", self.discover())
        self.assertEqual(self.status(environment="team"), dict(states={}))
        self.run.assert_not_called()

    def test_exact_batches_missing_names_and_partial_results(self):
        self.links.update(
            backup=dict(self.links["db"], container="db-backup"),
            absent=dict(self.links["db"], container="db-absent"),
            offline=dict(self.links["ops"], unit="offline.service"),
            missing=dict(self.links["ops"], unit="missing.service"),
            replica=dict(self.links["ops"], unit="other@one.service"),
        )
        self.run.side_effect = [
            Mock(returncode=1, stdout="/db-backup exited\n/private-other running\n/private-db running\n"),
            Mock(returncode=1, stdout=(
                "Id=missing.service\nLoadState=not-found\nActiveState=inactive\n\n"
                "Id=other@one.service\nActiveState=active\nLoadState=loaded\n\n"
                "Id=private-ops.service\nLoadState=loaded\nActiveState=failed\n\n"
                "Id=offline.service\nLoadState=loaded\nActiveState=inactive\n")),
        ]
        self.assertEqual(self.status(environment="team"), dict(states=dict(
            db="running", backup="stopped", absent="unknown", ops="failed",
            offline="stopped", missing="unknown", replica="running",
        )))
        docker, systemd = self.run.call_args_list
        self.assertEqual(docker.args[0], [
            "docker", "inspect", "--type", "container", "--format",
            "{{.Name}} {{.State.Status}}", "--", "db-absent", "db-backup", "private-db",
        ])
        self.assertEqual(systemd.args[0], [
            "systemctl", "show", "--no-pager", "--property=Id,LoadState,ActiveState",
            "--", "missing.service", "offline.service", "other@one.service", "private-ops.service",
        ])
        for command in (docker, systemd):
            self.assertGreater(command.kwargs["timeout"], 0)
            self.assertEqual(command.kwargs["stderr"], subprocess.DEVNULL)

    def test_web_only_timeout_and_missing_tool_return_unknown(self):
        args = dict(environment="team")
        with self.assertRaisesRegex(Refusal, "unknown_action"):
            call(self.db, "reader", "official_status", args)
        self.run.side_effect = [subprocess.TimeoutExpired("docker", 3), FileNotFoundError()]
        with server_at(self.db, 0) as server, patch(
            "web.server.sessions.authenticate", return_value="reader"
        ) as authenticate, closing(HTTPConnection(*server.server_address, timeout=5)) as client:
            worker = threading.Thread(target=server.handle_request, daemon=True)
            worker.start()
            body = compact(dict(action="official_status", input=args))
            client.request("POST", "/v1/call", body, {"Content-Type": "application/json"})
            response = client.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(loads(response.read()), dict(states=dict(db="unknown", ops="unknown")))
            authenticate.assert_called_once()
            self.assertFalse(server.signal.is_set())
            worker.join(5)
