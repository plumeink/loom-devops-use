"""Isolated provider contract tests. No production services or live DNS writes."""

from copy import deepcopy
import io
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from providers import network as nw
from sdk.contract import Refusal, compact


HOST = "app.apps.example.test"
OPENSSL = shutil.which("openssl") or os.environ.get("LOOM_TEST_OPENSSL")


def route(domain=HOST, edges=("east",), **kw):
    return {
        **dict(
            domain=domain,
            path="/",
            edges=list(edges),
            environment="work",
            strategy="single" if len(edges) == 1 else "active_active",
        ),
        **kw,
    }


class Cloudflare:
    """Only record HTTP requests in memory, retaining provider identifiers and comments."""

    def __init__(self):
        self.calls = []
        self.rows = []
        self.serial = 0

    def open(self, req, timeout):
        self.calls.append(req)
        result = []
        if req.get_method() == "POST":
            payload = json.loads(req.data)
            remove = [x["id"] for x in payload["deletes"]]
            self.rows[:] = [x for x in self.rows if x["id"] not in remove]
            for row in payload["posts"]:
                self.serial += 1
                self.rows.append(dict(row, id=str(self.serial), modified_on=str(self.serial)))
        else:
            name = nw.urllib.parse.parse_qs(nw.urllib.parse.urlsplit(req.full_url).query)
            result = [x for x in self.rows if x["name"] in name["name.exact"]]
        return io.BytesIO(compact(dict(success=True, result=result)).encode())

    @property
    def writes(self):
        return [r for r in self.calls if r.get_method() == "POST"]


class Network(unittest.TestCase):
    def setUp(self):
        self.network = {
            "namespace": "test-b",
            "zones": [{"name": "example.test", "provider": "cf"}],
            "dns_providers": {
                "cf": {
                    "kind": "cloudflare",
                    "zone_id": "3" * 32,
                    "owner": "test-owner",
                    "token_env": "TEST_DNS_TOKEN",
                }
            },
            "edges": {"east": {"address": "192.0.2.1"}, "west": {"address": "2001:db8::1"}},
        }
        self.site = {"network": self.network}
        self.cf = Cloudflare()
        self.journal = []
        self.events = []
        for ctx in (
            patch.dict(os.environ, TEST_DNS_TOKEN="dummy-test-value"),
            patch.object(nw.urllib.request, "build_opener", return_value=self.cf),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)

    def save(self):
        self.events.append(deepcopy(self.journal))

    def test_dns_create_multihome_replace_and_detach(self):
        a = [route(), route(path="/api")]
        b = [route(edges=("east", "west"))]
        p = nw.plan(self.site, [], a)
        self.assertFalse(self.cf.writes)
        nw.prepare(self.site, p, self.journal)
        self.assertFalse(self.cf.writes)
        nw.commit(self.site, p, self.journal, self.save)
        self.assertEqual(self.events[0][0]["state"], "started")
        self.assertEqual(self.events[1][0]["state"], "applied")
        self.assertEqual(len(self.cf.writes), 1)
        self.assertTrue(self.cf.writes[0].full_url.endswith("/dns_records/batch"))
        self.assertEqual(self.cf.writes[0].get_header("Authorization"), "Bearer dummy-test-value")
        self.assertNotIn("dummy-test-value", compact(self.journal))
        self.assertEqual(self.cf.rows[0]["content"], "192.0.2.1")
        self.assertFalse(nw.plan(self.site, a, a[1:])["commit"])
        nw.commit(self.site, nw.plan(self.site, a, b), [])
        self.assertEqual([r["type"] for r in self.cf.rows], ["A", "AAAA"])
        nw.commit(self.site, nw.plan(self.site, b, [route(edges=("west",))]), [])
        self.assertEqual(self.cf.rows[0]["content"], "2001:db8::1")
        nw.commit(self.site, nw.plan(self.site, [route(edges=("west",))], []), [])
        self.assertFalse(self.cf.rows)

    def test_dns_receipt_records_assigned_services(self):
        self.network["local_only"] = True
        p = nw.plan(self.site, [], [
            route(service="ra"), route(path="/api", service="api")
        ])
        self.assertEqual(p["checks"], [dict(
            domain=HOST, edges=["east"], strategy="single", services=["api", "ra"]
        )])
        with patch.object(nw, "_dns_ready", return_value=True):
            rows = nw.verify(self.site, p)
        self.assertEqual(rows[0]["services"], ["api", "ra"])

    def test_dns_command_receives_service_assignment(self):
        self.network["zones"][0]["provider"] = "managed"
        self.network["dns_providers"]["managed"] = {
            "kind": "command", "argv": [sys.executable, "-B", "-c", "pass"],
        }
        routes = [route(service="ra"), route(path="/api", service="api")]
        state = {"revision": "0" * 64}

        def adapter(conf, action, step, **options):
            wanted.append(step)
            if action == "check":
                return state["revision"], state["revision"] == "0" * 64
            state["revision"] = "1" * 64
            return state["revision"], True

        wanted = []
        with patch.object(nw, "_adapter", side_effect=adapter):
            p = nw.plan(self.site, [], routes)
            nw.commit(self.site, p, self.journal)
        self.assertEqual(
            [step["desired"]["services"] for step in wanted],
            [["api", "ra"], ["api", "ra"], ["api", "ra"]],
        )
        self.assertEqual(p["commit"][0]["services"], ["api", "ra"])

    def test_rollback_does_not_replace_operator_changes(self):
        p = nw.plan(self.site, [], [route()])
        nw.commit(self.site, p, self.journal)
        self.cf.rows[0]["modified_on"] = "newer"
        with self.assertRaisesRegex(Refusal, "network_drift"):
            nw.rollback(self.site, self.journal)
        self.assertEqual(len(self.cf.rows), 1)
        self.cf.rows[0]["modified_on"] = "1"
        nw.rollback(self.site, self.journal)
        nw.rollback(self.site, self.journal)
        self.assertEqual(len(self.cf.writes), 2)
        self.assertFalse(self.cf.rows)

    def test_journal_blocks_unknown_replay_and_provider_changes(self):
        p = nw.plan(self.site, [], [route()])
        self.network["dns_providers"]["cf"]["owner"] = "other"
        with self.assertRaisesRegex(Refusal, "network_drift"):
            nw.commit(self.site, p, self.journal)
        self.network["dns_providers"]["cf"]["owner"] = "test-owner"

        def interrupt():
            raise RuntimeError("interrupted")

        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            nw.commit(self.site, p, self.journal, interrupt)
        with self.assertRaisesRegex(Refusal, "outcome_unknown"):
            nw.commit(self.site, p, self.journal)
        self.assertFalse(self.cf.writes)
        nw.rollback(self.site, self.journal)
        self.assertEqual(self.journal[0]["state"], "restored")
        fresh = []
        nw.commit(self.site, p, fresh)
        nw.commit(self.site, p, fresh)
        self.assertEqual(len(self.cf.writes), 1)

    def test_unconfirmed_cloudflare_write_is_not_replayed_or_unconditionally_undone(self):
        p = nw.plan(self.site, [], [route()])
        send = self.cf.open

        def disconnected(req, timeout):
            reply = send(req, timeout)
            if req.get_method() == "POST":
                raise TimeoutError()
            return reply

        with patch.object(self.cf, "open", side_effect=disconnected):
            with self.assertRaisesRegex(Refusal, "outcome_unknown"):
                nw.commit(self.site, p, self.journal)
        with self.assertRaisesRegex(Refusal, "network_drift"):
            nw.rollback(self.site, self.journal)
        self.assertEqual(len(self.cf.writes), 1)
        self.assertEqual(len(self.cf.rows), 1)

    def test_delegated_or_foreign_name_is_never_claimed(self):
        p = nw.plan(self.site, [], [route()])
        self.cf.rows.append(dict(type="NS", name="apps.example.test"))
        with self.assertRaisesRegex(Refusal, "delegated_zone"):
            nw.commit(self.site, p, self.journal)
        self.cf.rows[:] = [dict(type="A", name=HOST, content="192.0.2.1", ttl=120)]
        with self.assertRaisesRegex(Refusal, "domain_conflict"):
            nw.plan(self.site, [], [route()])
        self.assertFalse(self.cf.writes)

    def test_approved_wildcard_dns_is_reused_but_never_deleted(self):
        self.cf.rows.append(dict(type="A", name="*.apps.example.test", content="192.0.2.1"))
        self.network["dns_providers"]["cf"]["reuse_wildcard"] = True
        self.assertFalse(nw.plan(self.site, [], [route()])["commit"])
        self.assertFalse(nw.plan(self.site, [route()], [])["commit"])
        self.assertTrue(nw.plan(self.site, [], [route(edges=("west",))])["commit"])
        self.assertFalse(self.cf.writes)

    def test_wildcard_with_deployment_lifecycle_cannot_back_independent_name(self):
        self.network["dns_providers"]["cf"]["reuse_wildcard"] = True
        owning = route("*.apps.example.test")
        nw.commit(self.site, nw.plan(self.site, [], [owning]), [])
        changes = nw.plan(self.site, [owning], [route()])
        self.assertEqual(len(changes["commit"]), 2)
        nw.commit(self.site, changes, [])
        self.assertEqual([r["name"] for r in self.cf.rows], [HOST])

    def test_dns_error_cannot_expose_provider_response(self):
        with patch.object(self.cf, "open", side_effect=OSError("sensitive-diagnostics")):
            with self.assertRaisesRegex(Refusal, "dns_unavailable") as err:
                nw.plan(self.site, [], [route()])
        self.assertFalse(err.exception.details)
        self.network["dns_providers"]["cf"]["token_env"] = "LOOM_DEVOPS_DATABASE_URL"
        with self.assertRaisesRegex(Refusal, "invalid_token_env"):
            nw.plan(self.site, [], [route()])

    def test_skip_verification_is_explicit_and_external_is_read_only(self):
        self.network["zones"][0]["provider"] = "external"
        self.network["local_only"] = True
        p = nw.plan(self.site, [], [route()])
        nw.prepare(self.site, p, self.journal)
        nw.commit(self.site, p, self.journal)
        self.assertFalse(self.journal)
        self.assertFalse(self.cf.calls)
        row = nw.verify(self.site, p)[0]
        self.assertEqual((row["dns"], row["tls"]), ("not_checked", "not_checked"))

    def test_names_and_nodes_must_agree(self):
        with self.assertRaisesRegex(Refusal, "shared_host_policy_conflict"):
            nw.plan(self.site, [], [route(), route(path="/a", edges=("west",))])
        with self.assertRaisesRegex(Refusal, "missing_capability"):
            nw.plan(self.site, [], [route(edges=("east", "west"), strategy="failover")])
        self.network["edges"]["east"]["certificate"] = "test"
        self.network["certificates"] = {"test": {"names": ["*.example.test"]}}
        with self.assertRaisesRegex(Refusal, "certificate_mismatch"):
            nw.plan(self.site, [], [route()])

    def test_same_edge_can_use_a_different_tunnel_for_each_environment(self):
        self.network["edges"]["east"]["tunnels"] = {"work": "business", "other": "rescue"}
        self.network["tunnels"] = {
            "business": {"kind": "external", "purpose": "business"},
            "rescue": {"kind": "external", "purpose": "business", "remote_port": 65533},
        }
        nw.plan(self.site, [], [route()])
        with self.assertRaisesRegex(Refusal, "reserved_tunnel"):
            nw.plan(self.site, [], [route(), route(path="/other", environment="other")])
        with self.assertRaisesRegex(Refusal, "no_route_to_environment"):
            nw.plan(self.site, [], [route(environment="not-there")])

    def test_frpc_pinned_dedicated_container_and_rollback(self):
        self.network["edges"]["east"]["tunnel"] = "business"
        with tempfile.TemporaryDirectory() as tmp:
            self.network["state_dir"] = tmp
            token = Path(tmp) / "token"
            token.write_text("fake-for-test")
            ca = Path(tmp) / "ca.crt"
            ca.write_text("not-an-actual-ca")
            self.network["tunnels"] = {
                "business": {
                    "kind": "frpc",
                    "purpose": "business",
                    "gateway": "test-b-gateway",
                    "network": "test-b-edge",
                    "server": "example.test",
                    "gateway_port": 8080,
                    "server_port": 7000,
                    "remote_port": 18081,
                    "token_file": str(token),
                    "ca_file": str(ca),
                    "image": "sha256:" + ("3" * 64),
                }
            }
            state = {}

            def docker(*args):
                if args[0] == "ps":
                    return state.get("id", "")
                if args[0] == "run":
                    self.assertIn("--pull", args)
                    self.assertEqual(args[args.index("--pull") + 1], "never")
                    self.assertNotIn("fake-for-test", compact(args))
                    if "--rm" in args:
                        self.assertIn("verify", args)
                        return ""
                    state["id"] = "created"
                    state["label"] = args[args.index("--label") + 1].split("=")[1]
                    self.assertTrue(
                        args[args.index("--name") + 1].startswith("test-b-frpc-devops-")
                    )
                    return state["id"]
                if args[0] == "inspect":
                    if "Labels" in args[2]:
                        return compact({"loom.tunnel": state["label"]})
                    return "true"
                if args[0] == "rm":
                    self.assertEqual(args[2], "created")
                    state.clear()
                    return ""
                self.fail(args)

            with patch.object(nw, "docker", side_effect=docker):
                p = nw.plan(self.site, [], [route(), route("alt.example.test")])
                self.assertEqual(len(p["prepare"]), 1)
                nw.prepare(self.site, p, self.journal, self.save)
                self.assertEqual(state["id"], "created")
                generated = json.loads(next(Path(tmp).glob("*.json")).read_text())
                self.assertEqual(generated["proxies"][0]["remotePort"], 18081)
                self.assertEqual(generated["transport"]["tls"]["serverName"], "example.test")
                self.assertEqual(generated["transport"]["tls"]["trustedCaFile"], "/run/frpc/ca.crt")
                self.assertNotIn("fake-for-test", compact(generated))
                self.assertFalse(nw.plan(self.site, [], [route()])["prepare"])
                state["id"] = "operator-owned"
                with self.assertRaisesRegex(Refusal, "network_drift"):
                    nw.rollback(self.site, self.journal)
                state["id"] = "created"
                nw.rollback(self.site, self.journal)
                self.assertFalse(state)

    def frpc_site(self):
        self.network.update(
            state_dir="/test",
            frpc_defaults={
                "kind": "frpc",
                "purpose": "business",
                "remote_port": 18081,
                "image": "sha256:" + "4" * 64,
            },
            tunnels={
                "business": dict(
                    server="east.example.test", server_port=7000, token_file="/test/token"
                )
            },
        )
        self.network["edges"]["east"]["tunnel"] = "business"
        return self.network["tunnels"]["business"]

    def test_frpc_three_fields_and_native_reconnect(self):
        line = self.frpc_site()
        conf = nw._business(self.network, "business")
        name, cfg = nw._frpc(self.network, "business", conf)
        self.assertEqual(conf["network"], "test-b-edge")
        self.assertEqual(
            cfg["proxies"],
            [
                dict(
                    name=name,
                    type="tcp",
                    localIP="test-b-gateway",
                    localPort=8080,
                    remotePort=18081,
                )
            ],
        )
        self.assertEqual(cfg["transport"], dict(tls=dict(enable=True), protocol="tcp"))
        self.assertFalse(cfg["loginFailExit"])
        line["tls_name"] = "east.example.test"
        with self.assertRaisesRegex(Refusal, "missing_tunnel_ca"):
            nw._frpc(self.network, "business", nw._business(self.network, "business"))

    def test_frpc_websocket_80_has_inner_tls_and_strict_identity(self):
        self.frpc_site()["server_port"] = 80
        with self.assertRaisesRegex(Refusal, "reserved_tunnel"):
            nw._frpc(self.network, "business", nw._business(self.network, "business"))
        self.network["frpc_defaults"].update(
            protocol="websocket", ca_file="/test/ca", tls_name="frp.example.test"
        )
        _, cfg = nw._frpc(self.network, "business", nw._business(self.network, "business"))
        self.assertEqual(cfg["serverPort"], 80)
        self.assertEqual(
            cfg["transport"],
            dict(
                protocol="websocket",
                tls={
                    "enable": True,
                    "trustedCaFile": "/run/frpc/ca.crt",
                    "serverName": "frp.example.test",
                },
            ),
        )
        for key in ("remote_port", "gateway_port"):
            for port in (22, 80, 65533):
                with self.subTest(key=key, port=port):
                    line = {**nw._business(self.network, "business"), key: port}
                    with self.assertRaisesRegex(Refusal, "reserved_tunnel"):
                        nw._frpc(self.network, "business", line)

    def test_tunnel_conflicts_detected_before_start(self):
        line = self.frpc_site()
        self.network["tunnels"]["another"] = dict(line)
        with self.assertRaisesRegex(Refusal, "tunnel_conflict"):
            nw.plan(self.site, [], [route()])
        self.network["tunnels"]["another"]["server"] = "other.example.test"
        with (
            patch.object(nw, "_container", return_value="existing"),
            patch.object(nw, "_is_running", return_value=False),
        ):
            with self.assertRaisesRegex(Refusal, "tunnel_unavailable"):
                nw.plan(self.site, [], [route()])

    def test_public_verification_fails_closed_when_dns_missing_or_unexpected(self):
        self.network["zones"][0]["provider"] = "external"
        p = nw.plan(self.site, [], [route()])
        with (
            patch.object(socket, "getaddrinfo", side_effect=socket.gaierror()),
            patch.object(nw, "_tls") as tls,
        ):
            with self.assertRaisesRegex(Refusal, "dns_not_ready"):
                nw.verify(self.site, p)
            tls.assert_not_called()
        self.network["edges"]["east"].pop("address")
        with self.assertRaisesRegex(Refusal, "missing_edge_address"):
            nw.verify(self.site, p)

    def test_failover_requires_explicit_support_and_both_certificates(self):
        zone = self.network["zones"][0]
        zone["provider"] = "external"
        rules = [route(edges=("east", "west"), strategy="failover")]
        with self.assertRaisesRegex(Refusal, "missing_capability"):
            nw.plan(self.site, [], rules)
        zone["failover"] = True
        p = nw.plan(self.site, [], rules)
        answers = [(None, None, None, None, ("192.0.2.1", 443))]
        with (
            patch.object(socket, "getaddrinfo", return_value=answers),
            patch.object(nw, "_tls", return_value={"expires_at": 10}) as tls,
        ):
            self.assertEqual(len(nw.verify(self.site, p)), 2)
            self.assertEqual(tls.call_count, 2)

    def test_adapter_scoped_environment_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            cert = Path(tmp) / "revision"
            cert.write_text("0" * 64)
            script = """
import json, os, sys, pathlib
assert "LOOM_DEVOPS_DATABASE_URL" not in os.environ
assert "TEST_DNS_TOKEN" not in os.environ
req = json.load(sys.stdin)
assert req["kind"] == "certificate"
f = pathlib.Path(sys.argv[1])
before = f.read_text()
if req["action"] != "check":
    assert before == req["expected"]
    f.write_text(req.get("restore", "1"*64))
print(json.dumps({"ok":True, "revision":f.read_text(), "changed":f.read_text()=="0"*64}))
"""
            self.network["edges"]["east"]["certificate"] = "managed"
            self.network["certificates"] = {
                "managed": {
                    "kind": "command",
                    "names": ["*.apps.example.test"],
                    "argv": [sys.executable, "-B", "-c", script, str(cert)],
                }
            }
            p = nw.plan(self.site, [], [route()])
            self.assertEqual(cert.read_text(), "0" * 64)
            nw.prepare(self.site, p, self.journal)
            self.assertEqual(cert.read_text(), "1" * 64)
            nw.rollback(self.site, self.journal)
            self.assertEqual(cert.read_text(), "0" * 64)

    def test_verify_every_node_and_retry_first_tls_handshake(self):
        self.network["zones"][0]["provider"] = "external"
        self.network["edges"]["east"]["verify_timeout"] = 10
        p = nw.plan(self.site, [], [route(edges=("east", "west"))])
        answers = [
            (None, None, None, None, ("192.0.2.1", 443)),
            (None, None, None, None, ("2001:db8::1", 443)),
        ]
        with (
            patch.object(socket, "getaddrinfo", return_value=answers),
            patch.object(nw.time, "sleep"),
            patch.object(
                nw, "_tls", side_effect=[OSError(), {"expires_at": 10}, {"expires_at": 20}]
            ),
        ):
            self.assertFalse(nw.verify(self.site, p, ["ignored.test"]))
            rows = nw.verify(self.site, p)
            self.assertEqual([v["expires_at"] for v in rows], [10, 20])
        with (
            patch.object(socket, "getaddrinfo", return_value=answers),
            patch.object(nw, "_tls", side_effect=[{"expires_at": 10}, ssl.SSLError()]),
        ):
            with self.assertRaisesRegex(Refusal, "tls_not_ready"):
                nw.verify(self.site, p)

    @unittest.skipUnless(OPENSSL, "requires local openssl to build disposable TLS fixture")
    def test_real_tls_hostname_and_ca(self):
        with tempfile.TemporaryDirectory() as tmp:
            crt, key = Path(tmp) / "tls.pem", Path(tmp) / "key.pem"
            subprocess.run(
                [
                    OPENSSL,
                    "req",
                    "-x509",
                    "-newkey",
                    "rsa:2048",
                    "-nodes",
                    "-keyout",
                    key,
                    "-out",
                    crt,
                    "-days",
                    "1",
                    "-subj",
                    "/CN=localhost",
                    "-addext",
                    "subjectAltName=DNS:localhost",
                    "-addext",
                    "basicConstraints=critical,CA:TRUE",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                check=True,
            )
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(crt, key)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                sock.settimeout(5)
                sock.listen()
                edge = dict(address="127.0.0.1", tls_port=sock.getsockname()[1], ca_file=str(crt))

                def accept():
                    for _ in range(2):
                        with sock.accept()[0] as conn:
                            try:
                                ctx.wrap_socket(conn, server_side=True).close()
                            except ssl.SSLError:
                                pass

                server = threading.Thread(target=accept, daemon=True)
                server.start()
                self.assertIn("fingerprint", nw._tls("localhost", edge))
                with self.assertRaises(ssl.SSLCertVerificationError):
                    nw._tls("bad.example.test", edge)
                server.join(6)
                self.assertFalse(server.is_alive())
