"""Changing the login in App Settings (5.21.0): works at once, kept only as a hash."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_web

OLD = "synthetic-old-pass"
NEW = "synthetic-new-pass-2"


class TestPasswordChange(unittest.TestCase):
    def setUp(self):
        noc_web.app.config["TESTING"] = True
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "noc_settings.json")
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"auth_user": "tester", "auth_pass": OLD, "keep_me": 1}, f)
        self.patches = [
            mock.patch.object(noc_web, "SETTINGS_FILE", self.path),
            mock.patch.dict(noc_web._cfg, {"auth_user": "tester", "auth_pass": OLD}),
            mock.patch.object(noc_web, "log_event"),
            mock.patch.object(noc_web, "SCAN_INTERVAL", 30),
            mock.patch.object(noc_web, "PING_TIMEOUT", 2),
        ]
        for p in self.patches:
            p.start()
        noc_web._cfg.pop("auth_pass_hash", None)
        self.client = noc_web.app.test_client()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def login(self, user, password, client=None):
        r = (client or noc_web.app.test_client()).post("/login", data={"username": user, "password": password})
        return r.status_code == 302

    def saved(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def test_first_run_plain_password_still_works(self):
        self.assertTrue(self.login("tester", OLD))
        self.assertFalse(self.login("tester", "wrong"))
        self.assertFalse(self.login("someone", OLD))

    def test_change_works_without_restart_and_is_hashed(self):
        self.assertTrue(self.login("tester", OLD, self.client))
        r = self.client.post("/api/settings", json={"new_pass": NEW, "current_pass": OLD})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertTrue(self.login("tester", NEW))
        self.assertFalse(self.login("tester", OLD))
        data = self.saved()
        self.assertNotIn("auth_pass", data)
        self.assertNotIn(NEW, json.dumps(data))
        self.assertTrue(data["auth_pass_hash"])
        self.assertEqual(data["keep_me"], 1)

    def test_wrong_current_password_is_refused(self):
        self.login("tester", OLD, self.client)
        r = self.client.post("/api/settings", json={"new_pass": NEW, "current_pass": "nope"})
        self.assertEqual(r.status_code, 403)
        self.assertTrue(self.login("tester", OLD))
        self.assertNotIn("auth_pass_hash", self.saved())

    def test_short_password_is_refused(self):
        self.login("tester", OLD, self.client)
        r = self.client.post("/api/settings", json={"new_pass": "short", "current_pass": OLD})
        self.assertEqual(r.status_code, 400)
        self.assertTrue(self.login("tester", OLD))

    def test_hash_and_plain_password_cannot_be_posted_directly(self):
        self.login("tester", OLD, self.client)
        r = self.client.post("/api/settings", json={"auth_pass": "x" * 12, "auth_pass_hash": "pbkdf2:fake"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(self.login("tester", OLD))
        self.assertNotIn("auth_pass_hash", self.saved())
        self.assertEqual(self.saved()["auth_pass"], OLD)

    def test_username_change_needs_current_password(self):
        self.login("tester", OLD, self.client)
        self.assertEqual(self.client.post("/api/settings", json={"auth_user": "other"}).status_code, 403)
        self.assertEqual(self.client.post("/api/settings", json={"auth_user": "other", "current_pass": OLD}).status_code, 200)
        self.assertTrue(self.login("other", OLD))
        self.assertFalse(self.login("tester", OLD))
        # saving with the same username needs no password
        self.assertEqual(self.client.post("/api/settings", json={"auth_user": "other", "rdp_button": "link"}).status_code, 200)

    def test_settings_never_send_the_password(self):
        self.login("tester", OLD, self.client)
        out = self.client.get("/api/settings").get_json()
        self.assertNotIn("auth_pass", out)
        self.assertTrue(out["auth_pass_set"])
        self.client.post("/api/settings", json={"new_pass": NEW, "current_pass": OLD})
        out = self.client.get("/api/settings").get_json()
        self.assertNotIn("auth_pass_hash", out)
        self.assertNotIn("auth_pass", out)
        self.assertTrue(out["auth_pass_set"])

    def test_restart_with_hash_keeps_it_and_makes_no_new_password(self):
        cfg = {"auth_user": "tester", "auth_pass_hash": noc_web.generate_password_hash(NEW), "secret_key": "s" * 64}
        with mock.patch("builtins.print") as printed:
            out = noc_web._bootstrap_credentials(dict(cfg))
        self.assertNotIn("auth_pass", out)
        printed.assert_not_called()


if __name__ == "__main__":
    unittest.main()
