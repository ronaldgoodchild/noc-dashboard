"""Portable edition: first-run test servers, launcher settings and removing the samples."""
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "portable")))

import noc_portable


class TestPortable(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        for patch in (mock.patch.object(noc_portable, "DATA_DIR", self.dir),
                      mock.patch.object(noc_portable, "LAUNCHER_FILE", os.path.join(self.dir, "portable.json")),
                      mock.patch.object(noc_portable, "LAUNCHER_LOG", os.path.join(self.dir, "portable.log")),
                      mock.patch.object(noc_portable, "default_gateway", lambda: "192.0.2.1")):
            patch.start()
            self.addCleanup(patch.stop)

    def test_test_servers_are_tagged_and_complete(self):
        nodes = noc_portable.test_servers(8082)
        self.assertGreaterEqual(len(nodes), 6)
        for n in nodes:
            self.assertIn(noc_portable.TEST_TAG, n["tags"])
            for key in ("group", "name", "ip", "connections", "card_color", "shares", "hosts"):
                self.assertIn(key, n)
        names = [n["name"] for n in nodes]
        self.assertIn("Router (gateway)", names)
        self.assertEqual(nodes[0]["connections"], [{"type": "HTTP", "port": 8082}])   # This PC: its own port

    def test_no_router_card_without_gateway(self):
        with mock.patch.object(noc_portable, "default_gateway", lambda: ""):
            self.assertNotIn("Router (gateway)", [n["name"] for n in noc_portable.test_servers(8082)])

    def test_seed_only_on_first_run(self):
        self.assertTrue(noc_portable.seed_test_servers(8082))
        path = os.path.join(self.dir, "noc_servers.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump([{"name": "Mine", "ip": "192.0.2.50"}], f)
        self.assertFalse(noc_portable.seed_test_servers(8082))          # never overwrites a real list
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)[0]["name"], "Mine")

    def test_launcher_defaults(self):
        cfg = noc_portable.load_launcher_settings()
        self.assertEqual((cfg["port"], cfg["lan"], cfg["open_browser"]), (8082, True, True))

    def test_bad_port_falls_back(self):
        noc_portable.write_json(noc_portable.LAUNCHER_FILE, {"port": 99999, "lan": False})
        cfg = noc_portable.load_launcher_settings()
        self.assertEqual((cfg["port"], cfg["lan"]), (8082, False))

    def test_remove_test_servers_keeps_own(self):
        saved = []
        web = types.SimpleNamespace(
            nodes=noc_portable.test_servers(8082) + [{"name": "Mine", "ip": "192.0.2.50", "tags": ["nas"]}],
            save_config=lambda: saved.append(True), log_event=lambda *a, **k: None)
        server = noc_portable.NocServer(8082, False)
        server.web = web
        self.assertGreaterEqual(server.remove_test_servers(), 6)
        self.assertEqual([n["name"] for n in web.nodes], ["Mine"])
        self.assertEqual(saved, [True])
        self.assertEqual(server.remove_test_servers(), 0)                # nothing left: no save
        self.assertEqual(saved, [True])

    def test_backup_zips_data_files(self):
        import zipfile
        for name in ("noc_servers.json", "noc_maintenance.json"):
            with open(os.path.join(self.dir, name), "w", encoding="utf-8") as f:
                f.write("{}")
        path = noc_portable.backup_data("test")
        self.assertEqual(sorted(zipfile.ZipFile(path).namelist()), ["noc_maintenance.json", "noc_servers.json"])


if __name__ == "__main__":
    unittest.main()
