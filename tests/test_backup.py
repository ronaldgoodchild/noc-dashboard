import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from contextlib import closing
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_web
from noc_history import History

FILES = {
    "noc_servers.json": [{"name": "NAS", "ip": "192.168.1.10"}],
    "noc_settings.json": {"auth_user": "admin", "auth_pass": "example", "scan_interval": 45, "disk_alert_pct": 80},
    "noc_sms.json": {"enabled": False, "ntfy_topic": "example-topic"},
    "noc_cameras.json": [{"id": "c1", "name": "Door"}],
    "noc_calendar.json": {"2026-01-31": [{"type": "Maintenance", "text": "Replace disk"}]},
    "noc_speedtest.json": {"history": [{"down": 900, "up": 40}]},
}
HISTORY = "noc_history.db"
OLD_NAME = "backup_20260101_120000_manual.zip"


class TestBackup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.join(tmp.name, "data")
        os.mkdir(self.dir)
        self.backups = os.path.join(self.dir, "backups")
        path = lambda name: os.path.join(self.dir, name)        # noqa: E731
        self.history = History(path(HISTORY))
        self.logged = []
        for name, value in {
            "DATA_DIR": self.dir, "BACKUP_DIR": self.backups, "HISTORY_FILE": path(HISTORY),
            "SERVERS_FILE": path("noc_servers.json"), "SETTINGS_FILE": path("noc_settings.json"),
            "SMS_CONFIG_FILE": path("noc_sms.json"), "CAMERAS_FILE": path("noc_cameras.json"),
            "CALENDAR_FILE": path("noc_calendar.json"), "SPEEDTEST_FILE": path("noc_speedtest.json"),
            "saved_history": self.history, "nodes": [], "sms_config": {}, "calendar_events": {},
            "speedtest_history": [], "last_speedtest": None, "uptime_data": {}, "checkins": {},
            "level_alerted": {}, "SCAN_INTERVAL": 30, "PING_TIMEOUT": 2, "_cfg": {"only_now": 1},
            "log_event": lambda msg, level="INFO": self.logged.append((level, msg)),
        }.items():
            p = mock.patch.object(noc_web, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.client = noc_web.app.test_client()
        with self.client.session_transaction() as sess:
            sess.update(noc_web.session_for(noc_web.users.get("owner")))

    def _write(self, files=FILES):
        for name, data in files.items():
            with open(os.path.join(self.dir, name), "w", encoding="utf-8") as f:
                json.dump(data, f)

    def _read(self, name):
        with open(os.path.join(self.dir, name), encoding="utf-8") as f:
            return json.load(f)

    def _zip(self, members, name=OLD_NAME):
        os.makedirs(self.backups, exist_ok=True)
        with zipfile.ZipFile(os.path.join(self.backups, name), "w") as zf:
            for member, text in members.items():
                zf.writestr(member, text)
        return name

    def _names(self, backup):
        with zipfile.ZipFile(os.path.join(self.backups, backup)) as zf:
            return set(zf.namelist())

    def _create(self):
        res = self.client.post("/api/backup", json={})
        self.assertEqual(res.status_code, 200, self.logged)
        return res.get_json()["filename"]

    def _restore(self, name):
        return self.client.post("/api/restore", json={"filename": name})

    def test_backups_live_in_the_data_folder(self):
        out = subprocess.run(
            [sys.executable, "-c", "import noc_web; print(noc_web.BACKUP_DIR)"], text=True, capture_output=True,
            cwd=os.path.dirname(noc_web.__file__), env={**os.environ, "NOC_DATA_DIR": self.dir})
        self.assertEqual(out.stdout.splitlines()[-1], self.backups, out.stderr)

    def test_manual_backup_holds_the_data_and_nothing_else(self):
        self._write()
        self.history.record({"a": True}, {})
        for extra in ("noc_web.py", "noc_events.log", "noc_status.json", "notes.txt"):
            open(os.path.join(self.dir, extra), "w").close()
        name = self._create()
        self.assertEqual(self._names(name), {*FILES, HISTORY})
        self.assertEqual(os.listdir(self.backups), [name])       # no temporary files left behind
        self.assertEqual([b["filename"] for b in self.client.get("/api/backups").get_json()], [name])

    def test_everything_comes_back_and_is_loaded(self):
        self._write()
        self.history.record({"a": True}, {}, now=time.time())
        name = self._create()
        self._write({n: type(d)() for n, d in FILES.items()})
        self.history.record({"a": False}, {"a": "A"}, now=time.time())
        res = self._restore(name)
        self.assertEqual(res.get_json(), {"ok": True, "restored": [*FILES, HISTORY], "damaged": []})
        for file, data in FILES.items():
            self.assertEqual(self._read(file), data)
        self.assertEqual(noc_web.nodes, FILES["noc_servers.json"])
        self.assertEqual(noc_web.sms_config, FILES["noc_sms.json"])
        self.assertEqual(noc_web.calendar_events, FILES["noc_calendar.json"])
        self.assertEqual(noc_web.last_speedtest, {"down": 900, "up": 40})
        self.assertEqual(noc_web._cfg, FILES["noc_settings.json"])
        self.assertEqual(noc_web.SCAN_INTERVAL, 45)
        self.assertEqual(noc_web.uptime_data, {"a": {"up": 1, "total": 1}})
        self.assertEqual(self.history.all_outages(), [])
        self.assertTrue(self.history.record({"a": True}, {}))     # and the scanner can go on writing

    def test_edit_makes_a_backup_of_the_old_list_without_the_history(self):
        self._write()
        self.history.record({"a": True}, {})
        noc_web.load_config()
        with mock.patch.object(History, "copy_to") as copy_to:
            self.client.post("/api/nodes", json={"name": "New", "ip": "192.168.1.11"})
        copy_to.assert_not_called()
        (name,) = os.listdir(self.backups)
        self.assertIn("pre-edit", name)
        self.assertEqual(self._names(name), set(FILES))
        self.assertEqual(len(self._read("noc_servers.json")), 2)
        self._restore(name)
        self.assertEqual(self._read("noc_servers.json"), FILES["noc_servers.json"])
        self.assertEqual(self.history.uptime()["a"]["total"], 1)  # the history was left alone

    def test_only_five_are_kept_and_other_files_are_left_alone(self):
        self._write()
        for day in range(1, 8):
            self._zip({"noc_servers.json": "[]"}, f"backup_2026010{day}_120000_pre-edit.zip")
        self._zip({}, "backup_mine.zip")
        name = self._create()
        listed = [b["filename"] for b in self.client.get("/api/backups").get_json()]
        self.assertEqual(listed, [name] + [f"backup_2026010{d}_120000_pre-edit.zip" for d in (7, 6, 5, 4)])
        self.assertEqual(sorted(os.listdir(self.backups)), sorted(listed + ["backup_mine.zip"]))

    def test_history_copy_is_complete_while_the_scanner_writes(self):
        self._write()
        self.history.record({"a": True}, {})
        stop = threading.Event()

        def scan():
            while not stop.is_set():
                self.history.record({"a": True}, {})

        scanner = threading.Thread(target=scan)
        scanner.start()
        try:
            name = self._create()
        finally:
            stop.set()
            scanner.join()
        with zipfile.ZipFile(os.path.join(self.backups, name)) as zf:
            copy = zf.extract(HISTORY, os.path.join(self.dir, "out"))
        with closing(sqlite3.connect(copy)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertGreaterEqual(db.execute("SELECT total FROM checks").fetchone()[0], 1)

    def test_a_failed_backup_is_reported_and_leaves_nothing(self):
        self._write()
        self.history.record({"a": True}, {})
        with mock.patch.object(History, "copy_to", side_effect=sqlite3.OperationalError("disk full")):
            self.assertEqual(self.client.post("/api/backup", json={}).status_code, 500)
        self.assertEqual(os.listdir(self.backups), [])

    def test_old_backup_and_path_tricks_never_write_other_files(self):
        self._write()
        with open(noc_web.__file__, "rb") as f:
            program = f.read()
        evil = {"noc_web.py": "bad", "templates/login.html": "bad", "../noc_servers.json": "[]",
                "../outside.txt": "bad", "/noc_settings.json": "{}", "backups/noc_sms.json": "{}",
                "noc_events.log": "bad", "noc_servers.example.json": "[]"}
        self.assertEqual(self._restore(self._zip(evil)).status_code, 400)
        new = [{"name": "Old", "ip": "192.168.1.12"}]
        res = self._restore(self._zip({**evil, "noc_servers.json": json.dumps(new)}))
        self.assertEqual(res.get_json()["restored"], ["noc_servers.json"])
        self.assertEqual(self._read("noc_servers.json"), new)
        self.assertEqual(self._read("noc_settings.json"), FILES["noc_settings.json"])
        self.assertEqual(set(os.listdir(self.dir)), {*FILES, "backups"})
        self.assertEqual(os.listdir(os.path.dirname(self.dir)), ["data"])
        with open(noc_web.__file__, "rb") as f:
            self.assertEqual(f.read(), program)

    def test_damaged_files_are_skipped(self):
        self._write()
        self.history.record({"a": True}, {})
        res = self._restore(self._zip({
            "noc_servers.json": "{broken", "noc_settings.json": "[]", "noc_cameras.json": "[]", HISTORY: "no database"}))
        self.assertEqual(res.get_json(), {"ok": True, "restored": ["noc_cameras.json"],
                                          "damaged": ["noc_servers.json", "noc_settings.json", HISTORY]})
        self.assertEqual(self._read("noc_servers.json"), FILES["noc_servers.json"])
        self.assertEqual(self.history.uptime()["a"]["total"], 1)

    def test_strange_file_names_are_refused(self):
        self._zip({"noc_servers.json": "[]"})
        for name in ("", None, 5, "../" + OLD_NAME, "C:" + OLD_NAME, "noc_servers.json", "backup_x.zip", OLD_NAME + "\n"):
            self.assertEqual(self._restore(name).status_code, 400, name)
        self.assertEqual(self.client.post("/api/restore", data="x").status_code, 400)
        self.assertEqual(self._restore("backup_20260102_120000_manual.zip").status_code, 404)
        self.assertEqual(noc_web.app.test_client().post("/api/restore", json={"filename": OLD_NAME}).status_code, 302)

    def test_restored_history_keeps_newer_checkins_and_sent_alerts(self):
        self._write()
        self.history.save_checkin("job", 1000, True)
        self.history.save_checkin("gone", 500, True)
        self.history.save_alerted({"old": "Old problem"})
        name = self._create()
        noc_web.checkins["job"] = [2000, True]
        noc_web.level_alerted["disk"] = "NAS disk"
        self._restore(name)
        self.assertEqual(self.history.checkins(), {"job": [2000, True], "gone": [500, True]})
        self.assertEqual(noc_web.checkins["gone"], [500, True])
        self.assertEqual(self.history.alerted(), {"disk": "NAS disk"})


if __name__ == "__main__":
    unittest.main()
