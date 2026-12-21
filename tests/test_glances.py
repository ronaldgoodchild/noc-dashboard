"""Glances collector, raw numbers for the cards, and the optional share-usage scan."""
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_web

GB = 1024 ** 3
PAYLOAD = {
    "cpu": {"total": 12.34, "cpucore": 4},
    "mem": {"percent": 50.0, "used": 8 * GB, "total": 16 * GB},
    "load": {"min1": 0.5, "min5": 0.4, "min15": 0.3},
    "system": {"hostname": "box", "linux_distro": "Example Linux 1"},
    "uptime": "3 days, 1:02:03",
    "fs": [
        {"mnt_point": "/etc/hostname", "size": 100 * GB, "used": 40 * GB, "percent": 40.0, "fs_type": "ext4"},
        {"mnt_point": "/data", "size": 100 * GB, "used": 40 * GB, "percent": 40.0, "fs_type": "ext4"},
        {"mnt_point": "/big", "size": 900 * GB, "used": 90 * GB, "percent": 10.0, "fs_type": "ext4"},
        {"mnt_point": "/empty", "size": 0, "used": 0},
    ],
    "diskio": [{"disk_name": "sda", "read_bytes_rate_per_sec": 10}, {"disk_name": "sda1"}, {"disk_name": "loop0"}],
    "network": [{"interface_name": "lo", "bytes_recv_rate_per_sec": 999},
                {"interface_name": "eth0", "bytes_recv_rate_per_sec": 100, "bytes_sent_rate_per_sec": 50}],
    "containers": [{"name": "web", "status": "healthy", "image": ["img:1"]}, {"name": "old", "status": "exited"}],
    "processlist": [{"pid": 1, "name": "init", "memory_info": {"rss": 1024 ** 2}}],
}
NODE = {"name": "Box", "ip": "192.0.2.10", "tags": ["Glances"]}


class TestGlances(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.dict(noc_web.service_info, clear=True),
                  mock.patch.dict(noc_web.service_stats, clear=True),
                  mock.patch.dict(noc_web.share_usage_cache, clear=True),
                  mock.patch.dict(noc_web._cfg),
                  mock.patch.object(noc_web, "nodes", [dict(NODE)]),
                  mock.patch.object(noc_web, "log_event")):
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def _glances(payload=PAYLOAD):
        return mock.patch.object(noc_web.urllib.request, "urlopen",
                                 side_effect=lambda *a, **k: io.BytesIO(json.dumps(payload).encode()))

    def test_payload_is_normalised(self):
        noc_web._cfg["disk_capacity_gb"] = {"192.0.2.10": {"sda": 4000.8}}
        with self._glances() as urlopen:
            info = noc_web.get_glances_info(NODE)
        self.assertEqual(urlopen.call_args[0][0].full_url, "http://192.0.2.10:61208/api/4/all")
        self.assertEqual((info["cpu_pct"], info["ram_pct"], info["ram_total_gb"]), (12.3, 50.0, 16.0))
        # the same disk mounted twice appears once, under its readable name; biggest first
        self.assertEqual([v["label"] for v in info["volumes"]], ["/big", "/data"])
        self.assertEqual([(d["name"], d["size_gb"]) for d in info["physical_disks"]], [("sda", 4000.8)])
        self.assertEqual((info["net_rx_bps"], info["net_tx_bps"]), (100, 50))      # loopback ignored
        self.assertEqual((info["containers_running"], len(info["containers"])), (1, 2))

    def test_empty_payload_and_bad_settings_do_not_crash(self):
        noc_web._cfg["disk_capacity_gb"] = "oops"
        with self._glances({}):
            self.assertEqual(noc_web.get_glances_info(NODE)["volumes"], [])

    def test_unreachable_agent_returns_an_error(self):
        with mock.patch.object(noc_web.urllib.request, "urlopen", side_effect=OSError("refused")):
            self.assertIn("refused", noc_web.get_glances_info(NODE)["error"])

    def test_raw_numbers_reach_the_status_api(self):
        with self._glances():
            noc_web.fetch_all_service_stats()
        self.assertIn({"val": "12.3%", "lbl": "CPU"}, noc_web.service_stats["192.0.2.10"])
        client = noc_web.app.test_client()
        with client.session_transaction() as sess:
            sess.update(noc_web.session_for(noc_web.users.get("owner")))
        node = client.get("/api/status").get_json()["nodes"][0]
        self.assertEqual(node["glances_info"]["cpu_pct"], 12.3)
        noc_web.service_info["192.0.2.10"] = {"error": "down"}
        self.assertIsNone(client.get("/api/status").get_json()["nodes"][0]["glances_info"])

    def test_synology_storage_replaces_the_glances_volumes(self):
        info = {"type": "glances", "volumes": ["old"]}
        syno = {"volumes": ["v1", "v2"], "disks": ["d1"]}
        with mock.patch.object(noc_web, "get_synology_info", return_value=syno):
            noc_web._add_synology_storage(NODE, {"glances"}, info)
            self.assertEqual(info["volumes"], ["old"])
            noc_web._add_synology_storage(NODE, {"glances", "synology"}, info)
        self.assertEqual((info["volumes"], info["synology_disks"]), (["v1", "v2"], ["d1"]))
        with mock.patch.object(noc_web, "get_synology_info", side_effect=RuntimeError):
            noc_web._add_synology_storage(NODE, {"synology"}, info)    # DSM down: keep what we have
        self.assertEqual(info["volumes"], ["v1", "v2"])


@unittest.skipUnless(noc_web.PARAMIKO_OK, "paramiko is not installed")
class TestShareScan(TestGlances):
    # only the setup is shared
    test_payload_is_normalised = test_empty_payload_and_bad_settings_do_not_crash = None
    test_unreachable_agent_returns_an_error = test_raw_numbers_reach_the_status_api = None
    test_synology_storage_replaces_the_glances_volumes = None

    def test_off_unless_configured(self):
        with mock.patch.object(noc_web.paramiko, "SSHClient") as ssh:
            noc_web._scan_shares_for_node({**NODE, "shares": [{"user": "u", "pass": "p"}]})
        ssh.assert_not_called()

    def test_du_output_is_parsed(self):
        noc_web._cfg["share_scan_hosts"] = {"192.0.2.10": "/vol 1/"}
        out = "2.0T\t/vol 1/media\n512M\t/vol 1/docs\n1G\t/vol 1/@system\n3T\t/vol 1\n"
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(noc_web, "DATA_DIR", tmp), \
                mock.patch.object(noc_web.paramiko, "SSHClient") as ssh:
            run = ssh.return_value.exec_command
            run.return_value = (None, io.BytesIO(out.encode()), None)
            noc_web._scan_shares_for_node({**NODE, "shares": [{"user": "u", "pass": "p"}]})
        self.assertIn("'/vol 1'", run.call_args[0][0])
        self.assertEqual(noc_web.share_usage_cache["192.0.2.10"]["shares"],
                         [{"name": "media", "gb": 2048.0}, {"name": "docs", "gb": 0.5}])


if __name__ == "__main__":
    unittest.main()
