"""End-to-end browser tests for the web dashboard (Playwright + headless Chromium).

These start the real Flask app in a subprocess with a throw-away data folder, then
drive it the way a person would: log in, read the header, open the Overview page.

They are skipped when Playwright is not installed, so the plain unit-test run keeps
working. To run them locally:

    pip install playwright
    python -m playwright install chromium
    python -m unittest tests.test_browser -v
"""
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:  # pragma: no cover - depends on the environment
    sync_playwright = None

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))
import noc_users   # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
WEB_APP = os.path.join(ROOT, "web", "noc_web.py")

USER = "e2e-user"
PASSWORD = "e2e-test-password"

# 127.0.0.1 answers; 192.0.2.1 is TEST-NET-1 (RFC 5737) and never does.
TEST_NODES = [
    {"group": "Servers", "name": "Loopback Box", "ip": "127.0.0.1",
     "description": "Always up", "connections": [], "tags": ["e2e"]},
    {"group": "Network", "name": "Ghost Router", "ip": "192.0.2.1",
     "description": "Always down", "connections": [], "tags": ["e2e"]},
]


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class TestDashboardInBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data_dir = tempfile.TemporaryDirectory()
        with open(os.path.join(cls.data_dir.name, "noc_settings.json"), "w", encoding="utf-8") as f:
            json.dump({"auth_user": USER, "auth_pass": PASSWORD,
                       "secret_key": "e2e-secret", "scan_interval": 5}, f)
        cls.port = _free_port()
        # Point the "up" node at the dashboard's own port so its TCP check always
        # succeeds, even on CI runners where ICMP ping is not allowed.
        nodes = json.loads(json.dumps(TEST_NODES))
        nodes[0]["connections"] = [{"type": "HTTP", "port": cls.port}]
        with open(os.path.join(cls.data_dir.name, "noc_servers.json"), "w", encoding="utf-8") as f:
            json.dump(nodes, f)

        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ, NOC_DATA_DIR=cls.data_dir.name, PYTHONUNBUFFERED="1")
        cls.log = open(os.path.join(cls.data_dir.name, "server.out"), "w+", encoding="utf-8")
        cls.server = subprocess.Popen(
            [sys.executable, WEB_APP, "--host", "127.0.0.1", "--port", str(cls.port)],
            env=env, stdout=cls.log, stderr=subprocess.STDOUT)
        cls._wait_for_server()

        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def _wait_for_server(cls):
        deadline = time.time() + 30
        while time.time() < deadline:
            if cls.server.poll() is not None:
                break
            try:
                with urllib.request.urlopen(cls.base + "/login", timeout=2) as r:
                    if r.status == 200:
                        return
            except OSError:
                time.sleep(0.3)
        cls.log.seek(0)
        output = cls.log.read()
        cls._stop_server()
        raise RuntimeError("NOC web app did not start:\n" + output)

    @classmethod
    def _stop_server(cls):
        if cls.server.poll() is None:
            cls.server.terminate()
            try:
                cls.server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                cls.server.kill()
        cls.log.close()
        cls.data_dir.cleanup()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls._stop_server()

    def setUp(self):
        self.context = self.browser.new_context(viewport={"width": 1400, "height": 900})
        self.page = self.context.new_page()
        self.page.set_default_timeout(30000)
        self.js_errors = []
        self.page.on("pageerror", lambda err: self.js_errors.append(str(err)))

    def tearDown(self):
        self.context.close()

    def _quiet(self):
        """Mark the test outage as already seen, so its pop-up stays out of the way."""
        self.context.add_init_script(
            "localStorage.setItem('noc_seen_problems', JSON.stringify({'down:192.0.2.1': 1}))")

    def _login(self, password=PASSWORD):
        self.page.goto(self.base + "/login")
        self.page.fill('input[name="username"]', USER)
        self.page.fill('input[name="password"]', password)
        self.page.locator('input[name="password"]').press("Enter")

    def _open_console(self):
        self._quiet()
        self._login()
        self.page.wait_for_url(self.base + "/")
        self.page.get_by_role("link", name="Console").click()
        self.page.wait_for_url(self.base + "/console")

    # ── tests ────────────────────────────────────────────────────────────────

    def test_wrong_password_is_rejected(self):
        self._login(password="not-the-password")
        expect(self.page.get_by_text("Invalid credentials")).to_be_visible()
        self.assertIn("/login", self.page.url)

    def test_dashboard_requires_login(self):
        self.page.goto(self.base + "/overview")
        self.assertIn("/login", self.page.url)

    def test_dashboard_shows_cards_sidebar_and_down_server(self):
        self._open_console()
        cards = self.page.locator("#cardsArea")
        expect(cards).to_contain_text("Loopback Box")
        expect(cards).to_contain_text("Ghost Router")

        # Sidebar lists the groups
        nav = self.page.locator("#sidebarNav")
        expect(nav).to_contain_text("Servers")
        expect(nav).to_contain_text("Network")

        # Wait for a scan to finish (1 of 2 up), then the pill names only the down server
        pill = self.page.locator("#healthPillText")
        expect(pill).to_have_text("1 server down: Ghost Router", timeout=45000)
        self.assertIn("1/2 online", self.page.locator("#healthPill").get_attribute("title"))
        self.assertEqual(self.js_errors, [])

    def test_owner_adds_a_viewer_who_turns_on_two_step(self):
        self._open_console()
        self.page.get_by_role("button", name="Setup").click()
        self.page.get_by_role("button", name="People").click()
        self.page.fill("#pp_name", "anna")
        self.page.fill("#pp_pass", "e2e-anna-password")
        self.page.get_by_role("button", name="➕ Add", exact=True).click()
        expect(self.page.locator(".people-table")).to_contain_text("anna")
        self._shot("people")

        context = self.browser.new_context(viewport={"width": 1400, "height": 900})
        self.addCleanup(context.close)
        page = context.new_page()
        page.on("pageerror", lambda err: self.js_errors.append(str(err)))
        context.add_init_script("localStorage.setItem('noc_seen_problems', JSON.stringify({'down:192.0.2.1': 1}))")

        def sign_in():
            page.goto(self.base + "/login")
            page.fill('input[name="username"]', "anna")
            page.fill('input[name="password"]', "e2e-anna-password")
            page.get_by_role("button", name="Sign In").click()

        sign_in()
        page.wait_for_url(self.base + "/")
        page.goto(self.base + "/console")
        expect(page.locator("#cardsArea")).to_contain_text("Loopback Box")
        for name in ("Add Server", "Edit", "Del", "Maint", "Ports", "Power"):
            self.assertEqual(page.get_by_role("button", name=name).filter(visible=True).count(), 0, name)
        page.get_by_role("button", name="Setup").click()
        expect(page.get_by_role("button", name="App Settings")).to_be_hidden()
        self._shot("viewer", page)

        page.get_by_role("button", name="My Login").click()
        page.fill("#ml_current", "e2e-anna-password")
        page.get_by_role("button", name="Turn on").click()
        expect(page.locator(".login-qr svg")).to_be_visible()
        self._shot("twostep", page)
        secret = page.locator("#twofaKey").text_content().replace(" ", "")
        page.fill("#ml_code", noc_users.totp(secret, int(time.time() // 30)))
        page.get_by_role("button", name="Turn on").click()
        codes = page.locator("#backupCodes").text_content().split()
        self.assertEqual(len(codes), noc_users.BACKUP_CODES)

        page.goto(self.base + "/logout")
        sign_in()
        page.wait_for_url(self.base + "/login/code")
        self._shot("code", page)
        page.fill('input[name="code"]', codes[0])
        page.get_by_role("button", name="Continue").click()
        page.wait_for_url(self.base + "/")
        self.assertEqual(self.js_errors, [])

    def _shot(self, name, page=None):
        """Pictures of the new screens, only when somebody asks for them."""
        if os.environ.get("NOC_SHOTS"):
            (page or self.page).screenshot(path=os.path.join(os.environ["NOC_SHOTS"], name + ".png"))

    def test_outage_pops_up_until_acknowledged(self):
        self._login()
        popup = self.page.locator("#problemPopup")
        expect(popup).to_contain_text("1 server down", timeout=45000)
        expect(popup).to_contain_text("Ghost Router")
        popup.get_by_role("button", name="Got it").click()
        expect(popup).to_have_count(0)
        self.page.get_by_role("link", name="Console").click()      # seen on one page, quiet on the other
        expect(self.page.locator("#problemStrip")).to_contain_text("Ghost Router")
        expect(popup).to_have_count(0)
        self.assertEqual(self.js_errors, [])

    def test_groups_start_folded_and_only_the_outage_is_open(self):
        self._open_console()
        expect(self.page.locator("#problemStrip .pb-row")).to_have_count(1, timeout=45000)
        ghost = self.page.locator('.mini-card[data-ip="192.0.2.1"]')
        loop = self.page.locator('.mini-card[data-ip="127.0.0.1"]')
        expect(ghost).to_be_visible()
        expect(loop).to_be_hidden()
        self.page.locator('.group-section[data-group="Servers"] .group-header').click()
        expect(loop).to_be_visible()
        self.page.get_by_role("button", name="Fold all").or_(self.page.get_by_role("button", name="Open all")).click()
        self.page.get_by_role("button", name="Fold all").click()
        expect(loop).to_be_hidden()
        expect(ghost).to_be_visible()                               # folding never hides an outage
        self.page.fill("#searchBox", "loopback")                    # a search opens what it finds
        expect(loop).to_be_visible()
        self.page.locator("#problemStrip .pb-row").click()
        expect(ghost).to_be_visible()
        self.assertEqual(self.js_errors, [])

    def test_side_panels_about_and_rustdesk_button(self):
        self._open_console()
        self.page.get_by_role("button", name="Open all").click()
        expect(self.page.locator(".mini-card")).to_have_count(2)
        # RustDesk needs an ID; neither test server has one
        expect(self.page.locator(".btn-rustdesk")).to_have_count(0)
        for button, panel in (("\U0001F4CA Panel", "#rightRail"), ("☰", "#sidebar")):
            self.page.get_by_role("button", name=button).click()
            expect(self.page.locator(panel)).to_have_class(re.compile("collapsed"))
        self.page.get_by_role("button", name="Setup").click()
        self.page.get_by_role("button", name="About").click()
        expect(self.page.locator(".modal-body")).to_contain_text("Version ")
        self.assertEqual(self.js_errors, [])

    def test_report_button_opens_the_server_report(self):
        self._open_console()
        self.page.get_by_role("button", name="Open all").click()
        card = self.page.locator('.mini-card[data-ip="127.0.0.1"]')
        with self.context.expect_page() as popup:
            card.get_by_role("link", name="Report").click()
        expect(popup.value.locator("h1")).to_contain_text("Loopback Box")

    def test_add_a_camera_and_open_it(self):
        self._open_console()
        self.page.get_by_role("button", name="Cameras").click()
        expect(self.page.locator(".modal-body")).to_contain_text("No cameras yet")
        self.page.get_by_role("button", name="Manage cameras").click()
        self.page.get_by_role("button", name="Add camera").click()
        self.page.fill('[data-f="name"]', "Porch")
        self.page.select_option('[data-f="type"]', "iframe")
        self.page.fill('[data-f="url"]', self.base + "/login")
        self.page.get_by_role("button", name="Save").click()
        tile = self.page.locator(".cam-tile")
        expect(tile).to_contain_text("Porch")
        expect(self.page.locator(".cam-player-wrap")).to_have_count(0)   # nothing streams in the grid
        tile.click()
        expect(self.page.locator(".cam-player-wrap iframe")).to_have_attribute("src", self.base + "/login")
        self.assertEqual(self.js_errors, [])

    def _delete_server(self, name):
        self.page.evaluate("""async name => {
            const nodes = await (await fetch('/api/nodes')).json();
            await fetch('/api/nodes', {method: 'DELETE', headers: {'Content-Type': 'application/json'},
                                       body: JSON.stringify({index: nodes.findIndex(n => n.name === name)})});
        }""", name)

    def test_watch_a_web_page_and_a_job(self):
        self._open_console()
        self.page.evaluate("showAddServer('Jobs')")
        self.assertFalse(self.page.locator("#sf_url").is_visible())
        self.page.fill("#sf_name", "Login page")
        self.page.select_option("#sf_check", "url")
        self.page.fill("#sf_url", "no address")
        self.page.get_by_role("button", name="Save").click()
        expect(self.page.locator("body")).to_contain_text("must start with http")      # the form stays open
        self.page.fill("#sf_url", self.base + "/login")
        self.page.fill("#sf_url_text", "words that are not there")
        self.page.check("#sf_public")
        with self.page.expect_response("**/api/nodes"):
            self.page.get_by_role("button", name="Save").click()

        self.page.evaluate("showAddServer('Jobs')")
        self.page.fill("#sf_name", "Nightly backup")
        self.page.select_option("#sf_check", "checkin")
        with self.page.expect_response("**/api/nodes"):
            self.page.get_by_role("button", name="Save").click()
        self.page.wait_for_function("state.nodes.some(n => n.ip === 'job-nightly-backup')")
        self.page.evaluate("showEditServer('job-nightly-backup')")
        link = self.page.locator("#sf_checkin_link").inner_text()
        self.assertTrue(link.startswith(self.base + "/checkin/"), link)
        self.assertEqual(self.page.request.get(link).text(), "OK\n")
        with self.page.expect_response("**/api/nodes"):                  # saving again keeps the address
            self.page.get_by_role("button", name="Save").click()
        self.assertEqual(self.page.request.get(link).status, 200)

        self.page.reload()
        self.page.wait_for_function("state.nodes.some(n => (n.reason || '').includes('is not on the page'))")
        self.page.evaluate("fetchStatus()")
        expect(self.page.locator(".pb-strip")).to_contain_text("is not on the page")
        self.page.get_by_role("button", name="Show all 2 servers in Jobs").click()
        expect(self.page.locator("body")).to_contain_text("Last check-in")

        stranger = self.browser.new_context()
        self.addCleanup(stranger.close)
        page = stranger.new_page()
        page.goto(self.base + "/status")
        expect(page.locator(".box")).to_have_count(1)
        expect(page.locator(".box")).to_contain_text("Login page")
        for name in ("Login page", "Nightly backup"):
            self._delete_server(name)
        self.assertEqual(self.js_errors, [])

    def test_telegram_and_limits_are_saved(self):
        self._open_console()
        self.page.evaluate("showNotifications()")
        self.page.fill("#telegram_token", "1:test")
        self.page.uncheck("#alert_cert")
        with self.page.expect_response("**/api/sms-config"):
            self.page.get_by_role("button", name="Save").click()
        expect(self.page.locator(".modal")).to_have_count(0)
        self.page.evaluate("showNotifications()")
        expect(self.page.locator("#telegram_token")).to_have_value("1:test")
        expect(self.page.locator("#alert_cert")).not_to_be_checked()
        self.page.get_by_role("button", name="Test Telegram").click()    # no chat ID: refused, nothing is sent
        expect(self.page.locator("body")).to_contain_text("fill one in and save first")
        self.assertEqual(self.js_errors, [])

    def test_overview_page_kpis_and_charts(self):
        self._quiet()
        self._login()
        self.page.wait_for_url(self.base + "/")
        expect(self.page.locator("#healthPillText")).to_have_text("1 server down: Ghost Router", timeout=45000)
        expect(self.page.locator("#kpi-online")).to_have_text("1/2")
        expect(self.page.locator("#kpi-ms")).to_contain_text("ms")
        for chart in ("#chGroups", "#upRows", "#chResp"):
            expect(self.page.locator(chart)).to_be_visible()
        expect(self.page.locator("#diskEmpty")).to_be_visible()       # no server reports disks here
        expect(self.page.locator(".up-row")).to_have_count(2)
        expect(self.page.locator(".up-row").nth(1).locator("i.bad").last).to_have_attribute("title", re.compile("Down: Ghost Router"))
        self.page.get_by_role("button", name="30 days").click()
        expect(self.page.locator(".up-row").first.locator("i")).to_have_count(60)
        self.page.reload()                                            # the chosen period is remembered
        expect(self.page.locator("#rangePick .on")).to_have_text("30 days")
        expect(self.page.locator(".up-row").nth(1).locator("i.bad")).to_have_count(1)
        self.page.get_by_role("button", name="Over time").click()
        for width in (320, 390, 768):                                 # phones and tablets: nothing runs off the screen
            self.page.set_viewport_size({"width": width, "height": 800})
            self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), width)
            right = self.page.evaluate("Math.max(...[...document.querySelectorAll('.ov-header .btn')].map(b => b.getBoundingClientRect().right))")
            self.assertLessEqual(right, width)
        self.page.set_viewport_size({"width": 1280, "height": 800})
        self.page.get_by_role("button", name="Refresh").click()       # second draw updates in place
        self.page.locator("#themeToggle").click()
        self.assertEqual(self.js_errors, [])

    def test_network_page_setup_and_phone_widths(self):
        self._quiet()
        self._login()
        self.page.wait_for_url(self.base + "/")
        self.page.get_by_role("link", name="Network", exact=False).first.click()
        self.page.wait_for_url(self.base + "/network")
        expect(self.page.locator(".card")).to_have_count(6)
        expect(self.page.locator("#dnsTop")).to_contain_text("not connected")          # no source, no numbers
        expect(self.page.locator("#mapOff")).to_contain_text("not connected")
        expect(self.page.locator("#worldMap")).to_be_visible()                          # the world, also without connections
        self.assertGreater(self.page.locator("#worldMap").bounding_box()["height"], 60)
        self.page.get_by_role("button", name="Settings").click()
        self.page.fill('[name="dns"]', "127.0.0.1")
        self.page.fill('[name="nets"]', "Loop = 127.0.0.0/30")
        self.page.get_by_role("button", name="Save").click()
        expect(self.page.locator("#setupMsg")).to_contain_text("Saved")
        self.page.get_by_label("Close").click()
        self.page.reload()
        expect(self.page.locator("#sources")).to_contain_text("DNS checks", timeout=30000)
        self.page.locator("#help").click()
        expect(self.page.locator("#dlgBody")).to_contain_text("World map")
        self.page.keyboard.press("Escape")
        self.page.keyboard.press("Control+k")
        expect(self.page.locator("#search")).to_be_focused()
        for width in (320, 390, 768, 1100, 1680):
            self.page.set_viewport_size({"width": width, "height": 900})
            self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), width)
        self.assertEqual(self.js_errors, [])

    def test_network_page_fits_on_one_screen(self):
        self._quiet()
        self._login()
        self.page.wait_for_url(self.base + "/")
        self.page.goto(self.base + "/network")
        expect(self.page.locator(".card")).to_have_count(6)
        page_height = "document.documentElement.scrollHeight"
        lowest = "Math.max(...[...document.querySelectorAll('.panel')].map(e => e.getBoundingClientRect().bottom))"
        for width, height in ((1280, 640), (1366, 700), (1000, 1100), (1920, 1000), (3840, 2000)):
            self.page.set_viewport_size({"width": width, "height": height})
            expect(self.page.locator("body.fit")).to_have_count(1)
            self.assertLessEqual(self.page.evaluate(page_height), height)
            self.assertLessEqual(self.page.evaluate(lowest), height)
            for panel in self.page.locator(".panel").all():
                self.assertGreater(panel.bounding_box()["height"], 100)
        self.page.set_viewport_size({"width": 1366, "height": 700})
        self.page.get_by_role("button", name="Long Page").click()
        self.assertGreater(self.page.evaluate(page_height), 700)
        self.page.reload()                                                               # the choice is remembered
        self.page.get_by_role("button", name="Fit to Screen").click()
        self.assertLessEqual(self.page.evaluate(page_height), 700)
        self.page.set_viewport_size({"width": 390, "height": 844})                       # a phone scrolls
        expect(self.page.locator("body.fit")).to_have_count(0)
        expect(self.page.locator("#fit")).to_be_hidden()
        self.assertEqual(self.js_errors, [])

    def test_calendar_item_survives_a_reload(self):
        self._open_console()                                           # the calendar starts turned off
        self.page.get_by_role("button", name="Setup").click()
        self.page.get_by_role("button", name="App Settings").click()
        self.page.check("#s_show_calendar")
        self.page.get_by_role("button", name="Save Settings").click()
        expect(self.page.locator(".modal")).to_have_count(0)
        self.page.goto(self.base + "/")
        self.page.locator(".cal-day.today").click()
        self.page.fill("#calText", "Patch <b>night</b>")
        with self.page.expect_response("**/api/calendar"):
            self.page.locator(".cal-add").get_by_role("button").click()
        self.page.reload()
        today = self.page.locator(".cal-day.today.has")
        today.click()
        expect(self.page.locator("#calModalList .ci-text")).to_have_text("Patch <b>night</b>")
        with self.page.expect_response("**/api/calendar"):
            self.page.get_by_title("Delete").click()
        expect(today).to_have_count(0)
        self.assertEqual(self.js_errors, [])

    def test_logout_ends_the_session(self):
        self._open_console()
        self.page.goto(self.base + "/logout")
        self.page.goto(self.base + "/")
        self.assertIn("/login", self.page.url)


if __name__ == "__main__":
    unittest.main()
