"""The Network page: DNS checks, the router over SSH, AdGuard Home and who may see it (5.23.0)."""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_network
import noc_users
import noc_web
from noc_history import History

T0 = 1_800_000_000 // 86400 * 86400
ROUTER = """==time
1800000000
==leases
1800003600 02:00:00:00:00:0a 192.0.2.100 office-pc 01:02
0 02:00:00:00:00:0b 192.0.2.101 * *
1799999000 02:00:00:00:00:0c 198.51.100.5 <b>tv</b> *
duid 000100012c
1800003600 1234 v6host 100 2001:db8::5/128
==metrics
{
    "dns_queries_forwarded": 40,
    "dns_local_answered": 60,
    "dhcp_request": 5
}
==pools
lan,192.0.2.1,255.255.255.0,100,50,
wan,,,,,1
guest,198.51.100.1/24,,100,,
broken,,,,,
==reserved
3
==end
"""


def dns_answer(query, code=0, records=()):
    """A DNS server's answer to this query; records are (type, data)."""
    question = query[12:query.index(b"\0", 12) + 5]
    body = b"".join(b"\xc0\x0c" + kind.to_bytes(2, "big") + b"\0\1\0\0\0\x3c" + len(d).to_bytes(2, "big") + d
                    for kind, d in records)
    return query[:2] + (0x8180 | code).to_bytes(2, "big") + b"\0\1" + len(records).to_bytes(2, "big") + b"\0\0\0\0" + question + body


class TestDns(unittest.TestCase):
    def ask(self, reply, **kw):
        server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(server.close)
        server.bind(("127.0.0.1", 0))
        server.settimeout(5)

        def serve():
            query, who = server.recvfrom(4096)
            server.sendto(reply(query), who)
        threading.Thread(target=serve, daemon=True).start()
        return noc_network.ask_dns("127.0.0.1", "example.com", port=server.getsockname()[1], **kw)

    def test_address_and_name_answers(self):
        got = self.ask(lambda q: dns_answer(q, records=[(5, b"\1a\0"), (1, bytes([192, 0, 2, 7]))]))
        self.assertEqual((got["code"], got["answers"]), (0, ["192.0.2.7"]))
        got = self.ask(lambda q: dns_answer(q, records=[(12, b"\2pc\3lan\0")]), qtype=12)
        self.assertEqual(got["answers"], ["pc.lan"])

    def test_wrong_or_broken_answers_are_ignored(self):
        self.assertIsNone(self.ask(lambda q: b"\0\0" + dns_answer(q)[2:] if q[:2] != b"\0\0" else b""))
        self.assertIsNone(self.ask(lambda q: b"x"))
        self.assertIsNone(self.ask(lambda q: dns_answer(q, records=[(1, b"1234")])[:-3]))
        loop = self.ask(lambda q: dns_answer(q, records=[(12, b"\xc0\x29")]), qtype=12)     # a name that points at itself
        self.assertEqual(loop["answers"], [""])

    def check(self, **answers):
        def ask(_server, name, *_a, **_kw):
            if name.endswith("." + noc_network.TEST_NAME):
                return answers.get("fresh")
            return answers.get({noc_network.TEST_NAME: "known", noc_network.BROKEN_NAME: "broken"}.get(name, "ad"))
        return noc_network.check_dns("192.0.2.1", ask)

    def test_dnssec_and_ad_blocking(self):
        ok = {"ms": 1, "code": 0, "answers": ["203.0.113.5"]}
        plain = self.check(fresh=ok, known=ok, broken=ok, ad=ok)
        self.assertEqual((plain["online"], plain["dnssec"], plain["blocks_ads"]), (True, False, False))
        safe = self.check(fresh=ok, known=ok, broken={**ok, "code": 2}, ad={**ok, "answers": ["0.0.0.0"]})
        self.assertEqual((safe["dnssec"], safe["blocks_ads"]), (True, True))
        self.assertFalse(self.check()["online"])
        # without internet every look-up fails: that says nothing about DNSSEC or ads
        lost = self.check(fresh={**ok, "code": 2}, known={**ok, "code": 2}, broken={**ok, "code": 2}, ad={**ok, "code": 2})
        self.assertEqual((lost["online"], lost["dnssec"], lost["blocks_ads"]), (True, None, None))


class TestRouter(unittest.TestCase):
    def test_answer_of_the_router(self):
        r = noc_network.parse_router(ROUTER)
        self.assertEqual([(x["ip"], x["name"], x["left"]) for x in r["leases"]],
                         [("192.0.2.100", "office-pc", 3600), ("192.0.2.101", "", None), ("198.51.100.5", "<b>tv</b>", 0)])
        self.assertEqual([(p["name"], p["cidr"], p["size"]) for p in r["pools"]],
                         [("lan", "192.0.2.0/24", 50), ("guest", "198.51.100.0/24", 150)])
        self.assertEqual((r["metrics"]["dhcp_request"], r["reserved"]), (5, 3))

    def test_an_incomplete_answer_is_an_error(self):
        for text in ("", "Permission denied", ROUTER.replace("==end", "")):
            with self.assertRaises(ValueError):
                noc_network.parse_router(text)
        self.assertEqual(noc_network.parse_router(ROUTER.replace('"dns', "dns"))["metrics"], {})

    def test_the_key_can_do_one_thing(self):
        self.assertFalse(set(noc_network.COMMAND) & set("'\"\\"))        # it travels inside both kinds of quotes
        self.assertNotIn("uci -q show network", noc_network.COMMAND)     # that would print VPN keys and passwords
        line = noc_network.key_line("ssh-ed25519 AAAA")
        self.assertTrue(line.startswith('command="') and "no-pty ssh-ed25519 AAAA" in line)
        self.assertLess(len(line), 4000)                                 # the longest line dropbear reads

    @unittest.skipUnless(sys.platform != "win32" and shutil.which("sh"), "needs a Unix shell")
    def test_the_command_runs_in_a_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            scripts = {"uci": 'case "$*" in "-q show dhcp") printf "dhcp.lan=dhcp\\ndhcp.nas=host\\n";; '
                              '*lan.ipaddr) echo 192.0.2.1;; *lan.limit) echo 50;; *) exit 1;; esac',
                       "ubus": "echo '{\"dhcp_request\": 7}'"}
            for name, body in scripts.items():
                with open(os.path.join(tmp, name), "w") as f:
                    f.write("#!/bin/sh\n" + body + "\n")
                os.chmod(os.path.join(tmp, name), 0o755)
            out = subprocess.run(["sh", "-c", noc_network.COMMAND], capture_output=True, text=True,
                                 env={**os.environ, "PATH": tmp + os.pathsep + os.environ["PATH"]}).stdout
        r = noc_network.parse_router(out)
        self.assertEqual((r["pools"][0]["cidr"], r["pools"][0]["size"]), ("192.0.2.0/24", 50))
        self.assertEqual((r["metrics"], r["reserved"]), ({"dhcp_request": 7}, 1))


STATS = {"time_units": "hours", "num_dns_queries": 200, "num_blocked_filtering": 20, "num_replaced_safebrowsing": 2,
         "num_replaced_parental": 0, "avg_processing_time": 0.0123, "dns_queries": [100, 100], "blocked_filtering": [5, 15],
         "replaced_safebrowsing": [0, 2], "replaced_parental": [0, 0], "top_queried_domains": [{"example.com": 90}],
         "top_clients": [{"192.0.2.100": 150}], "top_blocked_domains": [{"ads.example.net": 20}]}


class TestAdGuard(unittest.TestCase):
    def fake(self, cfg, path, **query):
        if path == "querylog" and query.get("reason"):
            return {"data": [{"time": "2027-01-01T10:00:00Z", "reason": "FilteredSafeBrowsing", "client": "192.0.2.100",
                              "question": {"name": "bad.example.net", "type": "A"}},
                             {"reason": "NotFilteredNotFound", "question": {"name": "ok.example.net"}}]}
        return {"status": {"version": "v0", "protection_enabled": True}, "stats": STATS, "dns_info": {"dnssec_enabled": True},
                "querylog": {"data": [{"question": {"type": "A"}, "cached": True}, {"question": {"type": "AAAA"}, "cached": False}]}}[path]

    def test_numbers(self):
        a = noc_network.ask_adguard({}, self.fake)
        self.assertEqual((a["queries"], a["blocked"], a["threats"], a["ms"], a["cache_pct"]), (200, 20, 2, 12.3, 50.0))
        self.assertEqual((a["blocked_over_time"], a["top_domains"]), ([5, 17], [["example.com", 90]]))
        self.assertEqual([(e["domain"], e["severity"]) for e in a["events"]], [("bad.example.net", "High")])

    def test_another_page_at_that_address(self):
        with self.assertRaises(ValueError):
            noc_network.ask_adguard({}, lambda *a, **k: {"hello": 1})

    def test_the_password_does_not_follow_a_redirect(self):
        import http.server
        seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.path)
                self.send_response(302)
                self.send_header("Location", "/elsewhere")
                self.end_headers()

            def log_message(self, *args):
                pass
        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with self.assertRaises(ValueError):
            noc_network._adguard_get({"url": f"http://127.0.0.1:{server.server_port}", "user": "a", "password": "b"}, "status")
        self.assertEqual(seen, ["/control/status"])


class TestSettings(unittest.TestCase):
    def test_good(self):
        c, problem = noc_network.clean_config({"dns_servers": [" 192.0.2.1 ", ""], "subnets": [{"cidr": "192.168.7.9/24"}],
                                               "router": {"host": "router.lan:2222"}, "adguard": {"url": "http://192.0.2.1:3000/"}})
        self.assertIsNone(problem)
        self.assertEqual((c["dns_servers"], c["subnets"][0]["cidr"]), (["192.0.2.1"], "192.168.7.0/24"))
        self.assertEqual((c["router"]["user"], c["adguard"]["url"]), ("root", "http://192.0.2.1:3000"))
        self.assertIsNotNone(noc_network.clean_config(None)[0])

    def test_bad(self):
        for data in ({"dns_servers": ["router"]}, {"subnets": [{"cidr": "8.8.8.0/24"}]}, {"subnets": [{"cidr": "10.0.0.0/8"}]},
                     {"subnets": [{"cidr": "x"}]}, {"router": {"host": "-oProxyCommand=x"}}, {"router": {"host": "a b"}},
                     {"router": {"host": "r", "user": "a;b"}}, {"adguard": {"url": "file:///etc/passwd"}},
                     {"adguard": {"url": "http://"}}, {"dns_servers": ["192.0.2.1"] * 7}):
            self.assertIsNone(noc_network.clean_config(data)[0], data)

    def test_the_saved_password_is_only_kept_for_the_same_address(self):
        old = noc_network.clean_config({"adguard": {"url": "http://a", "user": "u", "password": "synthetic"}})[0]
        keep = lambda **ad: noc_network.clean_config({"adguard": ad}, old)[0]["adguard"]["password"]      # noqa: E731
        self.assertEqual(keep(url="http://a", user="u"), "synthetic")
        self.assertEqual(keep(url="http://evil", user="u"), "")
        self.assertEqual(keep(url="http://a", user="other"), "")

    def test_first_guess(self):
        self.assertEqual(noc_network.suggest(["127.0.0.1", "8.8.8.8", "10.1.2.3", "10.1.2.9:80", "nas"]),
                         {"cidr": "10.1.2.0/24", "router": "10.1.2.1"})
        self.assertIsNone(noc_network.suggest(["nas"]))


class TestCollector(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.logged, self.up = [], {"192.168.7.5"}
        self.history = History(os.path.join(self.tmp.name, "h.db"))
        self.net = self.make()

    def make(self):
        return noc_network.Network(lambda: self.tmp.name, lambda: self.history, lambda ip, _t: (ip in self.up, 1.5),
                                   lambda msg, level: self.logged.append(msg))

    def use(self, **data):
        config, problem = noc_network.clean_config(data)
        self.assertIsNone(problem)
        self.net.save(config)

    def test_nothing_set_up_shows_nothing(self):
        self.net.collect()
        v = self.net.view({})
        self.assertEqual((v["devices"], v["subnets"], v["dns"], v["router"], v["adguard"]), ([], [], [], None, None))
        self.assertFalse(any(s["set_up"] for s in v["sources"].values()))

    def test_devices_that_answer(self):
        self.use(subnets=[{"name": "Home", "cidr": "192.168.7.0/28"}])
        self.net.collect()
        v = self.net.view({"192.168.7.5": "NAS"})
        self.assertEqual([(d["ip"], d["noc"], d["online"], d["net"]) for d in v["devices"]], [("192.168.7.5", "NAS", True, "Home")])
        self.assertEqual((v["subnets"][0]["used"], v["subnets"][0]["size"], v["subnets"][0]["kind"]), (1, 14, "answering"))
        self.assertEqual(self.history.net_day()["devices"][0], 1)

    def test_router_leases_and_rates(self):
        self.use(router={"host": "192.0.2.1"})
        open(self.net.key_file, "w").close()
        answers = [noc_network.parse_router(ROUTER) for _ in range(3)]
        answers[1]["metrics"] = {"dns_queries_forwarded": 60, "dns_local_answered": 120, "dhcp_request": 7}
        with mock.patch.object(noc_network, "ask_router", side_effect=answers), \
                mock.patch.object(noc_network.time, "time", side_effect=lambda: self.now):
            self.now = T0
            self.net.collect()
            self.assertEqual(self.net.rates, {})                       # one look at a counter says nothing yet
            self.now += 60
            self.net.collect()
            self.assertEqual(self.net.rates, {"dhcp_rate": 2, "dns_rate": 80, "cache_pct": 75})
            v = self.net.view({})
            self.assertEqual([(s["name"], s["used"], s["pct"]) for s in v["subnets"]], [("lan", 2, 4), ("guest", 1, 1)])
            self.now += 60
            self.net.collect()                                         # lower counters: dnsmasq was restarted
            self.assertEqual(self.net.rates, {})

    def test_a_source_that_fails_shows_no_old_numbers(self):
        self.use(adguard={"url": "http://192.0.2.1"})
        with mock.patch.object(noc_network, "ask_adguard", side_effect=[{"queries": 1, "blocked": 0, "threats": 0, "adult": 0},
                                                                        ValueError("refused"), ValueError("refused")]):
            for _ in range(3):
                self.net.collect()
        v = self.net.view({})
        self.assertEqual((v["adguard"], v["sources"]["adguard"]["ok"], v["sources"]["adguard"]["error"]), (None, False, "refused"))
        self.assertEqual(len(self.logged), 1)                          # said once, not every minute

    def test_settings_survive_a_restart_and_hide_the_password(self):
        self.use(adguard={"url": "http://192.0.2.1", "user": "u", "password": "synthetic"})
        again = self.make()
        self.assertEqual(again.config["adguard"]["password"], "synthetic")
        self.assertNotIn("synthetic", json.dumps([again.public_config(), again.view({})]))
        self.assertTrue(again.public_config()["adguard"]["password_set"])
        with open(self.net.path, "w") as f:
            f.write("{broken")
        self.assertEqual(self.make().config["dns_servers"], [])


class TestSavedNumbers(unittest.TestCase):
    def test_graph_and_yesterday(self):
        with tempfile.TemporaryDirectory() as tmp:
            h = History(os.path.join(tmp, "h.db"))
            h.record_net({"leases": 10}, T0)
            h.record_net({"leases": 20}, T0 + 86400)
            h.record_net({"leases": 30}, T0 + 86400 + 60)
            self.assertEqual(h.net_day(T0 + 86400 + 90)["leases"], [25, 10])
            v = h.net_view("24h", T0 + 86400 + 90)
            self.assertEqual((len(v["series"]["leases"]), v["series"]["leases"][-1], v["series"]["leases"][5]), (48, 25, None))


class TestPages(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        net = noc_network.Network(lambda: self.tmp.name, lambda: None, lambda ip, t: (False, 0))
        for patch in (mock.patch.object(noc_web, "network", net), mock.patch.object(noc_web, "log_event"),
                      mock.patch.object(noc_web, "USERS_FILE", os.path.join(self.tmp.name, "u.json")),
                      mock.patch.object(noc_web, "nodes", [{"ip": "192.168.7.5:80", "name": "Web"}, {"ip": "192.168.7.5", "name": "NAS"}]),
                      mock.patch.dict(noc_web.app.config, {"TESTING": False})):
            patch.start()
            self.addCleanup(patch.stop)

    def client(self, user):
        c = noc_web.app.test_client()
        with c.session_transaction() as s:
            s.update(noc_web.session_for(user))
        return c

    def test_only_for_administrators(self):
        self.assertIn("/login", noc_web.app.test_client().get("/network").location)
        for name in ("network_page", "api_network", "api_network_history", "api_network_setup", "api_network_countries", "api_network_route"):
            self.assertNotIn(name, noc_web.VIEWER_GET | noc_web.VIEWER_POST)
        owner = self.client(noc_web.users.get(noc_users.OWNER_ID))
        page = owner.get("/network").get_data(as_text=True)
        self.assertIn("Network Services", page)
        files = re.findall(r'(?:src|href)="(/static/[^"]+)"', page)
        self.assertGreater(len(files), 3)
        for f in files:                                                 # a new version is never mixed with old files
            self.assertTrue(f.endswith("?v=" + noc_web.APP_VERSION), f)
        self.assertIn('href="/network"', owner.get("/").get_data(as_text=True))
        self.assertEqual(owner.get("/api/network/history?range=x").status_code, 400)

    def test_setup_makes_a_key_and_never_sends_the_password(self):
        owner = self.client(noc_web.users.get(noc_users.OWNER_ID))
        self.assertEqual(owner.get("/api/network/setup").get_json()["suggest"]["cidr"], "192.168.7.0/24")
        self.assertEqual(owner.post("/api/network/setup", json={"dns_servers": ["x"]}).status_code, 400)
        self.assertEqual(owner.post("/api/network/setup", data="x").status_code, 200)       # empty = nothing set up
        try:
            import paramiko  # noqa: F401
        except ImportError:
            self.skipTest("paramiko is not installed")
        r = owner.post("/api/network/setup", json={"router": {"host": "192.0.2.1"}, "adguard": {"url": "http://192.0.2.1", "password": "synthetic"}})
        self.assertRegex(r.get_json()["router"]["command"], r"^touch \S+; sed -i '/ noc-dashboard\$/d' \S+; echo 'command=.* ssh-ed25519 \S+ noc-dashboard' >> ")
        self.assertNotIn("synthetic", r.get_data(as_text=True))
        self.assertNotIn("PRIVATE", r.get_data(as_text=True))
        first = r.get_json()["router"]["command"]
        self.assertEqual(owner.get("/api/network/setup").get_json()["router"]["command"], first)       # the key stays the same
        if sys.platform != "win32":
            self.assertEqual(os.stat(noc_web.network.key_file).st_mode & 0o77, 0)

    def test_data(self):
        with mock.patch.object(noc_web, "event_log", [{"ts": "2027-01-01 10:00:00", "level": "WARN", "msg": "Failed login attempt from 192.0.2.9 (x)"},
                                                      {"ts": "2027-01-01 10:00:01", "level": "INFO", "msg": "Scanner started"}]), \
                mock.patch.object(noc_web, "saved_history", None):
            noc_web.network.devices = {"192.168.7.5": {"name": "", "ms": 1, "seen": time.time(), "first": 0}}
            d = self.client(noc_web.users.get(noc_users.OWNER_ID)).get("/api/network").get_json()
        self.assertEqual(d["devices"][0]["noc"], "NAS")                # the machine, not a service on it
        self.assertEqual([e["severity"] for e in d["sign_ins"]], ["Medium"])
        self.assertEqual(d["servers"]["total"], 2)

    def test_map(self):
        owner = self.client(noc_web.users.get(noc_users.OWNER_ID))
        good = {"home": ["40.7128", "-74.006"]}
        self.assertEqual(owner.post("/api/network/setup", json=good).get_json()["home"], [40.71, -74.01])     # rounded: a town, not a house
        for bad in ("x", ["91", "0"], ["1"], ["nan", "0"], 5):
            self.assertEqual(owner.post("/api/network/setup", json={"home": bad}).status_code, 400, bad)
        with mock.patch.object(noc_web, "_traceroute", return_value=" 1  192.168.7.1  1 ms\n 2  8.8.8.8  9 ms\n") as trace:
            for bad in ("192.168.7.1", "example.com", "-I", "", "127.0.0.1"):
                self.assertEqual(owner.post("/api/network/route", json={"host": bad}).status_code, 400, bad)
            trace.assert_not_called()
            r = owner.post("/api/network/route", json={"host": "8.8.8.8"}).get_json()
            self.assertEqual([h["ip"] for h in r["hops"]], ["192.168.7.1", "8.8.8.8"])
            trace.return_value = "traceroute is not installed"
            self.assertEqual(owner.post("/api/network/route", json={"host": "8.8.8.8"}).status_code, 502)
        with mock.patch.object(noc_web.network.countries, "download", side_effect=OSError("no internet")):
            self.assertEqual(owner.post("/api/network/countries").status_code, 502)
        with mock.patch.object(noc_web.network.countries, "download") as download:
            owner.get("/api/network")
            download.assert_not_called()                                # only the button downloads it
            self.assertTrue(owner.post("/api/network/countries").get_json()["ok"])

    def test_settings_are_in_the_backup_but_the_key_is_not(self):
        names = noc_web._data_files()
        self.assertIn("noc_network.json", names)
        self.assertNotIn("noc_router_key", names)

    def test_every_icon_exists(self):
        web = os.path.dirname(noc_web.__file__)
        with open(os.path.join(web, "templates", "network.html"), encoding="utf-8") as f:
            html = f.read()
        with open(os.path.join(web, "static", "js", "network.js"), encoding="utf-8") as f:
            js = f.read()
        used = set(re.findall(r"icon\('(\w+)'\)", html + js)) | set(re.findall(r"(?:card|tile|count)\('(\w+)'", js))
        self.assertEqual(used - set(re.findall(r'id="i-(\w+)"', html)), set())


if __name__ == "__main__":
    unittest.main()
