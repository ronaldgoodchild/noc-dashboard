"""Desktop edition 3 (desktop/noc_desktop.py): everything that works without opening a window."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "desktop"))

import noc_desktop as desk

OLD = {"version": 2, "nodes": [
    {"name": "NAS", "ip": "192.168.1.10", "connections": [{"type": "SMB", "port": 445}], "tags": ["files"],
     "shares": [{"name": "public", "icon": "P"}, {"name": "media", "icon": "M", "user": "bob", "pass": "x"}]},
    {"name": "Router", "ip": "192.168.1.1", "connections": [{"type": "HTTP", "port": 80}], "manage_url": None},
    {"ip": "192.168.1.9"},
]}


class FakeWindow:
    def __init__(self, url="http://noc.test:8082/console"):
        self.url, self.loaded = url, None

    def get_current_url(self):
        return self.url

    def load_url(self, url):
        self.loaded = url

    def load_html(self, html):
        self.loaded = html


class TestChecks(unittest.TestCase):
    def test_host_is_safe_for_a_command_line(self):
        self.assertEqual(desk.clean_host(" 192.168.1.87:8006 "), "192.168.1.87")
        self.assertEqual(desk.clean_host("[fe80::1]"), "fe80::1")
        self.assertEqual(desk.clean_host("nas-1.lan"), "nas-1.lan")
        for bad in ("", None, "-oProxyCommand=calc", "a b", "a&calc", "a|b", "a\"b", "\\\\x", "a%PATH%", "a\ncalc"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                desk.clean_host(bad)

    def test_port(self):
        self.assertEqual(desk.clean_port("", 22), 22)
        self.assertEqual(desk.clean_port("2222", 22), 2222)
        for bad in ("x", -1, 65536, "22 & calc"):
            with self.assertRaises(ValueError):
                desk.clean_port(bad, 22)

    def test_share_path(self):
        self.assertEqual(desk.unc_path("192.168.1.10", "media/films"), r"\\192.168.1.10\media\films")
        self.assertEqual(desk.unc_path("nas"), r"\\nas")
        self.assertEqual(desk.unc_path("fe80::1", "c$"), r"\\fe80--1.ipv6-literal.net\c$")
        for bad in ("..\\x", "a\\..\\b", 'a"b', "a|b", "a:b"):
            with self.assertRaises(ValueError):
                desk.unc_path("nas", bad)

    def test_address(self):
        self.assertEqual(desk.clean_url("HTTP://Nas:8082/console"), ["http://nas:8082"])
        self.assertEqual(desk.clean_url("nas:8082"), ["https://nas:8082", "http://nas:8082"])
        for bad in ("", "ftp://nas", "file:///c:/x", "javascript:alert(1)", "http://", "http://a b", "http://u:p@nas"):
            with self.assertRaises(ValueError, msg=bad):
                desk.clean_url(bad)


class TestOldServerList(unittest.TestCase):
    def test_named_shares_keep_their_name_and_the_login_goes_first(self):
        nas, router = desk.convert_old_nodes(OLD)
        self.assertEqual(nas["shares"][0], {"user": "bob", "pass": "x"})
        self.assertEqual([s["name"] for s in nas["shares"][1:]], ["public", "media"])
        self.assertEqual((nas["group"], nas["tags"]), ("Servers", ["files"]))
        self.assertEqual((router["manage_url"], router["shares"]), ("", []))

    def test_import_twice_adds_nothing_the_second_time(self):
        with tempfile.TemporaryDirectory() as folder:
            old = os.path.join(folder, "old", "noc_config.json")
            desk.write_json(old, OLD)
            desk.write_json(os.path.join(folder, "old", "noc_sms_config.json"), {"enabled": True})
            local = desk.LocalNoc(os.path.join(folder, "data"))
            self.assertEqual(local.import_old(old), 2)
            self.assertEqual(local.import_old(old), 0)
            self.assertEqual(len(local.servers()), 2)
            self.assertEqual(desk.read_json(os.path.join(local.data_dir, "noc_sms.json"), {}), {"enabled": True})

    def test_file_without_servers(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                desk.LocalNoc(folder).import_old(os.path.join(folder, "missing.json"))


class TestBridge(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        patch = mock.patch.object(desk, "CONFIG_FILE", os.path.join(self.folder.name, "desktop.json"))
        patch.start()
        self.addCleanup(patch.stop)
        self.bridge = desk.Bridge({"mode": "remote", "url": "http://noc.test:8082"}, desk.LocalNoc(self.folder.name))
        self.bridge._window = FakeWindow()
        self.bridge._base = "http://noc.test:8082"

    def test_other_pages_cannot_use_it(self):
        self.assertTrue(self.bridge.info()["ok"])
        for url in ("https://evil.test/", "http://noc.test:8082.evil.test/", "http://noc.test/", None):
            self.bridge._window.url = url
            with mock.patch.object(desk.subprocess, "Popen") as popen:
                self.assertFalse(self.bridge.connect("RDP", "nas", 3389)["ok"], url)
                popen.assert_not_called()

    def test_start_page_calls_do_not_work_from_the_noc(self):
        self.assertFalse(self.bridge.use_remote("http://evil.test")["ok"])
        self.assertFalse(self.bridge.use_local("")["ok"])
        self.assertFalse(self.bridge.pick_old_list()["ok"])

    def test_remote_desktop(self):
        with mock.patch.object(desk.subprocess, "Popen") as popen:
            self.assertTrue(self.bridge.connect("RDP", "192.168.1.5:3390", 3390)["ok"])
            popen.assert_called_once_with(["mstsc", "/v:192.168.1.5:3390"])
            popen.reset_mock()
            self.assertFalse(self.bridge.connect("SSH", "nas & calc", 22)["ok"])
            self.assertFalse(self.bridge.connect("Custom", "nas", 22)["ok"])
            popen.assert_not_called()

    def test_reports_open_only_from_the_same_noc(self):
        for bad in ("https://evil.test", "//evil.test", "/\\evil.test", ""):
            with mock.patch.dict(sys.modules, {"webview": mock.Mock()}) as modules:
                self.assertFalse(self.bridge.open_page(bad)["ok"], bad)
                modules["webview"].create_window.assert_not_called()

    def test_start_page_when_the_noc_cannot_be_reached(self):
        with mock.patch.object(desk, "find_noc", side_effect=ValueError("no answer </script>")):
            self.bridge._open_noc()
        page = self.bridge._window.loaded
        self.assertIn("no answer \\u003c/script>", page)
        self.assertIn('"url": "http://noc.test:8082"', page)
        self.assertTrue(self.bridge._choosing)


class TestTools(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tool = os.path.join(self.tmp.name, "My Tool.py")
        open(self.tool, "w").close()
        for name, value in (("PROGRAM_DIR", self.tmp.name), ("CONFIG_FILE", os.path.join(self.tmp.name, "desktop.json"))):
            patch = mock.patch.object(desk, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.config = {"mode": "local"}
        self.bridge = desk.Bridge(self.config, desk.LocalNoc(self.tmp.name))
        self.bridge._window, self.bridge._base = FakeWindow("http://127.0.0.1:1/console"), "http://127.0.0.1:1"

    def test_list_next_to_the_program_is_taken_over_once(self):
        with open(os.path.join(self.tmp.name, "noc_tools.json"), "w", encoding="utf-8") as f:
            json.dump([{"name": "Tool", "path": self.tool}, {"name": "gone", "path": "C:\\none\\x.exe"},
                       {"name": "bad", "path": "relative.exe"}, {"name": "bad", "path": self.tool + ".txt"}, 5], f)
        tools = self.bridge.tools()["tools"]
        self.assertEqual(tools, [{"name": "Tool", "found": True}, {"name": "gone", "found": False}])
        self.assertTrue(self.bridge.remove_tool("Tool")["ok"])
        self.assertEqual([t["name"] for t in self.bridge.tools()["tools"]], ["gone"])
        self.assertFalse(self.bridge.run_tool("gone")["ok"])

    def test_page_can_start_only_what_is_in_the_list(self):
        self.config["tools"] = [{"name": "Tool", "path": self.tool}]
        with mock.patch.object(desk.subprocess, "Popen") as popen, mock.patch.object(desk.shutil, "which", return_value="py.exe"):
            for bad in (self.tool, "calc.exe", "", None):
                self.assertFalse(self.bridge.run_tool(bad)["ok"])
            popen.assert_not_called()
            self.assertTrue(self.bridge.run_tool("Tool")["ok"])
            self.assertEqual(popen.call_args.args[0], ["py.exe", self.tool])
            self.bridge._window.url = "http://evil.test/"
            self.assertFalse(self.bridge.run_tool("Tool")["ok"])

    def test_share_path_is_copied(self):
        with mock.patch.object(desk.subprocess, "run") as run:
            self.assertEqual(self.bridge.copy_share("192.168.1.5:445", "media")["path"], "\\\\192.168.1.5\\media")
            self.assertEqual(run.call_args.kwargs["input"].decode("utf-16"), "\\\\192.168.1.5\\media")
            self.assertFalse(self.bridge.copy_share("nas", "a|b")["ok"])

    def test_data_folder_only_when_it_is_here(self):
        with mock.patch.object(desk.os, "startfile", create=True) as start:
            self.assertTrue(self.bridge.open_data()["ok"])
            self.config["mode"] = "remote"
            self.assertFalse(self.bridge.open_data()["ok"])
            start.assert_called_once_with(self.tmp.name)


class TestPageScript(unittest.TestCase):
    def test_script_only_calls_functions_that_exist(self):
        import re
        with open(os.path.join(ROOT, "desktop", "desktop.js"), encoding="utf-8") as f:
            script = f.read()
        names = set(re.findall(r"ask\('(\w+)'", script)) | set(re.findall(r"native\(\)\.(\w+)\(", script))
        self.assertGreater(len(names), 6)
        for name in names | {"open_share", "map_drive"}:
            self.assertTrue(callable(getattr(desk.Bridge, name, None)), name)

    def test_script_waits_until_the_page_is_read(self):
        with open(os.path.join(ROOT, "desktop", "desktop.js"), encoding="utf-8") as f:
            before_start = f.read().split("function start()")[0]
        self.assertIn("DOMContentLoaded", before_start)
        self.assertNotIn("document.body", before_start)

    def test_script_matches_the_web_pages(self):
        """The script hangs on to these parts of the web edition."""
        with open(os.path.join(ROOT, "web", "static", "js", "dashboard.js"), encoding="utf-8") as f:
            page = f.read()
        for part in ("function downloadRdp(", "function launchRustDesk(", "state.nodes", "mini-footer", "mini-conn",
                     "mini-name", 'data-ip="'):
            self.assertIn(part, page)
        for name in ("dashboard.html", "overview.html"):
            with open(os.path.join(ROOT, "web", "templates", name), encoding="utf-8") as f:
                self.assertIn('href="/logout"', f.read())


if __name__ == "__main__":
    unittest.main()
