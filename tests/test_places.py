"""The world map of the Network page: country list, connections of the router, route (5.24.0)."""
import gzip
import io
import os
import sys
import tempfile
import unittest
import urllib.error
from datetime import date

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_network
import noc_places

LIST = gzip.compress(b"""1.0.0.0,1.0.0.255,AU
1.0.1.0,1.0.3.255,CN
8.8.8.0,8.8.8.255,US
2001:4860::,2001:4860:ffff:ffff:ffff:ffff:ffff:ffff,US
2a00::,2a00:ffff:ffff:ffff:ffff:ffff:ffff:ffff,DE
""")


def flow(src, dst, port, back=None, kind="tcp      6 431999 ESTABLISHED"):
    return (f"ipv4     2 {kind} src={src} dst={dst} sport=50000 dport={port} packets=1 bytes=60 "
            f"src={back or dst} dst=203.0.113.7 sport={port} dport=50000 [ASSURED] mark=0 use=2")


class TestCountryList(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "list.csv.gz")
        self.countries = noc_places.CountryList(lambda: self.path)

    def test_find(self):
        self.assertEqual((self.countries.find("8.8.8.8"), self.countries.date()), ("", None))
        with open(self.path, "wb") as f:
            f.write(LIST)
        for ip, code in (("0.0.0.1", ""), ("1.0.0.0", "AU"), ("1.0.0.255", "AU"), ("1.0.1.0", "CN"), ("1.0.4.0", ""),
                         ("8.8.7.255", ""), ("8.8.8.8", "US"), ("8.8.9.0", ""), ("223.1.1.1", ""),
                         ("2001:4860:4860::8888", "US"), ("2001:4861::1", ""), ("2a00:1::1", "DE"), ("2b00::1", "")):
            self.assertEqual(self.countries.find(ip), code, ip)
        self.assertTrue(self.countries.date())

    def test_download(self):
        asked = []

        def opener(request, timeout):
            asked.append(request.full_url[-14:-7])
            if len(asked) == 1:
                raise urllib.error.HTTPError(request.full_url, 404, "not yet", {}, None)
            return io.BytesIO(LIST)
        self.countries.download(opener, date(2027, 1, 1))
        self.assertEqual(asked, ["2027-01", "2026-12"])
        self.assertEqual(self.countries.find("1.0.0.1"), "AU")
        for bad in (b"<html>", LIST[:40], gzip.compress(b"<html>\n"), gzip.compress(b""), gzip.compress(b"x,y,US\n")):
            with self.assertRaises((ValueError, OSError)):
                self.countries.download(lambda r, timeout, bad=bad: io.BytesIO(bad))
        self.assertEqual(self.countries.find("1.0.0.1"), "AU")          # the good one stays
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["list.csv.gz"])


class TestConnections(unittest.TestCase):
    def test_lines(self):
        six = "ipv6 10 tcp 6 9 ESTABLISHED src={0} dst={1} sport=5 dport=443 src={1} dst={0} sport=443 dport=5 use=2"
        home = "2600:1700:1:2::"
        lines = [flow("192.168.1.5", "8.8.8.8", 443), flow("192.168.1.5", "1.0.0.1", 53, kind="udp      17 50"),
                 flow("192.168.1.5", "192.168.1.1", 53), flow("192.168.1.5", "239.255.255.250", 1900),
                 flow("192.168.1.5", "100.100.1.1", 41641),              # Tailscale's own range is not an outside place
                 flow("8.8.8.8", "203.0.113.7", 8443, back="192.168.1.9"),
                 flow("203.0.113.7", "192.168.56.1", 41641),             # the router itself (Tailscale), not a visitor
                 "ipv4 2 icmp 1 29 src=192.168.1.5 dst=1.0.0.1 type=8 code=0 id=1 src=1.0.0.1 dst=203.0.113.7 type=0",
                 six.format(home + "10", "2001:4860::1"), six.format(home + "11", "2a00::1"), six.format("2a00::9", home + "10"),
                 "", "garbage", "src=x dst=y", "ipv4 src=192.168.1.5"]
        self.assertEqual(noc_places.parse_connections(lines), [
            ("192.168.1.5", "8.8.8.8", 443, False), ("192.168.1.5", "1.0.0.1", 53, False),
            ("192.168.1.9", "8.8.8.8", 8443, True), ("192.168.1.5", "1.0.0.1", 0, False),
            (home + "10", "2001:4860::1", 443, False), (home + "11", "2a00::1", 443, False), (home + "10", "2a00::9", 443, True)])

    def test_router_answer_with_and_without_connections(self):
        old = "==time\n1800000000\n==leases\n==metrics\n{}\n==pools\n==reserved\n0\n==end\n"
        self.assertIsNone(noc_network.parse_router(old)["connections"])
        new = old.replace("==end", "==connections\n" + flow("192.168.1.5", "8.8.8.8", 443) + "\n==end")
        self.assertEqual(len(noc_network.parse_router(new)["connections"]), 1)

    def test_the_day_on_the_map(self):
        countries = noc_places.CountryList(lambda: "")
        countries.find = lambda ip: {"8.8.8.8": "US", "1.0.0.9": "AU"}.get(ip, "")
        places = noc_places.Places(countries)
        us, au, other = ("a", "8.8.8.8", 443, False), ("b", "1.0.0.9", 80, False), ("b", "9.9.9.9", 80, False)
        places.add([us, other], 1000)
        places.add([us, au], 1060)
        places.add([us], 1120)
        view = places.view({"1.0.0.9": "example.com"})
        self.assertEqual([p["country"] for p in view["places"]], ["AU", "US"])      # the newest first
        self.assertEqual((view["recent"][0]["site"], view["unknown"], view["total"]), ("example.com", 1, 3))
        places.add([("a", "1.1.1.1", 443, False), ("c", "8.8.8.8", 3478, False)], 1120)
        view = places.view()
        self.assertEqual([p["country"] for p in view["places"]], ["US", "AU"])
        self.assertEqual([(p["country"], p["devices"]) for p in view["browsing"]], [("AU", 1), ("US", 1)])   # without the VPN check
        places.kept.pop(("c", "8.8.8.8"))
        view = places.view()
        self.assertEqual(view["places"][1]["began"], 1000)                          # still the same connection
        places.add([us], 1120 + noc_places.QUIET)
        self.assertEqual(places.view()["places"][0]["country"], "US")               # back after a silence: new
        places.add([], 1120 + noc_places.QUIET + noc_places.KEEP)
        self.assertEqual(places.view()["total"], 0)

    def test_route(self):
        linux = "traceroute to 8.8.8.8 (8.8.8.8), 20 hops max\n 1  192.168.1.1  0.5 ms  0.4 ms\n 2  * * *\n 3  8.8.8.8  9.1 ms\n"
        windows = "\nTracing route to 8.8.8.8 over a maximum of 20 hops\n\n  1    <1 ms    <1 ms     1 ms  192.168.1.1 \n  2     *        *        *     Request timed out.\n  3     9 ms     9 ms     9 ms  8.8.8.8 \n\nTrace complete.\n"
        for text in (linux, windows):
            self.assertEqual(noc_places.parse_route(text), ["192.168.1.1", "", "8.8.8.8"])
        self.assertEqual(noc_places.parse_route(" 1  2001:db8::1  1 ms\n"), ["2001:db8::1"])


if __name__ == "__main__":
    unittest.main()
