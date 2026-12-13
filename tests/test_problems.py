import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_web


class TestProblems(unittest.TestCase):
    def setUp(self):
        self.nodes = [{"name": n, "ip": ip, "group": "Lab"} for n, ip in
                      (("Up", "192.0.2.1"), ("Down", "192.0.2.2"), ("New", "192.0.2.3"), ("Maint", "192.0.2.4"))]
        for p in (mock.patch.object(noc_web, "nodes", self.nodes),
                  mock.patch.object(noc_web, "node_statuses", {
                      "192.0.2.1": {"online": True, "ms": 1}, "192.0.2.2": {"online": False, "ms": 0},
                      "192.0.2.4": {"online": False, "ms": 0}}),      # "New" has not been checked yet
                  mock.patch.object(noc_web, "maintenance_ips", {"192.0.2.4"}),
                  mock.patch.object(noc_web, "down_since", {"192.0.2.2": [time.time() - 300, 1]}),
                  mock.patch.object(noc_web, "service_info", {"192.0.2.1": {"volumes": [
                      {"label": "/data", "used_pct": 93.0, "free_gb": 70.0}, {"label": "/", "used_pct": 40}]}}),
                  mock.patch.object(noc_web, "_cfg", {})):
            p.start()
            self.addCleanup(p.stop)

    def test_lists_down_servers_then_full_disks(self):
        down, disk = noc_web._current_problems()
        self.assertEqual((down["kind"], down["name"], down["minutes"]), ("down", "Down", 5))
        self.assertEqual((disk["kind"], disk["name"], disk["free_gb"]), ("disk", "Up · /data", 70.0))

    def test_one_failed_check_is_not_confirmed(self):
        self.assertFalse(noc_web._current_problems()[0]["confirmed"])
        noc_web.down_since["192.0.2.2"][1] = 2
        self.assertTrue(noc_web._current_problems()[0]["confirmed"])

    def test_disk_limit_can_be_changed_or_turned_off(self):
        for limit, disks in ((95, 0), (40, 2), (0, 0), ("junk", 1)):
            noc_web._cfg["disk_alert_pct"] = limit
            found = [p for p in noc_web._current_problems() if p["kind"] == "disk"]
            self.assertEqual(len(found), disks, limit)

    def test_scan_counts_failures_and_forgets_them_on_recovery(self):
        noc_web.down_since.clear()
        node = {"name": "Box", "ip": "192.0.2.9", "connections": [{"type": "HTTP", "port": 80}]}
        with mock.patch.object(noc_web, "nodes", [node]), mock.patch.object(noc_web, "log_event"), \
                mock.patch.object(noc_web, "sms_config", {}), mock.patch.object(noc_web, "_write_status_json"), \
                mock.patch.object(noc_web, "fetch_all_service_stats"), \
                mock.patch.object(noc_web, "prev_statuses", {}), \
                mock.patch.object(noc_web, "ping_history", {}), mock.patch.object(noc_web, "uptime_data", {}):
            with mock.patch.object(noc_web, "check_port", return_value=(False, 0)):
                noc_web.do_scan()
                first = noc_web.down_since["192.0.2.9"][0]
                noc_web.do_scan()
            self.assertEqual(noc_web.down_since["192.0.2.9"], [first, 2])
            with mock.patch.object(noc_web, "check_port", return_value=(True, 5)):
                noc_web.do_scan()
            self.assertNotIn("192.0.2.9", noc_web.down_since)


if __name__ == "__main__":
    unittest.main()
