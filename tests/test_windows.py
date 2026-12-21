"""CPU, memory and disks of Windows PCs without an agent (noc_windows.py)."""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_web
import noc_windows

ANSWER = json.dumps({"host": "PC1", "os": "Windows 11", "up": 90000, "cpu": 12, "ram": 16 * 1024 ** 2, "ramfree": 4 * 1024 ** 2,
                     "disks": [{"id": "C:", "free": 10 * 1024 ** 3, "size": 100 * 1024 ** 3}, {"id": "D:", "free": None, "size": None}]})


class TestWindows(unittest.TestCase):
    def setUp(self):
        noc_windows._next_time.clear()
        patch = mock.patch.object(noc_windows, "AVAILABLE", True)
        patch.start()
        self.addCleanup(patch.stop)

    def test_answer(self):
        info = noc_windows.parse(ANSWER)
        self.assertEqual((info["cpu_pct"], info["ram_pct"], info["ram_total_gb"], info["uptime_str"]), (12, 75.0, 16.0, "1d 1h"))
        self.assertEqual(info["volumes"], [{"label": "C:", "used_pct": 90.0, "total_gb": 100.0, "free_gb": 10.0}])
        self.assertEqual([s["lbl"] for s in noc_web._build_stats_from_info(info)], ["CPU", "MEM", "FREE", "UPTIME"])

    def test_who_is_asked(self):
        smb = {"ip": "192.0.2.1", "connections": [{"type": "SMB", "port": 445}]}
        self.assertTrue(noc_windows.is_candidate(smb))
        self.assertTrue(noc_windows.is_candidate({"ip": "192.0.2.1", "tags": ["Windows"]}))
        self.assertFalse(noc_windows.is_candidate({**smb, "tags": ["NAS"]}))
        self.assertFalse(noc_windows.is_candidate({"ip": "192.0.2.1", "connections": [{"type": "HTTP", "port": 80}]}))
        with mock.patch.object(noc_windows, "AVAILABLE", False):
            self.assertFalse(noc_windows.is_candidate(smb))

    def test_not_asked_again_too_soon(self):
        now = noc_windows.time.time()
        with mock.patch.object(noc_windows.time, "time", side_effect=lambda: now):
            self.assertTrue(noc_windows.is_due("a"))
            self.assertFalse(noc_windows.is_due("a"))
            now += noc_windows.EVERY
            self.assertTrue(noc_windows.is_due("a"))
            noc_windows.note_failure("a")
            now += noc_windows.EVERY
            self.assertFalse(noc_windows.is_due("a"))

    def test_host_never_becomes_part_of_the_script(self):
        with mock.patch.object(noc_windows.socket, "create_connection"), \
                mock.patch.object(noc_windows.subprocess, "run", return_value=mock.Mock(stdout=ANSWER, stderr="")) as run:
            self.assertEqual(noc_windows.ask("192.0.2.1:445")["hostname"], "PC1")
            self.assertEqual(run.call_args.kwargs["env"]["NOC_ASK_HOST"], "192.0.2.1")
            self.assertNotIn("192.0.2.1", " ".join(run.call_args.args[0]))
            run.reset_mock()
            for bad in ("x'; calc; '", "-x", ""):
                self.assertIn("error", noc_windows.ask(bad))
            run.assert_not_called()

    def test_failure_removes_old_numbers(self):
        node = {"ip": "192.0.2.1", "connections": [{"type": "SMB", "port": 445}]}
        with mock.patch.dict(noc_web.service_info, clear=True), mock.patch.dict(noc_web.service_stats, clear=True), \
                mock.patch.object(noc_web.noc_windows, "ask", side_effect=[noc_windows.parse(ANSWER), {"error": "no"}]):
            noc_web._fetch_windows(node)
            self.assertEqual(noc_web.service_info["192.0.2.1"]["type"], "windows")
            noc_web._fetch_windows(node)
            self.assertNotIn("192.0.2.1", noc_web.service_info)
            self.assertNotIn("192.0.2.1", noc_web.service_stats)


if __name__ == "__main__":
    unittest.main()
