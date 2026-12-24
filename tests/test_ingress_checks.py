"""The node certificate alone must never mark a business route as available."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from providers import checks
from sdk.contract import Refusal


class PublicProbe(unittest.TestCase):
    def setUp(self):
        self.opts = dict(contains="marker")
        self.site = dict(
            network=dict(edges=dict(east=dict(address="192.0.2.1"))),
            environments=dict(
                prod=dict(ingress=dict(projects=dict(app=dict(probe=self.opts))))
            ),
        )
        self.route = dict(
            domain="app.example.com",
            path="/api",
            access="public",
            endpoint="web",
            service="polaris-ra",
            ingress_id="ing-test",
        )
        self.dep = dict(ingress=[self.route], project="app", environment="prod")
        self.item = dict(
            domain="app.example.com", sample="app.example.com", edge="east",
            services=["polaris-ra"],
        )

    def test_wrong_path_or_content(self):
        with patch.object(
            checks, "_request", return_value=(200, "ing-test", b"other")
        ) as req:
            with self.assertRaisesRegex(Refusal, "business_not_ready"):
                checks.business(self.site, self.dep, [self.item])
            req.return_value = (200, "other", b"marker")
            with self.assertRaisesRegex(Refusal, "wrong_route"):
                checks.business(self.site, self.dep, [self.item])
            self.opts["path"] = "/api-elsewhere"
            with self.assertRaisesRegex(Refusal, "invalid_probe"):
                checks.business(self.site, self.dep, [self.item])
            self.assertEqual(req.call_count, 2)
            self.assertNotIn("business", self.item)

    def test_receipts_name_the_assigned_service(self):
        with patch.object(
            checks, "_request", return_value=(200, "ing-test", b"marker")
        ):
            checks.business(self.site, self.dep, [self.item])
        self.assertEqual(self.item["services"], ["polaris-ra"])
        self.assertEqual(
            self.item["requests"],
            [dict(ingress_id="ing-test", service="polaris-ra", status=200, path="/api")],
        )

    def test_stale_service_inventory_is_rejected_before_probing(self):
        self.item["services"] = ["stale"]
        with patch.object(checks, "_request") as req:
            with self.assertRaisesRegex(Refusal, "service_assignment_mismatch"):
                checks.business(self.site, self.dep, [self.item])
            req.assert_not_called()

    def test_directory_probe_preserves_one_final_slash_and_route_boundary(self):
        with patch.object(checks, "_request", return_value=(200, "ing-test", b"marker")) as req:
            self.opts["path"] = "/api/webui/"
            checks.business(self.site, self.dep, [self.item])
            self.assertEqual(req.call_args.args[2], "/api/webui/")
            for invalid in ("/api//", "//", "/api/../", "/api/x//y/", "/api-else/", "/" + "a" * 1023 + "/"):
                with self.subTest(invalid=invalid), self.assertRaises(Refusal):
                    self.opts["path"] = invalid
                    checks.business(self.site, self.dep, [self.item])
            self.assertEqual(req.call_count, 1)

    def test_protected_route_requires_both_challenge_and_business(self):
        self.route["access"] = "authenticated"
        with TemporaryDirectory() as work, patch.object(checks, "_request") as req:
            req.return_value = (401, "ing-test", b"")
            with self.assertRaisesRegex(Refusal, "authenticated_probe_missing"):
                checks.business(self.site, self.dep, [self.item])
            path = Path(work) / "grant"
            path.write_bytes(b"Basic dGVzdDp0ZXN0")
            self.opts["authorization_file"] = str(path)
            req.side_effect = [(401, "ing-test", b""), (200, "ing-test", b"marker")]
            checks.business(self.site, self.dep, [self.item])
            self.assertEqual(self.item["business"], "passed")
            self.assertNotIn("Basic", str(self.item))
