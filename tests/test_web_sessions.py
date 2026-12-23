"""Verify site-scoped web sessions with disposable credentials and PostgreSQL."""

from contextlib import closing
import os
import secrets
import unittest
from unittest.mock import patch

from sdk.contract import Refusal, compact
from tests import test_management
from web import sessions


class WebSessions(unittest.TestCase):
    def setUp(self):
        site = test_management.Trial()
        self.addCleanup(site.doCleanups)
        site.setUp()
        self.db, self.site = site.db, site.site
        self.operator, self.reader = secrets.token_hex(32), secrets.token_hex(32)
        self.site["grants"]["operator"]["token_env"] = "TEST_OPERATOR_LOGIN"
        self.site["grants"]["readonly"]["token_env"] = "TEST_READER_LOGIN"
        site.write()
        env = patch.dict(os.environ, TEST_OPERATOR_LOGIN=self.operator, TEST_READER_LOGIN=self.reader)
        env.start()
        self.addCleanup(env.stop)
        self.headers = {"Origin": "https://console.example.org", "Host": "console.example.org",
                        "X-Loom-Console": "1", "Sec-Fetch-Site": "same-origin"}

    def login(self, token, previous=None):
        headers = dict(previous or self.headers, Authorization="Bearer " + token)
        result, setting = sessions.handle(
            self.db, self.site, headers, "browser_login", dict(remember=True))
        self.assertTrue(result["authenticated"])
        self.assertIn("Max-Age=2592000", setting)
        return dict(self.headers, Cookie=setting.split(";")[0],
                    **{"X-Loom-Console": result["ref"]}), result["expires_at"]

    def test_persistence_and_independent_devices(self):
        one, _ = self.login(self.operator)
        two, _ = self.login(self.operator)
        with closing(self.db.reopen()) as db:
            self.assertEqual(sessions.authenticate(db, db.base_site(), one), "operator")
            stored = compact(db.all(sessions.KIND))
            self.assertNotIn(self.operator, stored)
            self.assertNotIn(one["Cookie"].split("=")[1], stored)
            answer, header = sessions.handle(db, self.site, one, "browser_logout", {})
            self.assertFalse(answer["authenticated"])
            self.assertIn("Max-Age=0", header)
        self.assertEqual(sessions.authenticate(self.db, self.site, two), "operator")
        with self.assertRaisesRegex(Refusal, "login_required"):
            sessions.authenticate(self.db, self.site, one)

    def test_expiry_rotation_and_scope(self):
        headers, end = self.login(self.operator)
        with patch("web.sessions.now", return_value=end):
            self.assertFalse(sessions.handle(
                self.db, self.site, headers, "browser_resume", {})[0]["authenticated"])
        self.assertFalse(self.db.all(sessions.KIND))
        headers, _ = self.login(self.operator)
        with patch.dict(os.environ, TEST_OPERATOR_LOGIN=secrets.token_hex(32)):
            with self.assertRaisesRegex(Refusal, "login_required"):
                sessions.authenticate(self.db, self.site, headers)
        self.assertFalse(self.db.all(sessions.KIND))
        headers, _ = self.login(self.operator)
        self.site["grants"]["operator"]["actions"] = []
        with self.assertRaisesRegex(Refusal, "login_required"):
            sessions.authenticate(self.db, self.site, headers)

    def test_different_tab_cannot_change_the_operator(self):
        first, _ = self.login(self.reader)
        second, _ = self.login(self.operator, first)
        self.assertEqual(len(self.db.all(sessions.KIND)), 1)
        self.assertEqual(sessions.authenticate(self.db, self.site, second), "operator")
        old_tab = dict(first, Cookie=second["Cookie"])
        with self.assertRaisesRegex(Refusal, "login_required"):
            sessions.authenticate(self.db, self.site, old_tab)
        with self.assertRaisesRegex(Refusal, "login_required"):
            sessions.handle(self.db, self.site, old_tab, "browser_logout", {})
        self.assertEqual(sessions.authenticate(self.db, self.site, second), "operator")

    def test_browser_and_api_auth_stay_separate(self):
        headers, _ = self.login(self.reader)
        for change in ({"Origin": "https://other.example.org"},
                       {"Origin": "http://console.example.org"}, {"Origin": "null"},
                       {"X-Loom-Console": ""}, {"Sec-Fetch-Site": "same-site"}):
            with self.subTest(change=change), self.assertRaisesRegex(Refusal, "denied"):
                sessions.authenticate(self.db, self.site, dict(headers, **change))
        auth = {"Authorization": "Bearer " + self.operator}
        with self.assertRaisesRegex(Refusal, "denied"):
            sessions.handle(self.db, self.site, auth, "browser_login", dict(remember=True))
        self.assertEqual(sessions.authenticate(self.db, self.site, auth), "operator")
        with self.assertRaisesRegex(Refusal, "denied"):
            sessions.authenticate(self.db, self.site, dict(headers, **auth))
