"""Low-disk and high-load alerts. Every way of sending is mocked: no test may send a real message."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_web

IP = "192.0.2.1"
SENDERS = ("send_sms_alert", "send_email_alert", "send_webhook_alert", "send_ntfy_alert", "send_push_alert")


class TestLevelAlerts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.info = {"cpu_pct": 10, "ram_pct": 20, "volumes": [{"label": "/data", "used_pct": 50.0, "free_gb": 70}]}
        self.now = 1_800_000_000.0
        for p in (mock.patch.object(noc_web, "nodes", [{"name": "Box", "ip": IP}]),
                  mock.patch.object(noc_web, "node_statuses", {IP: {"online": True, "ms": 1}}),
                  mock.patch.object(noc_web, "maintenance_ips", set()),
                  mock.patch.object(noc_web, "service_info", {IP: self.info}),
                  mock.patch.object(noc_web, "busy_since", {}),
                  mock.patch.object(noc_web, "level_alerted", {}),
                  mock.patch.object(noc_web, "down_since", {}),
                  mock.patch.object(noc_web, "uptime_data", {}),
                  mock.patch.object(noc_web, "_cfg", {}),
                  mock.patch.object(noc_web, "sms_config", {}),
                  mock.patch.object(noc_web, "log_event"),
                  mock.patch.object(noc_web, "saved_history", None),
                  mock.patch.object(noc_web, "HISTORY_FILE", os.path.join(self.tmp.name, "h.db")),
                  mock.patch.object(noc_web.time, "time", lambda: self.now)):
            p.start()
            self.addCleanup(p.stop)
        noc_web._start_history()
        self.senders = {}
        for name in SENDERS:
            p = mock.patch.object(noc_web, name)
            self.senders[name] = p.start()
            self.addCleanup(p.stop)

    def _disk(self, pct):
        self.info["volumes"][0]["used_pct"] = pct

    def _scan(self, minutes=0):
        """Run one check some minutes later; returns the messages it sent as (subject, body)."""
        self.now += minutes * 60
        noc_web.check_level_alerts()
        sent = [c.args[:2] for c in self.senders["send_ntfy_alert"].call_args_list]
        for m in self.senders.values():
            self.assertEqual(len(m.call_args_list), len(sent))      # every channel gets the same messages
            m.reset_mock()
        return sent

    def test_full_disk_is_reported_once_and_when_it_is_over(self):
        self.assertEqual(self._scan(), [])
        self._disk(91.5)
        self.assertEqual(self._scan(), [("NOC: low disk space", "Box · /data is 91.5% full, 70 GB left")])
        self.assertEqual(self._scan(5), [])
        self._disk(89.0)                                            # just under the limit: not over yet
        self.assertEqual(self._scan(), [])
        self._disk(91.0)
        self.assertEqual(self._scan(), [])
        self._disk(80.0)
        self.assertEqual(self._scan(), [("NOC: back to normal", "Box · /data: disk back to 80.0%")])

    def test_load_must_last_before_it_counts(self):
        self.info["cpu_pct"] = 97
        self.assertEqual(self._scan(), [])
        self.assertEqual(self._scan(9), [])
        self.assertEqual(noc_web._current_problems(), [])
        self.assertEqual(self._scan(1), [("NOC: high load", "Box: CPU at 97% for 10 min")])
        self.assertEqual([(p["kind"], p["minutes"]) for p in noc_web._current_problems()], [("load", 10)])
        self.info["cpu_pct"] = 30
        self.assertEqual(self._scan(1), [("NOC: back to normal", "Box: CPU back to 30%")])

    def test_a_calm_moment_starts_the_clock_again(self):
        self.info["ram_pct"] = 95
        self._scan()
        self.info["ram_pct"] = 50
        self._scan(8)
        self.info["ram_pct"] = 95
        self.assertEqual(self._scan(4), [])

    def test_no_repeat_after_a_restart(self):
        self._disk(95)
        self.info["cpu_pct"] = 97
        self._scan()
        self._scan(10)
        noc_web.level_alerted.clear()
        noc_web.busy_since.clear()
        noc_web._start_history()
        self.assertEqual(self._scan(1) + self._scan(15), [])
        self._disk(20)
        self.assertEqual(len(self._scan()), 1)

    def test_old_numbers_of_a_down_or_maintained_server_are_ignored(self):
        self._disk(95)
        noc_web.node_statuses[IP]["online"] = False
        self.assertEqual(self._scan(), [])
        noc_web.node_statuses[IP]["online"] = True
        noc_web.maintenance_ips.add(IP)
        self.assertEqual(self._scan(), [])

    def test_can_be_switched_off(self):
        self._disk(95)
        noc_web.sms_config["alert_disk"] = False
        self.assertEqual(self._scan(), [])
        noc_web.sms_config["alert_disk"] = True
        noc_web._cfg["disk_alert_pct"] = 0
        self.assertEqual(self._scan(), [])
        noc_web._cfg["disk_alert_pct"] = 90
        self.assertEqual(len(self._scan()), 1)


if __name__ == "__main__":
    unittest.main()
