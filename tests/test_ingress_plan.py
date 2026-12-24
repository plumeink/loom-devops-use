"""Pure ingress plans. No DNS, shell, Docker or database access."""

import unittest
from copy import deepcopy

from manager.ingress import domain, matches, path, resolve, validate_endpoints
from manager.state import Grant
from sdk.contract import Refusal


class IngressPlanning(unittest.TestCase):
    def setUp(self):
        self.web = dict(
            unit="server", protocol="http", port=8080, health="/health", default=True
        )
        self.endpoints = dict(
            web=self.web, admin=dict(self.web, port=9090, default=False)
        )
        self.zone = dict(
            name="example.com", allowed_edges=["bj", "sh"], default_edge="bj"
        )
        self.project = dict(
            domains=["*.example.com", "*.dev.example.com", "example.net"],
            endpoints=["web"],
            default_access="public",
        )
        self.scope = dict(
            actions=["set_ingress"],
            projects=["music"],
            environments=["b"],
            deployments=["demo"],
            domains=list(self.project["domains"]),
            edges=["bj", "sh"],
            endpoints=["web"],
        )
        self.site = dict(
            network=dict(
                zones=[self.zone, dict(name="example.net", allowed_edges=["sh"])],
                edges=dict(bj={}, sh={}),
            ),
            grants=dict(agent=self.scope),
            environments=dict(
                b=dict(
                    ingress=dict(
                        allowed_edges=["bj", "sh"], projects=dict(music=self.project)
                    )
                )
            ),
        )
        self.grant = Grant(self.site, "agent")
        self.dep = dict(
            project="music", environment="b", deployment="demo", name="music-prod"
        )
        self.host = "music.example.com"
        self.other = []

    def plan(self, **changes):
        return resolve(
            self.site, self.grant, self.dep, self.endpoints, self.other, changes
        )

    def apply(self, **changes):
        plan = self.plan(**changes)
        self.dep.update(
            ingress=plan["ingress"], ingress_revision=plan["ingress_revision"]
        )
        return self.dep["ingress"]

    def add(self, **values):
        return self.apply(add=[dict(domain=self.host, **values)])[0]["ingress_id"]

    def foreign(self, **values):
        self.other = [
            dict(
                project="another",
                environment="a",
                deployment="other",
                ingress=[
                    dict(
                        dict(
                            domain=self.host,
                            path="/",
                            edges=["bj"],
                            strategy="single",
                            ingress_id="ing-other",
                            endpoint="web",
                            access="public",
                        ),
                        **values,
                    )
                ],
            )
        ]

    def test_endpoint_declarations_have_no_ambiguous_or_unbound_default(self):
        self.assertEqual(
            validate_endpoints(self.endpoints, {"server": {}}), self.endpoints
        )
        for edit in (
            dict(default="true"),
            dict(unit="unlisted"),
            dict(port=0),
            dict(port=65536),
            dict(port=True),
            dict(protocol="tcp"),
            dict(health="http://other.test"),
            dict(address="other.test"),
            dict(health="//example.com"),
        ):
            with self.subTest(edit=edit), self.assertRaises(Refusal):
                validate_endpoints({"web": dict(self.web, **edit)}, {"server": {}})
        with self.assertRaisesRegex(Refusal, "ambiguous_endpoint"):
            validate_endpoints({"web": self.web, "admin": self.web}, {"server": {}})
        self.web.pop("default")
        with self.assertRaisesRegex(Refusal, "ambiguous_endpoint"):
            self.add()
        self.add(endpoint="web")

    def test_gateway_compatibility_endpoint_metadata(self):
        compat = dict(
            self.web,
            protocol="https",
            tls_name="ois",
            proxy_prefix="/webui",
            body_limit=512 * 1024**2,
            read_timeout=120,
            send_timeout=3600,
            redirect_to="/",
            exact_redirect_to="/api/",
            plain_fallback=True,
            exact_only=True,
            prefix_only=False,
        )
        self.assertEqual(
            validate_endpoints({"web": compat}, {"server": {}}), {"web": compat}
        )
        for edit in (
            dict(tls_name="ois"),
            dict(tls_name="OIS"),
            dict(proxy_prefix="/"),
            dict(proxy_prefix="/api/"),
            dict(body_limit=0),
            dict(read_timeout=-1),
            dict(send_timeout=True),
            dict(redirect_to="/api//"),
            dict(exact_redirect_to="/.."),
            dict(plain_fallback="on"),
            dict(exact_only="yes"),
            dict(prefix_only="yes"),
            dict(exact_only=True, prefix_only=True),
        ):
            item = dict(compat)
            item["protocol"] = "http"
            item.update(edit)
            with self.subTest(edit=edit), self.assertRaises(Refusal):
                validate_endpoints({"web": item}, {"server": {}})
        fallback = dict(compat)
        fallback.pop("proxy_prefix")
        with self.assertRaisesRegex(Refusal, "invalid_plain_fallback"):
            validate_endpoints({"web": fallback}, {"server": {}})

    def test_host_canonicalization_and_segment_boundaries(self):
        self.assertEqual(domain("音乐.EXAMPLE.COM."), "xn--fjq180p.example.com")
        self.assertTrue(matches("*.example.com", self.host))
        self.assertFalse(matches("*.example.com", "example.com"))
        self.assertFalse(matches("*.example.com", "x.y.example.com"))
        for v in (
            None,
            "https://example.com",
            "x.example.com:443",
            "x..example.com",
            "a.example.com..",
            "10.0.0.1",
            "::1",
            "*.127.0.0.1",
            "a.*.example.com",
            "xn--.example.com",
            "*.example",
            "x" * 64 + ".example.com",
            "x\n.example.com",
            " x.example.com",
            "x/y.example.com",
        ):
            with self.subTest(v=v), self.assertRaises(Refusal):
                domain(v)
        for v in (
            None,
            "",
            "api",
            "/api/",
            "/api//",
            "/./a",
            "/a/..",
            "/%2e",
            "/a?q",
            "/x\\y",
        ):
            with self.subTest(v=v), self.assertRaises(Refusal):
                path(v)

    def test_without_network_configuration_deploys_are_private(self):
        self.site.pop("network")
        self.assertEqual(
            self.plan(), dict(changed=False, ingress_revision=0, ingress=[])
        )
        with self.assertRaisesRegex(Refusal, "ingress_not_configured"):
            self.add()

    def test_first_plan_is_stable_and_upgrade_keeps_addresses(self):
        initial = deepcopy(self.dep)
        plan = self.plan(add=[dict(domain=self.host)])
        repeated = self.plan(add=[dict(domain="Music.Example.Com.")])
        self.assertEqual(plan, repeated)
        self.assertEqual(initial, self.dep)
        ing = self.add()
        self.assertEqual(
            plan["ingress"],
            [
                dict(
                    ingress_id=ing,
                    domain=self.host,
                    path="/",
                    edges=["bj"],
                    endpoint="web",
                    service="web",
                    access="public",
                    strategy="single",
                    backends=[dict(group="default", weight=100)],
                )
            ],
        )
        same = self.plan(add=[dict(domain=self.host)])
        self.assertFalse(same["changed"])
        self.assertEqual(same["ingress_revision"], 1)
        original = deepcopy(self.dep)
        self.apply(add=[dict(domain="example.net")])
        self.assertEqual(self.dep["ingress_revision"], 2)
        self.assertIn(original["ingress"][0], self.dep["ingress"])
        self.assertEqual(self.dep["ingress"][0]["edges"], ["sh"])
        self.scope["actions"].clear()
        self.assertFalse(self.plan()["changed"])
        self.endpoints.pop("web")
        with self.assertRaisesRegex(Refusal, "unknown_endpoint"):
            self.plan()

    def test_service_assignment_is_site_owned_and_unforgeable(self):
        route = self.plan(add=[dict(domain=self.host)])["ingress"][0]
        self.assertEqual(route["service"], "web")
        self.web["service"] = "release-service"
        route = self.plan(add=[dict(domain=self.host)])["ingress"][0]
        self.assertEqual(route["service"], "release-service")
        self.project["endpoint_services"] = {"web": "polaris-ra"}
        route = self.plan(add=[dict(domain=self.host)])["ingress"][0]
        self.assertEqual(route["service"], "polaris-ra")
        with self.assertRaisesRegex(Refusal, "invalid_fields"):
            self.plan(add=[dict(domain=self.host, service="caller-service")])
        self.apply(add=[dict(domain=self.host)])
        with self.assertRaisesRegex(Refusal, "invalid_fields"):
            self.plan(expected_revision=1, update=[
                dict(ingress_id=route["ingress_id"], service="other")
            ])
        for mapping in (
            [],
            {"admin": "service"},
            {"other": "service"},
            {"web": ""},
            {"web": 7},
        ):
            with self.subTest(mapping=mapping), self.assertRaises(Refusal):
                self.project["endpoint_services"] = mapping
                self.plan()
        self.project["endpoint_services"] = {"web": "renamed"}
        changed = self.plan()
        self.assertTrue(changed["changed"])
        self.assertEqual(changed["ingress"][0]["service"], "renamed")

    def test_actor_and_environment_permissions_intersect(self):
        for key in ("actions", "domains", "edges", "endpoints", "deployments"):
            with self.subTest(key=key), self.assertRaisesRegex(Refusal, "denied"):
                previous = self.scope.pop(key)
                self.add()
            self.scope[key] = previous
        self.grant = Grant(self.site, "@local")
        with self.assertRaisesRegex(Refusal, "endpoint_denied"):
            self.add(endpoint="admin")
        with self.assertRaisesRegex(Refusal, "domain_denied"):
            self.plan(add=[dict(domain="unlisted.net")])
        self.project.pop("default_access")
        with self.assertRaisesRegex(Refusal, "access_required"):
            self.add()
        self.project["allowed_access"] = ["authenticated"]
        with self.assertRaisesRegex(Refusal, "access_denied"):
            self.add(access="public")
        self.add(access="authenticated")

    def test_updates_cannot_rebind_or_mutate_unapproved_entries(self):
        first = self.add()
        self.project["allowed_access"] = ["public", "authenticated"]
        self.apply(
            expected_revision=1, update=[dict(ingress_id=first, access="authenticated")]
        )
        self.assertEqual(self.dep["ingress"][0]["access"], "authenticated")
        with self.assertRaisesRegex(Refusal, "domain_conflict"):
            self.add()
        with self.assertRaisesRegex(Refusal, "denied"):
            self.scope["edges"] = ["sh"]
            self.plan(
                expected_revision=2, update=[dict(ingress_id=first, edges=["sh"])]
            )
        self.scope["edges"] = ["bj", "sh"]
        for change in (
            dict(remove=[dict(ingress_id=first)]),
            dict(expected_revision=1, remove=[dict(ingress_id=first)]),
            dict(
                expected_revision=2,
                update=[dict(ingress_id=first, domain="example.net")],
            ),
            dict(expected_revision=2, remove=[dict(ingress_id="someone-else")]),
            dict(
                expected_revision=2,
                update=[dict(ingress_id=first, edges=["sh"])],
                remove=[dict(ingress_id=first)],
            ),
            dict(
                expected_revision=2,
                remove=[dict(ingress_id=first)],
                add=[dict(domain=self.host.upper())],
            ),
            dict(add=[dict(domain=self.host), dict(domain=self.host.upper())]),
            dict(deployment="another", add=[dict(domain=self.host)]),
            dict(add=[]),
            dict(update=[]),
            dict(expected_revision=2),
        ):
            with self.subTest(change=change), self.assertRaises(Refusal):
                self.plan(**change)
        self.assertEqual(
            self.apply(expected_revision=2, remove=[dict(ingress_id=first)]), []
        )

    def test_subdomain_policies_and_zone_delegation_narrow_defaults(self):
        self.host = "music.dev.example.com"
        self.zone["policies"] = [
            dict(scope="*.dev.example.com", allowed_edges=["sh"], default_edge="sh")
        ]
        self.assertEqual(
            self.plan(add=[dict(domain=self.host)])["ingress"][0]["edges"], ["sh"]
        )
        with self.assertRaisesRegex(Refusal, "no_route_to_environment"):
            self.add(edges=["bj"])
        # A separately delegated zone has its own account and no parent fallback.
        self.site["network"]["zones"].append(
            dict(name="dev.example.com", allowed_edges=["bj"])
        )
        self.assertEqual(
            self.plan(add=[dict(domain=self.host)])["ingress"][0]["edges"], ["bj"]
        )
        self.site["network"]["edges"]["bj"]["offline"] = True
        self.assertEqual(
            self.plan(add=[dict(domain=self.host)])["ingress"][0]["edges"], ["bj"]
        )
        self.site["network"]["edges"]["bj"]["disabled"] = True
        with self.assertRaisesRegex(Refusal, "no_route_to_environment"):
            self.add()

    def test_visible_candidates_and_narrowed_policy(self):
        self.zone.pop("default_edge")
        with self.assertRaisesRegex(Refusal, "ambiguous_edge") as err:
            self.add()
        self.assertEqual(err.exception.details, {"edges": ["bj", "sh"]})
        self.scope["edges"] = ["bj"]
        self.assertEqual(
            self.plan(add=[dict(domain=self.host)])["ingress"][0]["edges"], ["bj"]
        )
        self.web["default"] = False
        with self.assertRaisesRegex(Refusal, "ambiguous_endpoint") as err:
            self.add()
        self.assertEqual(err.exception.details, {"endpoints": ["web"]})
        self.web["default"] = True
        self.project["allowed_access"] = ["authenticated", "public"]
        self.zone["policies"] = [
            dict(
                scope=self.host,
                default_access="authenticated",
                allowed_edges=["bj", "sh"],
            ),
            dict(
                scope="*.example.com",
                allowed_access=["authenticated"],
                allowed_edges=["bj"],
            ),
        ]
        self.scope["edges"] = ["bj", "sh"]
        with self.assertRaisesRegex(Refusal, "access_denied"):
            self.add(access="public")
        with self.assertRaisesRegex(Refusal, "no_route_to_environment"):
            self.add(edges=["sh"])
        self.add()
        self.assertEqual(self.dep["ingress"][0]["access"], "authenticated")

    def test_explicit_multi_edge_order_and_weighted_groups(self):
        self.project["groups"] = dict(
            stable=["one", "two"], canary=["three"], overlap=["two"]
        )
        backends = [dict(group="stable", weight=90), dict(group="canary", weight=10)]
        for extra in (
            dict(edges=["bj", "sh"]),
            dict(edges=["bj", "bj"], strategy="failover"),
            dict(edges=["bj", "unconfigured"], strategy="active_active"),
            dict(edges=["bj"], strategy="active_active"),
            dict(backends=[dict(group="stable", weight=95)]),
            dict(backends=[dict(group="stable", weight=True)]),
            dict(backends=[dict(group="bad", weight=100)]),
            dict(backends=[backends[0], dict(group="overlap", weight=10)]),
        ):
            with self.subTest(extra=extra), self.assertRaises(Refusal):
                self.add(**dict({"backends": backends}, **extra))
        self.add(edges=["sh", "bj"], strategy="failover", backends=backends)
        self.assertEqual(self.dep["ingress"][0]["edges"], ["sh", "bj"])
        self.assertEqual(self.dep["ingress"][0]["backends"], backends)

    def test_exact_host_beats_wildcard_only_with_authorized_exception(self):
        self.foreign(domain="*.example.com")
        with self.assertRaisesRegex(Refusal, "override_denied"):
            self.add()
        self.project["allow_override"] = True
        plan = self.plan(add=[dict(domain=self.host, path="/api")])
        self.assertEqual(plan["affected"], [dict(reason="override", domain=self.host)])
        route = self.add(path="/api")
        self.apply(expected_revision=1, remove=[dict(ingress_id=route)])
        self.assertTrue(self.dep["ingress"][0]["deny"])
        with self.assertRaisesRegex(Refusal, "inherit_denied"):
            self.plan(
                expected_revision=2, remove=[dict(ingress_id=route, fallback="inherit")]
            )
        self.project["allow_inherit"] = True
        self.grant = Grant(self.site, "@local")
        inherited = self.plan(
            expected_revision=2, remove=[dict(ingress_id=route, fallback="inherit")]
        )
        self.assertEqual(inherited["ingress"], [])
        self.assertEqual(inherited["affected"][0]["deployment"], "other")

    def test_deny_can_be_reopened_only_by_its_owner_with_explicit_revision(self):
        self.foreign(domain="*.example.com")
        self.project["allow_override"] = True
        route = self.add()
        self.apply(expected_revision=1, remove=[dict(ingress_id=route)])
        with self.assertRaisesRegex(Refusal, "revision_required"):
            self.add()
        with self.assertRaisesRegex(Refusal, "stale_revision"):
            self.plan(expected_revision=1, add=[dict(domain=self.host)])
        reopened = self.apply(expected_revision=2, add=[dict(domain=self.host)])
        self.assertNotIn("deny", reopened[0])
        self.assertEqual(reopened[0]["ingress_id"], route)

    def test_wildcard_requires_explicit_scope(self):
        self.host = "*.example.com"
        with self.assertRaisesRegex(Refusal, "wildcard_denied"):
            self.add()
        self.project["allow_wildcard"] = True
        self.add()

    def test_cross_project_path_and_host_ownership(self):
        self.foreign()
        with self.assertRaisesRegex(Refusal, "domain_conflict"):
            self.add(edges=["sh"])
        with self.assertRaisesRegex(Refusal, "path_not_delegated"):
            self.add(path="/api")
        self.project["shared_paths"] = {self.host: ["/api"]}
        with self.assertRaisesRegex(Refusal, "shared_host_edge_conflict"):
            self.add(path="/api", edges=["sh"])
        ing = self.add(path="/api")
        denied = self.apply(expected_revision=1, remove=[dict(ingress_id=ing)])
        self.assertTrue(denied[0]["deny"])

    def test_parent_prefix_uses_complete_path_segments(self):
        self.add(path="/api")
        self.add(path="/apix")
        self.add(path="/api/private")
        routes = {r["path"]: r["ingress_id"] for r in self.dep["ingress"]}
        self.apply(
            expected_revision=3,
            remove=[
                dict(ingress_id=routes["/apix"]),
                dict(ingress_id=routes["/api/private"]),
            ],
        )
        self.assertEqual(
            [r["path"] for r in self.dep["ingress"]], ["/api", "/api/private"]
        )
        self.assertTrue(self.dep["ingress"][1]["deny"])
