"""Speed test: CLI output parsing, history file and the API. No test touches the network."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_web

OOKLA = {"download": {"bandwidth": 117_000_000}, "upload": {"bandwidth": 5_000_000},
         "ping": {"latency": 9.87}, "server": {"name": "Example ISP", "location": "Anytown"}}
PIP_CLI = {"download": 250_000_000.0, "upload": 20_000_000.0, "ping": 12.3,
           "server": {"name": "Anytown", "country": "Exampleland"}}


class TestSpeedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = os.path.join(self.tmp.name, "noc_speedtest.json")
        for p in (mock.patch.object(noc_web, "SPEEDTEST_FILE", self.file),
                  mock.patch.object(noc_web, "speedtest_history", []),
                  mock.patch.object(noc_web, "last_speedtest", None),
                  mock.patch.object(noc_web, "log_event")):
            p.start()
            self.addCleanup(p.stop)
        self.client = noc_web.app.test_client()
        with self.client.session_transaction() as sess:
            sess.update(noc_web.session_for(noc_web.users.get("owner")))

    @staticmethod
    def _cli(available, payload):
        def run(cmd, **kwargs):
            if cmd[0] != available:
                raise FileNotFoundError(cmd[0])
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")
        return mock.patch("subprocess.run", side_effect=run)

    def test_ookla_output(self):
        with self._cli("/usr/local/bin/speedtest-ookla", OOKLA):
            self.assertEqual(noc_web._speedtest_via_cli(),
                             {"download_mbps": 936.0, "upload_mbps": 40.0, "ping_ms": 9.9,
                              "server": "Example ISP, Anytown"})

    def test_speedtest_cli_output(self):
        with self._cli("speedtest-cli", PIP_CLI):
            self.assertEqual(noc_web._speedtest_via_cli(),
                             {"download_mbps": 250.0, "upload_mbps": 20.0, "ping_ms": 12.3,
                              "server": "Anytown, Exampleland"})

    def test_result_is_saved_shown_and_restored(self):
        with self._cli("speedtest", OOKLA):
            self.assertEqual(self.client.post("/api/speedtest").status_code, 200)
        summary = self.client.get("/api/status").get_json()["summary"]
        self.assertEqual(summary["internet"]["down"], 936.0)
        self.assertEqual(len(summary["internet_history"]), 1)
        noc_web.speedtest_history, noc_web.last_speedtest = [], None
        noc_web._load_speedtest_history()
        self.assertEqual(noc_web.last_speedtest["server"], "Example ISP, Anytown")

    def test_history_is_capped(self):
        noc_web.speedtest_history.extend({"down": i} for i in range(noc_web.SPEEDTEST_HISTORY_MAX))
        with self._cli("speedtest", OOKLA):
            self.client.post("/api/speedtest")
        self.assertEqual(len(noc_web.speedtest_history), noc_web.SPEEDTEST_HISTORY_MAX)
        self.assertEqual(noc_web.speedtest_history[-1]["down"], 936.0)

    def test_failure_is_reported_and_not_recorded(self):
        with mock.patch("subprocess.run", side_effect=FileNotFoundError()), \
                mock.patch.object(noc_web, "SPEEDTEST_OK", False):
            resp = self.client.post("/api/speedtest")
        self.assertEqual(resp.status_code, 503)
        self.assertIn("error", resp.get_json())
        self.assertEqual(noc_web.speedtest_history, [])

    def test_damaged_history_file_is_ignored(self):
        with open(self.file, "w", encoding="utf-8") as f:
            f.write("{broken")
        noc_web._load_speedtest_history()
        self.assertEqual((noc_web.speedtest_history, noc_web.last_speedtest), ([], None))


if __name__ == "__main__":
    unittest.main()
