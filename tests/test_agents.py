"""noc_agent.py / noc_local.py: access list, Linux volume clean-up and headless start.

The agents create a settings file next to themselves, so every test runs a copy in a temp folder.
"""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

WEB = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web"))
GB = 1024 ** 3


class TestAgent(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = shutil.copy(os.path.join(WEB, "noc_agent.py"), self.tmp.name)
        spec = importlib.util.spec_from_file_location("noc_agent_under_test", path)
        self.agent = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.agent)

    def _allowed(self, client, allow):
        handler = next(c for c in vars(self.agent).values()
                       if isinstance(c, type) and hasattr(c, "_check_allowed"))
        with mock.patch.dict(self.agent.CFG, {"allow_ips": allow}):
            return handler._check_allowed(types.SimpleNamespace(client_address=(client, 1)))

    def test_allow_list_accepts_addresses_and_networks(self):
        self.assertTrue(self._allowed("203.0.113.9", []))            # empty list = everyone
        self.assertTrue(self._allowed("192.0.2.5", ["192.0.2.5"]))
        self.assertTrue(self._allowed("192.0.2.77", ["192.0.2.0/24"]))
        self.assertFalse(self._allowed("203.0.113.9", ["192.0.2.0/24", "192.0.2.5"]))
        self.assertFalse(self._allowed("203.0.113.9", ["not-an-ip"]))

    def test_linux_volumes_skip_boot_and_collapse_bind_mounts(self):
        part = lambda dev, mnt: types.SimpleNamespace(device=dev, mountpoint=mnt, fstype="ext4", opts="rw")
        sizes = {"/boot/efi": 1 * GB, "/": 50 * GB, "/data/apps": 900 * GB, "/data": 900 * GB, "/tiny": 2 * GB}
        parts = [part("/dev/sda1", "/boot/efi"), part("/dev/sda2", "/"), part("/dev/sdb1", "/data/apps"),
                 part("/dev/sdb1", "/data"), part("/dev/sdc1", "/tiny")]
        usage = lambda m: types.SimpleNamespace(total=sizes[m], used=0, free=sizes[m], percent=0.0)
        with mock.patch.object(self.agent.platform, "system", return_value="Linux"), \
                mock.patch.object(self.agent.psutil, "disk_partitions", return_value=parts), \
                mock.patch.object(self.agent.psutil, "disk_usage", side_effect=usage):
            volumes = self.agent.collect_info()["volumes"]
        self.assertEqual([v["label"] for v in volumes], ["/data", "/"])


class TestLocalAgentHeadless(unittest.TestCase):
    def test_module_loads_without_a_display(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copy(os.path.join(WEB, "noc_local.py"), tmp)
            code = ("import sys; sys.argv=['noc_local.py','--headless']; import noc_local as n;"
                    "assert n._HEADLESS; assert 'tkinter' not in sys.modules; print('ok')")
            out = subprocess.run([sys.executable, "-c", code], cwd=tmp, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("ok", out.stdout)


if __name__ == "__main__":
    unittest.main()
