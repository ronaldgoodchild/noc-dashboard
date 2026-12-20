"""Griffin logo, tab icon and the header site links (5.20.0)."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_web


class TestBranding(unittest.TestCase):
    def setUp(self):
        noc_web.app.config["TESTING"] = True
        self.client = noc_web.app.test_client()

    def _login(self):
        self.client.post("/login", data={"username": noc_web.AUTH_USER, "password": noc_web.AUTH_PASS})

    def test_logo_files_are_served(self):
        for name in ("griffin-logo.png", "griffin-48.png", "griffin-180.png"):
            r = self.client.get(f"/static/img/{name}")
            self.assertEqual(r.status_code, 200, name)
            self.assertEqual(r.mimetype, "image/png")
            r.close()
        r = self.client.get("/favicon.ico")
        self.assertEqual(r.status_code, 200)
        r.close()

    def test_login_page_has_griffin_and_default_links(self):
        with mock.patch.dict(noc_web._cfg, {}, clear=False):
            noc_web._cfg.pop("header_links", None)
            html = self.client.get("/login").get_data(as_text=True)
        self.assertIn("img/griffin-logo.png", html)
        self.assertIn("img/griffin-48.png", html)
        for link in noc_web.DEFAULT_HEADER_LINKS:
            self.assertIn(link["url"], html)

    def test_console_and_overview_have_griffin(self):
        self._login()
        for page in ("/console", "/"):
            html = self.client.get(page).get_data(as_text=True)
            self.assertIn("img/griffin-logo.png", html, page)
            self.assertIn('class="brand-links"', html, page)

    def test_empty_list_hides_links(self):
        with mock.patch.dict(noc_web._cfg, {"header_links": []}):
            html = self.client.get("/login").get_data(as_text=True)
        self.assertNotIn('class="brand-links"', html)

    def test_bad_links_are_skipped(self):
        links = [{"label": "Good", "url": "https://example.com/"},
                 {"label": "Script", "url": "javascript:alert(1)"},
                 {"label": "", "url": "https://example.org/"},
                 "not a dict"]
        with mock.patch.dict(noc_web._cfg, {"header_links": links}):
            self.assertEqual(noc_web.header_links(), [{"label": "Good", "url": "https://example.com/"}])
        with mock.patch.dict(noc_web._cfg, {"header_links": "oops"}):
            self.assertEqual(noc_web.header_links(), [])


if __name__ == "__main__":
    unittest.main()
