import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

from noc_history import History

T0 = 1_800_000_000 // 86400 * 86400      # a fixed midnight, so nothing depends on today's date
GROUPS = {"Lab": ["a", "b"], "Other": ["c"]}


class TestHistory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "h.db")
        self.logged = []
        self.h = self._open()

    def _open(self):
        return History(self.path, lambda msg, level: self.logged.append((level, msg)))

    def _scan(self, at, down=(), **load):
        results = {ip: ip not in down for ip in "abc"}
        self.assertTrue(self.h.record(results, {ip: ip.upper() for ip in down}, now=T0 + at, **load))

    def test_outage_and_uptime_survive_a_restart(self):
        self._scan(0)
        self._scan(60, down="a")
        self._scan(120, down="a")
        self.h = self._open()                                   # the NOC restarts while "a" is down
        self.assertEqual(self.h.open_outages(), {"a": T0 + 60})
        self._scan(180)
        self.assertEqual(self.h.open_outages(), {})
        self.assertEqual(self.h.outages("a"), [{"start": T0 + 60, "end": T0 + 180, "open": False}])
        self.assertEqual(self.h.uptime(now=T0 + 180)["a"], {"up": 2, "total": 4})
        self.assertEqual(self.h.uptime(now=T0 + 180)["b"], {"up": 4, "total": 4})

    def test_recovery_while_the_noc_was_off_does_not_count_the_silence(self):
        self._scan(0, down="a")
        self._scan(60, down="a")
        self._scan(7200)
        self.assertEqual(self.h.outages("a")[0]["end"], T0 + 60)

    def test_view_marks_blocks_and_counts_uptime(self):
        for at in range(0, 3600, 300):                          # one watched hour, "a" down for 30 minutes
            self._scan(at, down="a" if 1200 <= at < 3000 else "", cpu=10, ram=40)
        v = self.h.view("5h", GROUPS, now=T0 + 3599)
        lab, other = v["groups"]
        self.assertEqual(len(v["seen"]), 60)
        self.assertEqual(sum(v["seen"]), 12)
        self.assertEqual([bool(d) for d in lab["down"]][-12:], [False] * 4 + [True] * 7 + [False])
        self.assertEqual(lab["uptime_pct"], 75.0)               # 30 of 2 x 60 minutes lost
        self.assertEqual(other["uptime_pct"], 100.0)
        self.assertEqual((v["cpu"][-1], v["ram"][-1], v["cpu"][0]), (10, 40, None))

    def test_every_range_ends_now(self):
        self._scan(0, down="c")
        for name, blocks in (("24h", 48), ("7d", 56), ("30d", 60)):
            v = self.h.view(name, GROUPS, now=T0 + 10)
            self.assertEqual((len(v["seen"]), v["seen"][-1], v["groups"][1]["down"][-1]), (blocks, True, ["C"]), name)

    def test_old_data_is_removed(self):
        self._scan(0, down="a")
        self._scan(60)
        self._scan(40 * 86400)
        self.assertEqual(self.h.outages("a"), [])
        self.assertEqual(self.h.uptime(now=T0 + 40 * 86400)["a"], {"up": 1, "total": 1})

    def test_damaged_file_is_set_aside(self):
        with open(self.path, "wb") as f:
            f.write(b"this is not a database" * 100)
        self._scan(0)
        self.assertTrue(os.path.exists(self.path + ".damaged"))
        self.assertEqual([level for level, _ in self.logged], ["WARN"])

    def test_unwritable_place_is_reported_once_and_never_raises(self):
        h = History(os.path.join(self.tmp.name, "missing", "h.db"), lambda m, level: self.logged.append(level))
        self.assertFalse(h.record({"a": True}, {}))
        self.assertEqual((h.uptime(), h.open_outages(), h.outages("a")), ({}, {}, []))
        self.assertEqual(h.view("24h", GROUPS)["groups"][0]["uptime_pct"], None)
        self.assertEqual(self.logged, ["ERROR"])


if __name__ == "__main__":
    unittest.main()
