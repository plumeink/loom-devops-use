"""Run the optional wire tests with LOOM_TEST_NGINX pointing to a local binary."""

import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from providers import gateway
from sdk.contract import Refusal


def route(host="music.apps.test", path="/", **extras):
    return {
        "domain": host, "path": path, "access": "public",
        "upstreams": {"default": ["music-a:80", "music-b:80"]}, **extras
    }


class GatewayContract(unittest.TestCase):
    def test_validation_and_determinism(self):
        routes = [route(), route(path="/api", deny=True)]
        self.assertEqual(gateway.render(routes, {}), gateway.render(routes[::-1], {}))
        for change in (
            {"domain": "*.apps.*.test"}, {"domain": "a;b"}, {"path": "/foo/../x"},
            {"path": "/api//path"}, {"path": "/$host"}, {"path": "/app%20"},
            {"upstreams": {"default": ["host:100000"]}},
            {"upstreams": {"default": ["test:80;include"]}},
            {"upstreams": {"default": ["test:80", "test:80"]}},
            {"backends": [{"group": "default", "weight": 50}]},
            {"access": "authenticated"}, {"access": "unsupported"},
        ):
            with self.subTest(change=change), self.assertRaises(Refusal):
                gateway.render([route(**change)], {})
        with self.assertRaisesRegex(Refusal, "domain_conflict"):
            gateway.render([route(), route()], {})
        with self.assertRaisesRegex(Refusal, "reserved_host"):
            gateway.render([route()], {"ask_host": "music.apps.test"})

    def test_tls_and_credentials(self):
        tls = {"*.apps.test": {"cert": "/certs/leaf.pem", "key": "/certs/leaf.key"}}
        conf = gateway.render([route(access="authenticated", protocol="https")],
                              {"tls": tls, "auth_file": "/auth/users"})
        self.assertIn("ssl_reject_handshake on;", conf)
        self.assertIn("ssl_certificate /certs/leaf.pem;", conf)
        self.assertIn("auth_basic_user_file /auth/users;", conf)
        self.assertIn('proxy_set_header Authorization "";', conf)
        self.assertIn("proxy_ssl_verify on;", conf)
        for host in ("extra.music.apps.test", "apps.test"):
            with self.assertRaisesRegex(Refusal, "certificate_missing"):
                gateway.render([route(host)], {"tls": tls})

    def test_passive_health_and_masking(self):
        conf = gateway.render([
            route("*.apps.test"), route(path="/app", upstreams={}),
            route(path="/secret", deny=True), route("held.test", deny=True)
        ], {"ask_host": "cert-gate.invalid", "balance": "least_conn"})
        self.assertIn("least_conn;", conf)
        self.assertIn("server music-a:80 max_fails=1 fail_timeout=10s;", conf)
        self.assertIn("proxy_next_upstream off;", conf)
        self.assertIn("return 503;", conf)
        self.assertIn('"domain=music.apps.test" 1;', conf)
        self.assertNotIn("domain=held", conf)
        self.assertNotIn("domain=*", conf)

    def test_docker_dns(self):
        conf = gateway.render([route()], {"resolver": "127.0.0.11"})
        self.assertIn("server music-a:80 resolve max_fails=1", conf)
        self.assertIn("resolver 127.0.0.11 valid=5s;", conf)
        self.assertIn("zone pool_", conf)
        with self.assertRaisesRegex(Refusal, "invalid_gateway_ip"):
            gateway.render([route()], {"resolver": "127.0.0.11;include"})

    def test_compatibility_routing(self):
        config = {
            "resolver": "127.0.0.11",
            "unix_listeners": [dict(path="/run/ra-link/ra.sock", upstream="ra:7331")],
            "unix_mounts": [dict(source="/run/ra-link", destination="/run/ra-link")],
        }
        conf = gateway.render([
            route(path="/", upstreams={"default": ["ra:7331"]},
                  proxy_prefix="/webui", plain_fallback=True),
            route(path="/magpie", upstreams={"default": ["magpie:80"]},
                  exact_redirect_to="/magpie/",
                  body_limit=2 * 1024**2, read_timeout=120),
            route(path="/old", upstreams={"default": ["ra:7331"]},
                  redirect_to="/"),
            route(path="/health", upstreams={"default": ["ra:7331"]},
                  exact_only=True),
            route(path="/api", upstreams={"default": ["ra:7331"]},
                  prefix_only=True),
        ], config)
        self.assertIn("listen unix:/run/ra-link/ra.sock;", conf)
        self.assertIn("/webui$uri$is_args$args;", conf)
        self.assertIn("error_page 404 405 = @plain_", conf)
        self.assertIn("client_max_body_size 2097152;", conf)
        self.assertIn("proxy_read_timeout 120s;", conf)
        self.assertIn("return 308 /;", conf)
        self.assertIn("location = /health {", conf)
        self.assertNotIn("location ^~ /health/ {", conf)
        self.assertIn("location ^~ /api/ {", conf)
        self.assertNotIn("location = /api {", conf)
        self.assertIn("location = /magpie {", conf)
        self.assertIn("return 308 /magpie/;", conf)
        self.assertEqual(gateway.render([
            route(path="/old", upstreams={"default": ["ra:7331"]}, redirect_to="/"),
            route(path="/health", upstreams={"default": ["ra:7331"]},
                  exact_only=True),
            route(path="/api", upstreams={"default": ["ra:7331"]},
                  prefix_only=True),
            route(path="/magpie", upstreams={"default": ["magpie:80"]},
                  exact_redirect_to="/magpie/",
                  body_limit=2 * 1024**2, read_timeout=120),
            route(path="/", upstreams={"default": ["ra:7331"]},
                  proxy_prefix="/webui", plain_fallback=True),
        ], config), conf)
        for change in (
            {"plain_fallback": "yes"},
            {"proxy_prefix": "/"},
            {"body_limit": 0},
            {"read_timeout": 0},
            {"redirect_to": "/.."},
            {"exact_redirect_to": "/.."},
            {"exact_redirect_to": "/magpie//"},
            {"exact_only": True, "path": "/"},
            {"prefix_only": True, "path": "/"},
            {"exact_only": True, "prefix_only": True},
        ):
            with self.subTest(change=change), self.assertRaises(Refusal):
                gateway.render([route(**change)], {})

    def test_docker_unix_listeners_are_mount_scoped(self):
        listener = dict(path="/sockets/ra.sock", upstream="ra:7331")
        mount = dict(source="/host/sockets", destination="/sockets")
        config = {"unix_listeners": [listener], "unix_mounts": [mount]}
        baseline = gateway.render([route()], config)
        self.assertIn("listen unix:/sockets/ra.sock;", baseline)
        self.assertEqual(
            baseline,
            gateway.render([route()], {
                "unix_listeners": [listener],
                "unix_mounts": [
                    mount,
                    dict(source="/host/auxiliary", destination="/auxiliary"),
                ],
            }),
        )
        missing = dict(config)
        del missing["unix_mounts"]
        with self.assertRaisesRegex(Refusal, "invalid_unix_listener"):
            gateway.render([route()], missing)
        for change in (
            {"unix_mounts": []},
            {"unix_mounts": [dict(mount, destination="/other")]},
            {"unix_mounts": [mount, dict(mount, destination="/sockets/nested")]},
            {
                "unix_listeners": [dict(listener, path="/run/ra.sock")],
                "unix_mounts": [mount],
            },
            {"unix_listeners": [dict(listener, path="/sockets")]},
        ):
            with self.subTest(change=change), self.assertRaises(Refusal):
                gateway.render([route()], dict(config, **change))
        for mounts in (
            [dict(mount, destination="/etc/loom-gateway")],
            [dict(mount, destination="/etc")],
            [dict(mount, destination="/etc/loom-gateway/sockets")],
        ):
            with self.subTest(mounts=mounts), self.assertRaises(Refusal):
                gateway.render([route()], {
                    "unix_listeners": [listener], "unix_mounts": mounts,
                })

    def test_service_assignment_is_present_in_gateway_evidence(self):
        conf = gateway.render([
            route(service="polaris-ra", upstreams={"default": ["ra:80"]}),
            route(path="/old", redirect_to="/", service="redirect-service",
                  ingress_id="ing-" + "1" * 24),
            route(path="/private", deny=True, service="hidden"),
        ], {})
        self.assertIn("log_format loom '$request_id $host $loom_service ", conf)
        self.assertIn("# loom-service polaris-ra", conf)
        self.assertIn('set $loom_service "polaris-ra";', conf)
        self.assertIn("proxy_set_header X-Loom-Service polaris-ra;", conf)
        self.assertIn("# loom-service redirect-service", conf)
        self.assertIn('set $loom_service "redirect-service";', conf)
        self.assertIn("add_header X-Loom-Route ing-" + "1" * 24 + " always;", conf)
        self.assertIn("# loom-service hidden", conf)
        self.assertIn('set $loom_service "hidden";', conf)
        for value in ("", ".hidden", "a;b", "a b", 7):
            with self.subTest(value=value), self.assertRaises(Refusal):
                gateway.render([route(service=value)], {})
        legacy = gateway.render([route()], {})
        self.assertNotIn("$loom_service", legacy)
        self.assertNotIn("loom-service", legacy)


class Activation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = {"directory": tmp.name, "container": "gateway"}
        self.active = self.root / "nginx.conf"
        self.active.write_bytes(gateway.render([], self.config).encode())
        self.initial = gateway.current_hash(self.config)
        self.target, self.signals = "a" * 64, 0
        self.fail = ""
        self.mount = dict(Source=str(self.root.resolve()), Type="bind", RW=False,
                          Destination="/etc/loom-gateway")
        self.extra_mounts = []
        stub = patch.object(gateway, "docker", self.docker)
        stub.start()
        self.addCleanup(stub.stop)

    def docker(self, *args, timeout):
        if args[0] == "top":
            self.assertEqual(args, ("top", self.target, "-eo", "pid,args"))
            return f"PID  COMMAND\n{123 + self.signals}  nginx: worker process\n"
        if args[:2] == ("container", "inspect"):
            self.assertEqual(args[-1], "gateway")
            return self.target + " " + json.dumps([self.mount, *self.extra_mounts])
        self.assertEqual(args[:3], ("exec", self.target, "nginx"))
        if "-t" in args:
            self.assertTrue((self.root / Path(args[-1]).name).is_file())
            if self.fail == "test":
                raise Refusal("provider_failed")
        else:
            self.assertEqual(args[-2:], ("-s", "reload"))
            self.signals += 1
            if self.signals == 1 and self.fail == "reload":
                raise Refusal("provider_failed")

    def test_activation_and_rollback(self):
        result = gateway.apply([route()], self.config, self.initial)
        self.assertEqual(result["previous"], self.initial)
        current = gateway.current_hash(self.config)
        self.assertEqual(current, result["digest"])
        self.assertNotEqual(current, self.initial)
        self.assertFalse(gateway.apply([route()], self.config, current)["changed"])
        with self.assertRaisesRegex(Refusal, "gateway_drift"):
            gateway.rollback(self.config, self.initial, self.initial)
        self.assertEqual(self.signals, 1)
        gateway.rollback(self.config, self.initial, current)
        self.assertEqual(self.signals, 2)
        self.assertEqual(gateway.current_hash(self.config), self.initial)

    def test_failed_validation_or_signal_restores_previous(self):
        for mode in ("test", "reload"):
            self.fail = mode
            with self.assertRaisesRegex(Refusal, "provider_failed"):
                gateway.apply([route()], self.config, self.initial)
            self.assertEqual(gateway.current_hash(self.config), self.initial)
            self.assertFalse(list(self.root.glob("candidate-*")))
        self.assertEqual(self.signals, 2)

    def test_refuse_unmanaged_files_and_wrong_mount(self):
        self.mount["Source"] = "/somewhere/else"
        with self.assertRaisesRegex(Refusal, "gateway_mount_changed"):
            gateway.apply([route()], self.config)
        self.active.write_text("events {}\n")
        with self.assertRaisesRegex(Refusal, "gateway_unmanaged"):
            gateway.apply([route()], self.config)
        self.assertEqual(self.signals, 0)

    def test_unix_mount_identity_is_verified_before_reload(self):
        sockets = self.root / "sockets"
        sockets.mkdir()
        self.config.update({
            "unix_listeners": [{"path": "/sockets/ra.sock", "upstream": "ra:7331"}],
            "unix_mounts": [{
                "source": "/host/sockets",
                "destination": "/sockets",
            }],
        })
        with self.assertRaisesRegex(Refusal, "gateway_unix_mount_changed"):
            gateway._target(self.config, self.root)
        self.extra_mounts = [dict(
            Source="/host/sockets", Type="bind", RW=True,
            Destination="/sockets",
        )]
        cid, mount = gateway._target(self.config, self.root)
        self.assertEqual(cid, self.target)
        self.assertEqual(mount, "/etc/loom-gateway")
        for change in (
            dict(RW=False),
            dict(Type="volume"),
            dict(Source="/somewhere/else"),
            dict(Destination="/other"),
        ):
            with self.subTest(change=change):
                self.extra_mounts = [dict(self.extra_mounts[0], **change)]
                with self.assertRaisesRegex(Refusal, "gateway_unix_mount_changed"):
                    gateway._target(self.config, self.root)

    def test_drain_all_routes_and_restore_on_failure(self):
        self.config["resolver"] = "127.0.0.11"
        gateway.apply([route(), route("alias.test")], self.config)
        expected = self.active.read_bytes()
        with self.assertRaisesRegex(Refusal, "health_failed"):
            with gateway.drain(self.config, "music-a:80"):
                drained = self.active.read_bytes()
                self.assertNotIn(b"server music-a:80", drained)
                self.assertEqual(drained.count(b"server music-b:80 resolve "), 2)
                self.assertEqual(drained.count(b"server 127.0.0.1:1 down;"), 2)
                raise Refusal("health_failed")
        self.assertEqual(expected, self.active.read_bytes())
        with gateway.drain(self.config, "music-c:80"):
            self.assertEqual(expected, self.active.read_bytes())
        self.assertEqual(self.signals, 3)

    def test_drain_never_overwrites_a_changed_configuration(self):
        gateway.apply([route()], self.config)
        with self.assertRaisesRegex(Refusal, "outcome_unknown"):
            with gateway.drain(self.config, "music-a:80"):
                self.active.write_bytes(gateway.render([], self.config).encode())
        self.assertEqual(gateway.current_hash(self.config), self.initial)

    def test_pre_activation_timeout_aborts_change(self):
        self.config["drain_timeout"] = 10
        with patch.object(gateway, "_wait_new_generation", side_effect=Refusal("drain_timeout")):
            with self.assertRaisesRegex(Refusal, "drain_timeout"):
                gateway.apply([route()], self.config)
        self.assertEqual(self.signals, 2)
        self.assertEqual(gateway.current_hash(self.config), self.initial)

    def test_config_activation_does_not_wait_for_old_generation_to_exit(self):
        self.config["drain_timeout"] = 10
        with patch.object(gateway, "_wait_generation", side_effect=AssertionError):
            with patch.object(gateway, "_wait_new_generation") as wait_new:
                gateway.apply([route()], self.config, self.initial)
        wait_new.assert_called_once()
        self.assertEqual(self.signals, 1)
        self.assertNotEqual(gateway.current_hash(self.config), self.initial)


class SystemdActivation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.binary = self.root / "nginx"
        self.binary.write_bytes(b"")
        self.binary.chmod(0o755)
        self.config = {
            "kind": "systemd",
            "directory": str(self.root),
            "unit": "loom-gateway.service",
            "binary": str(self.binary),
            "bind": "127.0.0.1",
            "pid_file": "/run/loom-gateway/test.pid",
            "access_log": "/var/log/loom-gateway/access.log",
            "unix_listeners": [{"path": "/srv/loom/ra.sock", "upstream": "ra:7331"}],
        }
        self.active = self.root / "nginx.conf"
        self.active.write_bytes(gateway.render([], self.config).encode())
        self.initial = gateway.current_hash(self.config)
        self.generation = 0
        self.signals = 0
        self.fail = ""
        self.exec_binary = str(self.binary)
        self.exec_config = self.active
        stub = patch.object(gateway, "command", self.command)
        stub.start()
        self.addCleanup(stub.stop)

    def command(self, argv, timeout):
        if argv[:2] == ["systemctl", "show"]:
            return "\n".join([
                "ActiveState=active",
                "SubState=running",
                f"MainPID={1000 + self.generation}",
                f"ExecStart={{ path={self.exec_binary} ; argv[]={self.exec_binary} -c {self.exec_config} ; }}",
                f"PIDFile={self.config['pid_file']}",
            ])
        if argv[0] == str(self.binary):
            self.assertEqual(argv[1:4], ["-t", "-q", "-c"])
            self.assertTrue(Path(argv[4]).is_file())
            if self.fail == "test":
                raise Refusal("provider_failed")
            return ""
        if argv[:2] == ["systemctl", "reload"]:
            self.signals += 1
            self.generation += 1
            if self.signals == 1 and self.fail == "reload":
                raise Refusal("provider_failed")
            return ""
        self.assertEqual(argv[:4], ["ps", "-o", "pid=", "--ppid", str(1000 + self.generation)])
        return str(2000 + self.generation)

    def test_identity_requires_exact_exec_start_arguments(self):
        gateway._target(self.config, self.root)
        self.exec_config = self.root / "nginx.conf.old"
        self.exec_config.write_bytes(b"")
        with self.assertRaisesRegex(Refusal, "gateway_identity_changed"):
            gateway._target(self.config, self.root)
        self.exec_config = self.active
        self.exec_binary += ".old"
        with self.assertRaisesRegex(Refusal, "gateway_identity_changed"):
            gateway._target(self.config, self.root)

    def test_reload_waits_for_any_new_worker(self):
        old = {2000}
        for current in (old, old | {2001}, {2001}):
            with self.subTest(current=current):
                with patch.object(gateway, "_workers", return_value=current):
                    if current - old:
                        gateway._wait_new_generation(self.config, old, 10)
                    else:
                        with patch.object(gateway.time, "sleep"):
                            with self.assertRaisesRegex(Refusal, "drain_timeout"):
                                gateway._wait_new_generation(self.config, old, 0)

    def test_activation_and_rollback(self):
        result = gateway.apply([route()], self.config, self.initial)
        current = gateway.current_hash(self.config)
        self.assertEqual(current, result["digest"])
        self.assertEqual(self.signals, 1)
        gateway.rollback(self.config, self.initial, current)
        self.assertEqual(gateway.current_hash(self.config), self.initial)
        self.assertEqual(self.signals, 2)

    def test_failed_validation_or_signal_restores_previous(self):
        for mode in ("test", "reload"):
            self.fail = mode
            with self.assertRaisesRegex(Refusal, "provider_failed"):
                gateway.apply([route()], self.config, self.initial)
            self.assertEqual(gateway.current_hash(self.config), self.initial)
        self.assertEqual(self.signals, 2)


@unittest.skipUnless(os.getenv("LOOM_TEST_NGINX"), "requires local Nginx")
class Wire(unittest.TestCase):
    """Real Nginx on loopback, no outside traffic or Docker access."""

    def origin(self, marker):
        class Echo(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                if self.server.server_port == getattr(self.server, "drop", 0):
                    self.close_connection = True
                    return
                self.send_response(200)
                self.send_header("X-Loom-Route", "untrusted")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write((marker + self.path).encode())

            do_POST = do_HEAD = do_GET

        server = HTTPServer(("127.0.0.1", 0), Echo)
        if not hasattr(self, "origins"):
            self.origins = {}
        self.origins[server.server_port] = server
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        return f"127.0.0.1:{server.server_port}"

    def request(self, name, uri="/", method="GET", **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=4)
        try:
            conn.request(method, uri, headers={"Host": name, **headers})
            resp = conn.getresponse()
            self.headers = resp.headers
            return resp.status, resp.read().decode()
        finally:
            conn.close()

    def start(self, routes):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "logs").mkdir()
        (root / "temp").mkdir()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        cfg = gateway.render(routes, dict(listen=self.port, bind="127.0.0.1",
                                         ask_host="cert-gate.invalid",
                                         auth_file="/auth/passwords"))
        # Keep the test process and all of its files confined to this fixture.
        cfg = cfg.replace("/tmp/loom-gateway.pid", "logs/test.pid")
        cfg = cfg.replace("/dev/stdout", "logs/access.log")
        (root / "nginx.conf").write_bytes(cfg.encode())
        args = [os.environ["LOOM_TEST_NGINX"], "-p", root.as_posix() + "/", "-c", "nginx.conf"]
        opts = dict(cwd=root, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run([*args, "-t"], **opts, check=True, timeout=10)
        proc = subprocess.Popen([*args, "-g", "daemon off;"], **opts)

        def stop():
            if proc.poll() is None:
                subprocess.run([*args, "-s", "stop"], **opts, timeout=5, check=True)
                proc.wait(5)

        self.addCleanup(stop)
        for _ in range(60):
            try:
                if self.request("unregistered.test")[0] == 404:
                    return
            except OSError:
                time.sleep(0.05)
        self.fail("no response from Nginx")

    def test_routing_and_caddy_ask(self):
        a, b = self.origin("A"), self.origin("B")
        both = {"default": [a, b]}
        self.start([
            route("*.apps.test", upstreams={"default": [a]}),
            route(path="/api", upstreams=both, ingress_id="ing-" + "a" * 24),
            route(path="/api/private", upstreams=both, access="authenticated",
                  ingress_id="ing-" + "b" * 24),
            route(path="/api/off", upstreams={}),
            route("held.apps.test", deny=True),
            route("split.test", backends=[dict(group="old", weight=90),
                                          dict(group="new", weight=10)],
                  upstreams={"old": [a], "new": [b]}),
        ])
        for host, uri, status in [
            ("music.apps.test", "/", 404), ("music.apps.test", "/apix", 404),
            ("music.apps.test", "/api/private/info", 401),
            ("music.apps.test", "/api/off", 503),
            ("other.apps.test", "/", 200), ("sub.other.apps.test", "/", 404),
            ("held.apps.test", "/", 404),
            ("cert-gate.invalid", "/authorize?domain=music.apps.test", 204),
            ("cert-gate.invalid", "/authorize?domain=other.apps.test", 403),
            ("cert-gate.invalid", "/authorize?domain=held.apps.test", 403),
            ("cert-gate.invalid", "/authorize?domain=music.apps.test&domain=unknown", 403),
        ]:
            self.assertEqual(self.request(host, uri)[0], status, (host, uri))
        samples = [self.request("music.apps.test", "/api/v1?k=a//b") for _ in range(10)]
        self.assertEqual(self.headers.get_all("X-Loom-Route"), ["ing-" + "a" * 24])
        self.assertTrue(self.headers.get("X-Request-ID"))
        self.assertEqual(samples.count((200, "A/api/v1?k=a//b")), 5)
        self.assertEqual(samples.count((200, "B/api/v1?k=a//b")), 5)
        self.assertEqual(self.request("music.apps.test", "/api/private")[0], 401)
        self.assertEqual(self.headers.get_all("X-Loom-Route"), ["ing-" + "b" * 24])
        self.assertEqual(self.request("split.test")[0], 200)
        self.assertNotIn("X-Loom-Route", self.headers)

    def test_only_plain_reads_fail_over_after_transport_failure(self):
        both = sorted([self.origin("A"), self.origin("B")])
        first = int(both[0].split(":")[1])
        self.origins[first].drop = first
        self.start([route(path=p, upstreams={"default": both}) for p in (
            "/read", "/write", "/head", "/socket")])
        self.assertEqual(self.request("music.apps.test", "/read")[0], 200)
        self.assertEqual(self.request("music.apps.test", "/head", "HEAD")[0], 200)
        self.assertEqual(self.request("music.apps.test", "/write", "POST")[0], 502)
        self.assertEqual(self.request("music.apps.test", "/socket", Upgrade="websocket")[0], 502)
