import json
import os
import sys
import tempfile
import unittest
from unittest import mock

# Ensure web module can be imported
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_web


class TestNocWebTemplatesAndStatic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        noc_web.app.config["TESTING"] = True
        cls.client = noc_web.app.test_client()

    def test_app_folders_configured(self):
        """Ensure template and static folders point to web/templates and web/static."""
        template_folder = noc_web.app.template_folder
        static_folder = noc_web.app.static_folder
        self.assertTrue(os.path.isdir(template_folder), f"Template folder missing: {template_folder}")
        self.assertTrue(os.path.isdir(static_folder), f"Static folder missing: {static_folder}")
        self.assertTrue(os.path.isfile(os.path.join(template_folder, "login.html")))
        self.assertTrue(os.path.isfile(os.path.join(template_folder, "dashboard.html")))
        self.assertTrue(os.path.isfile(os.path.join(static_folder, "css", "login.css")))
        self.assertTrue(os.path.isfile(os.path.join(static_folder, "css", "dashboard.css")))
        self.assertTrue(os.path.isfile(os.path.join(static_folder, "js", "dashboard.js")))

    def test_login_page_renders_with_template(self):
        """GET /login should render login.html and link to static/css/login.css."""
        response = self.client.get("/login")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn("REGTECHES NOC", html)
        self.assertIn("Network Operations Center", html)
        self.assertIn("/static/css/login.css", html)
        self.assertIn('name="username"', html)
        self.assertIn('name="password"', html)

    def test_login_invalid_credentials_renders_error(self):
        """POST /login with invalid credentials should show error message."""
        response = self.client.post("/login", data={"username": "wrong", "password": "wrong"})
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn("Invalid credentials", html)

    def test_login_success_and_authenticated_dashboard(self):
        """POST /login with valid credentials redirects and enables dashboard access."""
        auth_user = noc_web.AUTH_USER
        auth_pass = noc_web.AUTH_PASS

        # Prior to login, GET / should redirect to /login
        unauth_resp = self.client.get("/")
        self.assertEqual(unauth_resp.status_code, 302)
        self.assertIn("/login", unauth_resp.headers["Location"])

        # Authenticate
        with self.client:
            login_resp = self.client.post("/login", data={"username": auth_user, "password": auth_pass})
            self.assertEqual(login_resp.status_code, 302)

            # Login lands on the Overview; the console has its own address
            self.assertEqual(login_resp.headers["Location"], "/")
            dash_resp = self.client.get("/console")
            self.assertEqual(dash_resp.status_code, 200)
            dash_html = dash_resp.get_data(as_text=True)
            self.assertIn("REGTECHES NOC", dash_html)
            self.assertIn(f"v{noc_web.APP_VERSION}", dash_html)
            self.assertIn("/static/css/dashboard.css", dash_html)
            self.assertIn("/static/js/dashboard.js", dash_html)
            self.assertIn("cardsArea", dash_html)
            self.assertIn("logPanel", dash_html)

    def test_static_files_served_successfully(self):
        """Verify static CSS and JS assets are served with HTTP 200."""
        css_login_resp = self.client.get("/static/css/login.css")
        self.assertEqual(css_login_resp.status_code, 200)
        self.assertIn(".login-card", css_login_resp.get_data(as_text=True))

        css_dash_resp = self.client.get("/static/css/dashboard.css")
        self.assertEqual(css_dash_resp.status_code, 200)
        self.assertIn(".header", css_dash_resp.get_data(as_text=True))

        js_dash_resp = self.client.get("/static/js/dashboard.js")
        self.assertEqual(js_dash_resp.status_code, 200)
        self.assertIn("fetchStatus", js_dash_resp.get_data(as_text=True))


class TestSettings(unittest.TestCase):
    """Saving App Settings must not drop keys the dialog does not show."""

    def test_unknown_keys_survive_and_rdp_mode_reaches_the_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "noc_settings.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"auth_user": "u", "custom_key": {"a": 1}}, f)
            client = noc_web.app.test_client()
            with client.session_transaction() as sess:
                sess.update(noc_web.session_for(noc_web.users.get("owner")))
            with mock.patch.object(noc_web, "SETTINGS_FILE", path), \
                    mock.patch.dict(noc_web._cfg), mock.patch.object(noc_web, "log_event"), \
                    mock.patch.object(noc_web, "SCAN_INTERVAL", 30), mock.patch.object(noc_web, "PING_TIMEOUT", 2):
                self.assertEqual(client.get("/api/settings").get_json()["rdp_button"], "file")
                self.assertTrue(client.post("/api/settings", json={"rdp_button": "link"}).get_json()["ok"])
                self.assertIn("const RDP_LINK = true", client.get("/console").get_data(as_text=True))
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
        self.assertEqual(saved["custom_key"], {"a": 1})
        self.assertEqual(saved["rdp_button"], "link")


class TestOverview(unittest.TestCase):
    """Overview page and /api/overview, using temporary in-memory state only."""

    def setUp(self):
        noc_web.app.config["TESTING"] = True
        self.client = noc_web.app.test_client()
        self._saved = (noc_web.nodes, noc_web.node_statuses, set(noc_web.maintenance_ips))
        noc_web.nodes = [
            {"name": "A", "ip": "192.0.2.1", "group": "Servers"},
            {"name": "B", "ip": "192.0.2.2", "group": "Servers"},
            {"name": "C", "ip": "192.0.2.3", "group": "Network"},
            {"name": "D", "ip": "192.0.2.4", "group": "Network"},
        ]
        noc_web.node_statuses = {
            "192.0.2.1": {"online": True,  "ms": 10},
            "192.0.2.2": {"online": True,  "ms": 30},
            "192.0.2.3": {"online": False, "ms": 0},
            "192.0.2.4": {"online": False, "ms": 0},   # in maintenance below
        }
        noc_web.maintenance_ips = {"192.0.2.4"}
        p = mock.patch.dict(noc_web.service_info, {
            "192.0.2.1": {"type": "noc-agent", "cpu_pct": 10.0, "ram_pct": 40, "volumes": [
                {"label": "C:", "used_pct": 55.0, "free_gb": 45.0, "total_gb": 100.0}, {"label": "no numbers"}]},
            "192.0.2.2": {"type": "glances", "cpu_pct": 31.0, "ram_pct": 60,
                          "volumes": [{"label": "/data", "used_pct": 91.0}]},
            "192.0.2.5": {"type": "plex", "streams": 2},
            "192.0.2.6": {"type": "sabnzbd", "queue_count": 3, "queue_mb": 700.25},
            "192.0.2.3": {"error": "timeout", "cpu_pct": 99},
        }, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        noc_web.nodes, noc_web.node_statuses = self._saved[0], self._saved[1]
        noc_web.maintenance_ips = self._saved[2]

    def _login(self):
        resp = self.client.post("/login", data={"username": noc_web.AUTH_USER, "password": noc_web.AUTH_PASS})
        self.assertEqual(resp.status_code, 302)

    def test_overview_requires_login(self):
        for path in ("/", "/console", "/overview", "/api/overview", "/api/history"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 302, path)
            self.assertIn("/login", resp.headers["Location"])

    def test_compute_overview_counts_and_health(self):
        ov = noc_web._compute_overview()
        self.assertEqual((ov["online"], ov["offline"], ov["maintenance"], ov["total"]), (2, 1, 1, 4))
        self.assertEqual(ov["health"], "warn")
        self.assertEqual(ov["avg_ms"], 20.0)   # only online servers count

    def test_averages_and_totals_from_the_collectors(self):
        self.assertEqual(noc_web._compute_overview()["metrics"],
                         {"cpu_avg": 20, "ram_avg": 50, "host_count": 2,     # the failing host is left out
                          "plex_streams": 2, "dl_count": 3, "dl_mb": 700.2})
        noc_web.service_info.clear()
        self.assertIsNone(noc_web._compute_overview()["metrics"]["cpu_avg"])

    def test_compute_overview_all_down_and_all_up(self):
        noc_web.maintenance_ips = set()
        for st in noc_web.node_statuses.values():
            st["online"], st["ms"] = False, 0
        ov = noc_web._compute_overview()
        self.assertEqual((ov["health"], ov["avg_ms"]), ("bad", None))
        for st in noc_web.node_statuses.values():
            st["online"], st["ms"] = True, 5
        self.assertEqual(noc_web._compute_overview()["health"], "good")

    def test_history_is_saved_and_picked_up_again(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(noc_web, "HISTORY_FILE", os.path.join(tmp, "h.db")), \
                mock.patch.object(noc_web, "saved_history", None), \
                mock.patch.object(noc_web, "down_since", {}), mock.patch.object(noc_web, "uptime_data", {}):
            noc_web._start_history()
            noc_web._record_history()
            self.assertEqual(noc_web.uptime_data["192.0.2.3"], {"up": 0, "total": 1})
            self.assertNotIn("192.0.2.4", noc_web.uptime_data)                  # in maintenance: not counted
            noc_web.uptime_data.clear()
            noc_web._start_history()                                            # a restart
            self.assertEqual(noc_web.uptime_data["192.0.2.1"], {"up": 1, "total": 1})
            self.assertEqual(list(noc_web.down_since), ["192.0.2.3"])
            with self.client:
                self._login()
                data = self.client.get("/api/history?range=24h").get_json()
                self.assertEqual(self.client.get("/api/history?range=1y").status_code, 400)
                self.assertIn("still down", self.client.get("/report/192.0.2.3").get_data(as_text=True))
            self.assertEqual([(g["name"], g["down"][-1]) for g in data["groups"]], [("Servers", []), ("Network", ["C"])])
            self.assertEqual((data["cpu"][-1], data["ram"][-1]), (20, 50))

    def test_api_overview_payload(self):
        with self.client:
            self._login()
            resp = self.client.get("/api/overview")
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
        self.assertEqual(set(data), {"summary", "nodes", "hosts", "disks", "problems", "calendar"})
        self.assertEqual(data["summary"]["online"], 2)
        self.assertEqual(data["summary"]["health"], "warn")
        self.assertEqual([(d["name"], d["used_pct"]) for d in data["disks"]],     # fullest first
                         [("B · /data", 91.0), ("A · C:", 55.0)])
        by_name = {n["name"]: n for n in data["nodes"]}
        self.assertTrue(by_name["A"]["online"])
        self.assertFalse(by_name["C"]["online"])
        self.assertTrue(by_name["D"]["in_maintenance"])
        self.assertEqual(data["hosts"], [{"name": "A", "cpu": 10.0, "ram": 40}, {"name": "B", "cpu": 31.0, "ram": 60}])

    def test_overview_page_renders_and_links(self):
        with self.client:
            self._login()
            old = self.client.get("/overview")     # bookmarks keep working
            self.assertEqual((old.status_code, old.headers["Location"]), (302, "/"))
            resp = self.client.get("/")
            self.assertEqual(resp.status_code, 200)
            html = resp.get_data(as_text=True)
            self.assertIn("/static/js/overview.js", html)
            self.assertIn("/static/css/overview.css", html)
            self.assertIn("chGroups", html)
            self.assertNotIn("calGrid", html)          # the calendar is off unless turned on in App Settings
            with mock.patch.dict(noc_web._cfg, {"show_calendar": True}):
                self.assertIn("calGrid", self.client.get("/").get_data(as_text=True))
            # The two pages link to each other
            self.assertIn('href="/console"', html)
            self.assertIn('href="/"', self.client.get("/console").get_data(as_text=True))
        for static_path in ("/static/js/overview.js", "/static/css/overview.css"):
            static_resp = self.client.get(static_path)
            self.assertEqual(static_resp.status_code, 200, static_path)
            static_resp.close()


if __name__ == "__main__":
    unittest.main()
