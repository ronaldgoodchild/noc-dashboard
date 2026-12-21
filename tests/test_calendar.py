import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_web


class TestCalendar(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = os.path.join(self.tmp.name, "noc_calendar.json")
        for p in (mock.patch.object(noc_web, "CALENDAR_FILE", self.file),
                  mock.patch.object(noc_web, "calendar_events", {}),
                  mock.patch.object(noc_web, "log_event")):
            p.start()
            self.addCleanup(p.stop)
        self.client = noc_web.app.test_client()
        with self.client.session_transaction() as sess:
            sess.update(noc_web.session_for(noc_web.users.get("owner")))

    def _save(self, date, events):
        return self.client.post("/api/calendar", json={"date": date, "events": events})

    def test_login_is_required(self):
        self.assertEqual(noc_web.app.test_client().get("/api/calendar").status_code, 302)

    def test_save_reload_and_clear(self):
        item = {"type": "Maintenance", "text": "Replace disk"}
        self.assertEqual(self._save("2026-01-31", [item, {"text": "  "}, "junk"]).get_json()["events"], [item])
        noc_web.calendar_events = {}
        noc_web._load_calendar()
        self.assertEqual(self.client.get("/api/calendar").get_json(), {"calendar": {"2026-01-31": [item]}})
        self._save("2026-01-31", [])
        with open(self.file, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {})

    def test_bad_dates_are_refused(self):
        for date in ("", "tomorrow", "2026-02-30", "2026-01-31');alert(1)//"):
            self.assertEqual(self._save(date, []).status_code, 400, date)

    def test_old_or_damaged_files_are_ignored(self):
        for content in ("[]", "{broken"):
            with open(self.file, "w", encoding="utf-8") as f:
                f.write(content)
            noc_web._load_calendar()
            self.assertEqual(noc_web.calendar_events, {})


if __name__ == "__main__":
    unittest.main()
