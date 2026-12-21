"""Logins for more people, two-step sign-in and the lock after wrong passwords (5.22.0)."""
import argparse
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_users
import noc_web

PASS = "synthetic-owner-pass"
PASS2 = "synthetic-other-pass"


class TestCodes(unittest.TestCase):
    SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"      # the test key of RFC 6238

    def test_rfc_6238_values(self):
        for at, code in ((59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (20000000000, "353130")):
            self.assertEqual(noc_users.totp(self.SECRET, at // 30), code)

    def test_one_step_early_or_late_only(self):
        now = 1111111109
        for offset, good in ((0, True), (-30, True), (30, True), (-60, False), (60, False)):
            code = noc_users.totp(self.SECRET, (now + offset) // 30)
            self.assertEqual(noc_users.totp_step(self.SECRET, code, now) is not None, good, offset)
        for bad in ("", None, "12345", "abcdef", "١٢٣٤٥٦"):
            self.assertIsNone(noc_users.totp_step(self.SECRET, bad, now))


class TestClientIp(unittest.TestCase):
    def test_forwarded_address_counts_only_from_a_trusted_proxy(self):
        ip = noc_users.client_ip
        local = ["127.0.0.1", "10.0.0.0/8"]
        self.assertEqual(ip("203.0.113.9", "198.51.100.1", local), "203.0.113.9")
        self.assertEqual(ip("127.0.0.1", "198.51.100.1", local), "198.51.100.1")
        # what the visitor wrote in front of the proxy's own entry is not believed
        self.assertEqual(ip("127.0.0.1", "1.2.3.4, 198.51.100.1", local), "198.51.100.1")
        self.assertEqual(ip("127.0.0.1", "198.51.100.1, 10.1.1.1", local), "198.51.100.1")
        self.assertEqual(ip("127.0.0.1", "nonsense", local), "127.0.0.1")
        self.assertEqual(ip("127.0.0.1", None, "not a list"), "127.0.0.1")


class LoginCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        settings = os.path.join(self.tmp.name, "noc_settings.json")
        with open(settings, "w", encoding="utf-8") as f:
            json.dump({"auth_user": "Boss", "auth_pass": PASS, "secret_key": "k" * 40}, f)
        self.users_file = os.path.join(self.tmp.name, "noc_users.json")
        for patch in (mock.patch.object(noc_web, "SETTINGS_FILE", settings),
                      mock.patch.object(noc_web, "USERS_FILE", self.users_file),
                      mock.patch.dict(noc_web._cfg, {"auth_user": "Boss", "auth_pass": PASS}),
                      mock.patch.object(noc_web, "login_guard", noc_users.LoginGuard()),
                      # other test files switch this on; then errors are raised instead of answered with 500
                      mock.patch.dict(noc_web.app.config, {"TESTING": False}),
                      mock.patch.object(noc_web, "log_event")):
            patch.start()
            self.addCleanup(patch.stop)
        noc_web._cfg.pop("auth_pass_hash", None)
        noc_web._new_2fa.clear()
        noc_web.users._used_steps.clear()
        self.boss = self.signed_in("Boss", PASS)

    def post(self, client, name, password, **kw):
        return client.post("/login", data={"username": name, "password": password}, **kw)

    def signed_in(self, name, password):
        client = noc_web.app.test_client()
        self.assertEqual(self.post(client, name, password).location, "/")
        return client

    def is_in(self, client):
        return client.get("/api/account").status_code == 200

    def add(self, name="Anna", role="viewer"):
        r = self.boss.post("/api/users", json={"name": name, "password": PASS2, "role": role})
        self.assertEqual(r.status_code, 200, r.get_json())
        return r.get_json()["user"]["id"]

    def turn_on(self, client, password):
        secret = client.post("/api/account/2fa/start", json={"current_pass": password}).get_json()["secret"]
        # the code of the step before now, so the test can still use the current one
        code = noc_users.totp(secret, int(time.time() // 30) - 1)
        r = client.post("/api/account/2fa/enable", json={"code": code})
        self.assertEqual(r.status_code, 200, r.get_json())
        return secret, r.get_json()["backup_codes"]


class TestLock(LoginCase):
    def test_right_password_does_not_open_a_lock(self):
        client = noc_web.app.test_client()
        for _ in range(noc_users.MAX_FAILS):
            self.assertEqual(self.post(client, "Boss", "wrong").status_code, 200)
        r = self.post(client, "Boss", PASS)
        self.assertEqual(r.status_code, 429)
        self.assertIn("Too many wrong tries", r.get_data(as_text=True))
        self.assertTrue(self.is_in(self.boss))                       # people who are in stay in
        with mock.patch.object(noc_users.time, "time", return_value=time.time() + noc_users.LOCK_SECONDS + 1):
            self.assertEqual(self.post(client, "Boss", PASS).location, "/")

    def test_a_stranger_locks_only_himself_out(self):
        client = noc_web.app.test_client()
        for _ in range(noc_users.MAX_FAILS):
            self.post(client, "Boss", "wrong", environ_base={"REMOTE_ADDR": "203.0.113.9"})
        self.assertEqual(self.post(client, "Boss", PASS, environ_base={"REMOTE_ADDR": "203.0.113.9"}).status_code, 429)
        self.assertEqual(self.post(client, "Boss", PASS, environ_base={"REMOTE_ADDR": "192.0.2.7"}).location, "/")

    def test_many_names_from_one_address(self):
        client = noc_web.app.test_client()
        for i in range(noc_users.IP_MAX_FAILS):
            noc_web.login_guard.fail((("ip", "127.0.0.1"), noc_users.IP_MAX_FAILS))
        self.assertEqual(self.post(client, "Boss", PASS).status_code, 429)

    def test_success_clears_the_count(self):
        client = noc_web.app.test_client()
        for _ in range(3):
            for _ in range(noc_users.MAX_FAILS - 1):
                self.post(client, "Boss", "wrong")
            self.assertEqual(self.post(client, "Boss", PASS).location, "/")

    def test_guessing_the_current_password_locks_too(self):
        for _ in range(noc_users.MAX_FAILS):
            r = self.boss.post("/api/account/password", json={"current_pass": "x", "new_pass": PASS2})
            self.assertEqual(r.status_code, 403)
        r = self.boss.post("/api/account/password", json={"current_pass": PASS, "new_pass": PASS2})
        self.assertEqual(r.status_code, 429)


class TestTwoStep(LoginCase):
    def test_password_alone_is_not_enough(self):
        secret, _codes = self.turn_on(self.boss, PASS)
        self.assertTrue(self.is_in(self.boss))
        client = noc_web.app.test_client()
        self.assertEqual(self.post(client, "Boss", PASS).location, "/login/code")
        self.assertFalse(self.is_in(client))
        self.assertEqual(client.get("/").location, "/login")
        self.post(client, "Boss", PASS)
        code = noc_users.totp(secret, int(time.time() // 30))
        self.assertEqual(client.post("/login/code", data={"code": code}).location, "/")
        self.assertTrue(self.is_in(client))
        # the same code does not work a second time
        other = noc_web.app.test_client()
        self.post(other, "Boss", PASS)
        self.assertEqual(other.post("/login/code", data={"code": code}).status_code, 200)
        self.assertFalse(self.is_in(other))

    def test_backup_code_works_once_and_is_not_stored(self):
        _secret, codes = self.turn_on(self.boss, PASS)
        self.assertEqual(len(set(codes)), noc_users.BACKUP_CODES)
        with open(self.users_file, encoding="utf-8") as f:
            self.assertNotIn(codes[0], f.read())
        for good in (True, False):
            client = noc_web.app.test_client()
            self.post(client, "Boss", PASS)
            client.post("/login/code", data={"code": codes[0].upper()})
            self.assertEqual(self.is_in(client), good)
        self.assertEqual(self.boss.get("/api/account").get_json()["backup_left"], noc_users.BACKUP_CODES - 1)

    def test_wrong_codes_lock_the_person_from_every_address(self):
        _secret, codes = self.turn_on(self.boss, PASS)
        client = noc_web.app.test_client()
        self.post(client, "Boss", PASS)
        for i in range(noc_users.MAX_FAILS):
            client.post("/login/code", data={"code": "zz"}, environ_base={"REMOTE_ADDR": f"192.0.2.{i}"})
        self.assertEqual(client.post("/login/code", data={"code": codes[0]}).status_code, 429)

    def test_code_page_needs_the_password_first_and_runs_out(self):
        self.turn_on(self.boss, PASS)
        client = noc_web.app.test_client()
        self.assertEqual(client.get("/login/code").location, "/login")
        self.post(client, "Boss", PASS)
        with mock.patch.object(noc_web.time, "time", return_value=time.time() + noc_web.PENDING_SECONDS + 1):
            self.assertEqual(client.get("/login/code").location, "/login")

    def test_turning_it_on_and_off_needs_the_password_and_ends_other_sessions(self):
        other = self.signed_in("Boss", PASS)
        self.assertEqual(self.boss.post("/api/account/2fa/start", json={}).status_code, 403)
        self.assertEqual(self.boss.post("/api/account/2fa/enable", json={"code": "123456"}).status_code, 400)
        self.turn_on(self.boss, PASS)
        self.assertFalse(self.is_in(other))
        self.assertEqual(self.boss.post("/api/account/2fa/disable", json={"current_pass": "x"}).status_code, 403)
        self.assertEqual(self.boss.post("/api/account/2fa/disable", json={"current_pass": PASS}).status_code, 200)
        self.signed_in("Boss", PASS)

    def test_reset_from_the_command_line(self):
        self.turn_on(self.boss, PASS)
        with mock.patch("builtins.print"):
            noc_web.main(argparse.Namespace(host="127.0.0.1", port=1, reset_2fa="Boss"))
        self.signed_in("Boss", PASS)
        with self.assertRaises(SystemExit):
            noc_web.main(argparse.Namespace(host="127.0.0.1", port=1, reset_2fa="nobody"))

    def test_damaged_users_file_does_not_switch_2fa_off(self):
        self.turn_on(self.boss, PASS)
        with open(self.users_file, "w", encoding="utf-8") as f:
            f.write("{broken")
        client = noc_web.app.test_client()
        self.assertEqual(self.post(client, "Boss", PASS).status_code, 500)
        self.assertIsNone(client.get_cookie("session"))


class TestPeople(LoginCase):
    def test_add_sign_in_and_delete(self):
        uid = self.add()
        anna = self.signed_in("anna", PASS2)
        with open(self.users_file, encoding="utf-8") as f:
            self.assertNotIn(PASS2, f.read())
        self.assertEqual(self.boss.delete("/api/users", json={"id": uid}).status_code, 200)
        self.assertFalse(self.is_in(anna))
        self.assertIsNone(self.post(noc_web.app.test_client(), "anna", PASS2).location)

    def test_bad_new_logins(self):
        self.add()
        for data in ({"name": "boss", "password": PASS2, "role": "viewer"}, {"name": "ANNA", "password": PASS2, "role": "viewer"},
                     {"name": "a b", "password": PASS2, "role": "viewer"}, {"name": "<b>", "password": PASS2, "role": "viewer"},
                     {"name": "", "password": PASS2, "role": "viewer"}, {"name": "x", "password": "short", "role": "viewer"},
                     {"name": "x", "password": PASS2, "role": "owner"}, {}):
            self.assertEqual(self.boss.post("/api/users", json=data).status_code, 400, data)
        self.assertEqual(len(self.boss.get("/api/users").get_json()), 2)
        r = self.boss.post("/api/settings", json={"auth_user": "Anna", "current_pass": PASS})
        self.assertEqual(r.status_code, 400)

    def test_nothing_secret_in_the_list(self):
        self.add()
        self.turn_on(self.boss, PASS)
        for user in self.boss.get("/api/users").get_json():
            self.assertEqual(set(user), {"id", "name", "role", "twofa", "backup_left", "is_owner", "is_me"})
        settings = self.boss.get("/api/settings").get_json()
        self.assertNotIn("secret_key", settings)

    def test_new_role_counts_at_once_and_new_password_signs_out(self):
        uid = self.add(role="admin")
        anna = self.signed_in("Anna", PASS2)
        self.assertEqual(anna.get("/api/users").status_code, 200)
        self.boss.put("/api/users", json={"id": uid, "role": "viewer"})
        self.assertEqual(anna.get("/api/users").status_code, 403)
        self.boss.put("/api/users", json={"id": uid, "password": "synthetic-third-pass"})
        self.assertFalse(self.is_in(anna))

    def test_administrators_cannot_touch_the_owner(self):
        self.add(role="admin")
        anna = self.signed_in("Anna", PASS2)
        for method, data in (("PUT", {"password": PASS2}), ("PUT", {"reset_2fa": True}), ("PUT", {"role": "viewer"}), ("DELETE", {})):
            self.assertEqual(anna.open("/api/users", method=method, json={"id": "owner", **data}).status_code, 403)
        r = anna.post("/api/settings", json={"new_pass": PASS2, "current_pass": PASS})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(anna.get("/api/settings").get_json()["is_owner"])
        self.assertTrue(self.is_in(self.boss))

    def test_reset_somebody_elses_2fa(self):
        uid = self.add()
        self.turn_on(self.signed_in("Anna", PASS2), PASS2)
        self.assertEqual(self.post(noc_web.app.test_client(), "Anna", PASS2).location, "/login/code")
        self.boss.put("/api/users", json={"id": uid, "reset_2fa": True})
        self.signed_in("Anna", PASS2)

    def test_changing_my_own_password(self):
        self.add()
        for name, old in (("Anna", PASS2), ("Boss", PASS)):
            me, other = self.signed_in(name, old), self.signed_in(name, old)
            new = "synthetic-new-" + name
            self.assertEqual(me.post("/api/account/password", json={"current_pass": old, "new_pass": "short"}).status_code, 400)
            self.assertEqual(me.post("/api/account/password", json={"current_pass": old, "new_pass": new}).status_code, 200)
            self.assertTrue(self.is_in(me))
            self.assertFalse(self.is_in(other))
            self.signed_in(name, new)

    def test_cookie_of_an_older_version_must_sign_in_again(self):
        client = noc_web.app.test_client()
        with client.session_transaction() as sess:
            sess["logged_in"] = True
            sess["username"] = "Boss"
        self.assertFalse(self.is_in(client))

    def test_users_are_part_of_a_backup(self):
        self.assertIn("noc_users.json", noc_web._data_files())
        self.assertTrue(noc_users.valid_file({"users": []}))
        for bad in ([], {}, {"users": [{}]}, {"users": [{"id": "owner", "name": "x", "role": "admin", "pass_hash": "h"}]}):
            self.assertFalse(noc_users.valid_file(bad), bad)


class TestViewer(LoginCase):
    def setUp(self):
        super().setUp()
        self.add()
        self.anna = self.signed_in("Anna", PASS2)

    def test_every_route_is_closed_unless_it_is_on_the_list(self):
        open_get = {"/", "/console", "/overview", "/api/overview", "/api/history", "/api/calendar", "/api/status",
                    "/report", "/report/<path:ip>", "/export/servers.csv", "/export/outages.csv", "/api/account"}
        open_post = {"/api/refresh", "/api/account/password", "/api/account/2fa/start", "/api/account/2fa/enable",
                     "/api/account/2fa/disable"}
        no_login = {"/login", "/login/code", "/logout", "/favicon.ico", "/status", "/checkin/<token>",
                    "/static/<path:filename>", "/desktop-login"}
        checked = 0
        with mock.patch.object(noc_web, "do_scan"):
            for rule in noc_web.app.url_map.iter_rules():
                if rule.rule in no_login:
                    continue
                url = rule.rule.replace("<path:ip>", "192.0.2.1")
                for method in rule.methods - {"HEAD", "OPTIONS"}:
                    is_open = rule.rule in (open_get if method == "GET" else open_post)
                    status = self.anna.open(url, method=method, json=None if method == "GET" else {}).status_code
                    if is_open and rule.rule.startswith("/api/account/"):
                        continue                      # 403 there means: wrong current password
                    self.assertEqual(status == 403, not is_open, (method, rule.rule, status))
                    checked += 1
        self.assertGreater(checked, 40)

    def test_no_logins_or_keys_of_servers(self):
        node = {"name": "NAS", "ip": "192.0.2.5", "api_key": "KEY-1", "mac": "00:11:22:33:44:55", "rustdesk_id": "RD-1",
                "shares": [{"user": "u", "pass": "SHARE-1"}], "check": {"type": "checkin", "minutes": 5, "token": "TOKEN-1"}}
        with mock.patch.object(noc_web, "nodes", [node]):
            for client, visible in ((self.boss, True), (self.anna, False)):
                for url in ("/api/status", "/api/overview", "/report", "/report/192.0.2.5", "/export/servers.csv"):
                    text = client.get(url).get_data(as_text=True)
                    if url == "/api/status":
                        self.assertIn("NAS", text)
                    for secret in ("KEY-1", "SHARE-1", "TOKEN-1", "RD-1"):
                        if not visible or url != "/api/status":
                            self.assertNotIn(secret, text, url)
        self.assertEqual(node["check"]["token"], "TOKEN-1")      # the real list is not touched


if __name__ == "__main__":
    unittest.main()
