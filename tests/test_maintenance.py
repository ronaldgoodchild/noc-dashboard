"""Maintenance mode stays on until turned off (or until a picked window ends) and survives restarts."""
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_web

IP, OTHER = "192.0.2.20", "192.0.2.21"


class TestMaintenance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = os.path.join(tmp.name, "noc_maintenance.json")
        for patch in (mock.patch.object(noc_web, "MAINT_FILE", self.file),
                      mock.patch.object(noc_web, "maintenance_ips", set()),
                      mock.patch.object(noc_web, "maintenance_timers", {}),
                      mock.patch.object(noc_web, "nodes", [{"name": "NAS", "ip": IP}, {"name": "Web", "ip": OTHER}]),
                      mock.patch.object(noc_web, "log_event", lambda *a, **k: None)):
            patch.start()
            self.addCleanup(patch.stop)
        noc_web.app.config["TESTING"] = True
        self.client = noc_web.app.test_client()
        with self.client.session_transaction() as sess:
            sess.update(noc_web.session_for(noc_web.users.get("owner")))

    def post(self, url, body):
        r = self.client.post(url, json=body)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        return r.get_json()

    def saved(self):
        with open(self.file, encoding="utf-8") as f:
            return json.load(f)

    def test_default_is_until_turned_off(self):
        """The old button turned maintenance off by itself after 30 minutes: now it has no end."""
        self.assertEqual(self.post("/api/maintenance", {"ip": IP, "action": "toggle"})["status"], "entered")
        self.assertIn(IP, noc_web.maintenance_ips)
        self.assertIsNone(noc_web.maintenance_timers[IP]["end"])
        self.assertIsNone(self.saved()[IP]["end"])

    def test_zero_duration_means_until_turned_off(self):
        self.post("/api/maintenance", {"ip": IP, "action": "enter", "duration": 0, "note": "disk swap"})
        self.assertIsNone(noc_web.maintenance_timers[IP]["end"])
        self.assertEqual(noc_web.maintenance_timers[IP]["note"], "disk swap")

    def test_timed_window(self):
        self.post("/api/maintenance", {"ip": IP, "action": "enter", "duration": 60})
        end = noc_web.maintenance_timers[IP]["end"]
        self.assertAlmostEqual(end, time.time() + 3600, delta=5)

    def test_turn_off_saves(self):
        self.post("/api/maintenance", {"ip": IP, "action": "enter"})
        self.post("/api/maintenance", {"ip": IP, "action": "exit"})
        self.assertNotIn(IP, noc_web.maintenance_ips)
        self.assertEqual(self.saved(), {})

    def test_survives_restart(self):
        self.post("/api/maintenance", {"ip": IP, "action": "enter"})
        self.post("/api/maintenance", {"ip": OTHER, "action": "enter", "duration": 30})
        since = noc_web.maintenance_timers[IP]["since"]
        noc_web.maintenance_ips.clear()
        noc_web.maintenance_timers.clear()                 # what a restart does to memory
        noc_web._load_maintenance()
        self.assertEqual(noc_web.maintenance_ips, {IP, OTHER})
        self.assertIsNone(noc_web.maintenance_timers[IP]["end"])
        self.assertEqual(noc_web.maintenance_timers[IP]["since"], since)

    def test_window_that_ended_while_off_is_dropped(self):
        with open(self.file, "w", encoding="utf-8") as f:
            json.dump({IP: {"end": time.time() - 10, "since": time.time() - 100},
                       OTHER: {"end": None, "since": time.time() - 100}}, f)
        noc_web._load_maintenance()
        self.assertEqual(noc_web.maintenance_ips, {OTHER})

    def test_bad_file_is_ignored(self):
        with open(self.file, "w", encoding="utf-8") as f:
            f.write("not json")
        noc_web._load_maintenance()
        self.assertEqual(noc_web.maintenance_ips, set())

    def test_bulk_until_off_and_exit(self):
        self.post("/api/bulk-maintenance", {"ips": [IP, OTHER], "action": "enter"})
        self.assertTrue(all(noc_web.maintenance_timers[ip]["end"] is None for ip in (IP, OTHER)))
        self.post("/api/bulk-maintenance", {"ips": [IP], "action": "exit"})
        self.assertEqual(set(self.saved()), {OTHER})

    def test_changing_window_keeps_start_time(self):
        self.post("/api/maintenance", {"ip": IP, "action": "enter"})
        noc_web.maintenance_timers[IP]["since"] = 1000.0
        self.post("/api/maintenance", {"ip": IP, "action": "enter", "duration": 30})
        self.assertEqual(noc_web.maintenance_timers[IP]["since"], 1000.0)

    def test_duration_limits(self):
        self.assertIsNone(noc_web._maint_minutes(None))
        self.assertIsNone(noc_web._maint_minutes("junk"))
        self.assertIsNone(noc_web._maint_minutes(-5))
        self.assertEqual(noc_web._maint_minutes(10 ** 9), noc_web.MAINT_MAX_MINUTES)

    def test_backup_holds_the_maintenance_file(self):
        self.assertIn("noc_maintenance.json", noc_web._data_files())


class TestMaintenanceReminder(unittest.TestCase):
    """While in maintenance: no down/up alerts, and at most one reminder a day."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sent = []
        for patch in (mock.patch.object(noc_web, "MAINT_FILE", os.path.join(tmp.name, "m.json")),
                      mock.patch.object(noc_web, "maintenance_ips", set()),
                      mock.patch.object(noc_web, "maintenance_timers", {}),
                      mock.patch.object(noc_web, "_cfg", {}),
                      mock.patch.object(noc_web, "nodes", [{"name": "NAS", "ip": IP}, {"name": "Web", "ip": OTHER}]),
                      mock.patch.object(noc_web, "send_alert", lambda s, b, online=False: self.sent.append((s, b))),
                      mock.patch.object(noc_web, "log_event", lambda *a, **k: None)):
            patch.start()
            self.addCleanup(patch.stop)
        self.t0 = 1_800_000_000.0
        with mock.patch("time.time", return_value=self.t0):
            noc_web._set_maintenance(IP)
            noc_web._set_maintenance(OTHER, note="disk swap")

    def test_nothing_before_a_day(self):
        self.assertEqual(noc_web._maintenance_reminders(self.t0 + 23 * 3600), [])
        self.assertEqual(self.sent, [])

    def test_one_message_a_day_for_all(self):
        self.assertEqual(noc_web._maintenance_reminders(self.t0 + 24 * 3600 + 1), [IP, OTHER])
        self.assertEqual(len(self.sent), 1)                       # one message, not one per server
        self.assertIn("NAS", self.sent[0][1])
        self.assertIn("disk swap", self.sent[0][1])
        for later in (25, 30, 47):                                # scanner runs again and again
            noc_web._maintenance_reminders(self.t0 + later * 3600)
        self.assertEqual(len(self.sent), 1)
        noc_web._maintenance_reminders(self.t0 + 48 * 3600 + 2)
        self.assertEqual(len(self.sent), 2)

    def test_reminder_time_survives_restart(self):
        noc_web._maintenance_reminders(self.t0 + 24 * 3600 + 1)
        noc_web._save_maintenance()
        noc_web.maintenance_ips.clear()
        noc_web.maintenance_timers.clear()
        with mock.patch("time.time", return_value=self.t0 + 25 * 3600):
            noc_web._load_maintenance()
        noc_web._maintenance_reminders(self.t0 + 26 * 3600)
        self.assertEqual(len(self.sent), 1)

    def test_zero_turns_it_off(self):
        noc_web._cfg["maint_reminder_hours"] = 0
        self.assertEqual(noc_web._maintenance_reminders(self.t0 + 100 * 3600), [])
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
