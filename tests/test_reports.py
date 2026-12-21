import os
import sys
import unittest
from collections import deque
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_web

NODES = [
    {"name": "Files & <b>Co</b>", "ip": "192.0.2.1:8006", "tags": ["nas"], "manage_url": "https://192.0.2.1",
     "connections": [{"type": "HTTPS", "port": 8006}],
     "hosts": [{"label": "VM one", "ip": "192.0.2.9", "port": 22}]},
    {"name": "Down Box", "ip": "192.0.2.2", "manage_url": "javascript:alert(1)"},
    {"name": "New Box", "ip": "192.0.2.3"},
    {"name": "Parked", "ip": "192.0.2.4"},
]


class TestReports(unittest.TestCase):
    def setUp(self):
        state = {
            "nodes": NODES,
            "node_statuses": {"192.0.2.1:8006": {"online": True, "ms": 2.5, "last_check": "2026-01-01 10:00:00"},
                              "192.0.2.2": {"online": False, "ms": 0}, "192.0.2.4": {"online": False, "ms": 0},
                              "192.0.2.9:22": {"online": True, "ms": 1}},
            "uptime_data": {"192.0.2.1:8006": {"up": 3, "total": 4}},
            "ping_history": {"192.0.2.1:8006": deque([2.0, -1, 3.0]), "192.0.2.2": deque([-1, -1])},
            "maintenance_ips": {"192.0.2.4"},
            "service_info": {"192.0.2.1:8006": {
                "cpu_pct": 12.0, "ram_pct": 95, "ram_used_gb": 30.4, "ram_total_gb": 32, "os_name": "Example OS",
                "volumes": [{"label": "/data", "used_pct": 80, "free_gb": 20, "total_gb": 100}, {"label": "odd"}],
                "disks": [{"name": "Disk 1", "model": "Example", "size_gb": 4000, "status": "normal", "temp": 35}]}},
        }
        for name, value in state.items():
            p = mock.patch.object(noc_web, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.client = noc_web.app.test_client()
        with self.client.session_transaction() as sess:
            sess.update(noc_web.session_for(noc_web.users.get("owner")))

    def _get(self, path):
        resp = self.client.get(path)
        self.assertEqual(resp.status_code, 200, path)
        return resp.get_data(as_text=True)

    def test_login_is_required(self):
        for path in ("/report", "/report/192.0.2.2"):
            self.assertEqual(noc_web.app.test_client().get(path).status_code, 302)

    def test_master_report(self):
        html = self._get("/report")
        self.assertIn("1 server offline", html)
        self.assertIn("Files &amp; &lt;b&gt;Co", html)      # names are escaped
        self.assertNotIn("<b>Co</b>", html)
        self.assertLess(html.rindex("Down Box"), html.index("Example OS"))      # offline first
        for text in ("75.0%", "20 of 100 GB free", "30.4 / 32.0 GB", "UNKNOWN", "MAINTENANCE", "<svg", "25%"):
            self.assertIn(text, html)

    def test_server_report(self):
        html = self._get("/report/192.0.2.1:8006")
        for text in ("2.5 ms", "Example OS", "Disk 1", "35°C", "VM one", "192.0.2.9:22", "port 8006",
                     "3 of 4 checks", 'href="https://192.0.2.1"'):
            self.assertIn(text, html)

    def test_server_without_data_and_unsafe_link(self):
        self.assertIn("No history yet", self._get("/report/192.0.2.3"))
        self.assertNotIn("javascript:", self._get("/report/192.0.2.2"))

    def test_unknown_server_is_404(self):
        self.assertEqual(self.client.get("/report/203.0.113.1").status_code, 404)

    def test_empty_server_list(self):
        with mock.patch.object(noc_web, "nodes", []):
            self.assertIn("Master Report", self._get("/report"))


if __name__ == "__main__":
    unittest.main()
