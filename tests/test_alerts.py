"""ntfy alerts. The HTTP call is always mocked: no test may send a real message."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_web


class _Now:
    """threading.Thread stand-in that runs the target at once."""
    def __init__(self, target, daemon=None):
        self.start = target


class TestNtfy(unittest.TestCase):
    def setUp(self):
        noc_web.app.config["TESTING"] = True
        self.client = noc_web.app.test_client()
        for p in (mock.patch.object(noc_web.threading, "Thread", _Now),
                  mock.patch.object(noc_web, "log_event")):
            p.start()
            self.addCleanup(p.stop)
        patcher = mock.patch.object(noc_web.urllib.request, "urlopen")
        self.urlopen = patcher.start()
        self.addCleanup(patcher.stop)

    def _config(self, **cfg):
        p = mock.patch.object(noc_web, "sms_config", cfg)
        p.start()
        self.addCleanup(p.stop)

    def _login(self):
        with self.client.session_transaction() as sess:
            sess.update(noc_web.session_for(noc_web.users.get("owner")))

    def test_alert_is_posted_to_the_topic(self):
        self._config(ntfy_url="https://ntfy.example/", ntfy_topic="my topic")
        noc_web.send_ntfy_alert("NOC: Käse OFFLINE", "body text", online=False)
        req = self.urlopen.call_args[0][0]
        self.assertEqual(req.full_url, "https://ntfy.example/my%20topic")
        self.assertEqual(req.data, b"body text")
        self.assertEqual(req.get_header("Priority"), "high")
        self.assertEqual(req.get_header("Title"), "NOC: K?se OFFLINE")   # headers must be ASCII

    def test_nothing_is_sent_without_a_topic(self):
        self._config(ntfy_topic="")
        noc_web.send_ntfy_alert("s", "b")
        self.urlopen.assert_not_called()

    def test_test_button_endpoint(self):
        self.assertEqual(self.client.post("/api/ntfy-test").status_code, 302)   # login needed
        self._login()
        self._config(ntfy_topic="")
        self.assertEqual(self.client.post("/api/ntfy-test").status_code, 400)
        self._config(ntfy_topic="topic")
        self.assertTrue(self.client.post("/api/ntfy-test").get_json()["ok"])
        self.urlopen.assert_called_once()


if __name__ == "__main__":
    unittest.main()
