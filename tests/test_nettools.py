import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_web


class TestNetworkTools(unittest.TestCase):
    def setUp(self):
        noc_web.app.config["TESTING"] = True
        self.client = noc_web.app.test_client()
        with self.client.session_transaction() as sess:
            sess.update(noc_web.session_for(noc_web.users.get("owner")))

    def _post(self, tool, host):
        return self.client.post(f"/api/{tool}", json={"host": host})

    def test_login_is_required(self):
        anonymous = noc_web.app.test_client()
        for tool in ("traceroute", "nslookup"):
            self.assertEqual(anonymous.post(f"/api/{tool}", json={"host": "192.0.2.1"}).status_code, 302)

    def test_bad_hosts_never_reach_a_command(self):
        with mock.patch("subprocess.run") as run:
            for tool in ("traceroute", "nslookup"):
                for host in ("", "-debug", "--help", "a b", "x;reboot", "$(id)"):
                    self.assertEqual(self._post(tool, host).status_code, 400, (tool, host))
        run.assert_not_called()

    def test_traceroute_output_and_port_is_stripped(self):
        done = subprocess.CompletedProcess([], 0, stdout="1  192.0.2.1\n", stderr="")
        with mock.patch("subprocess.run", return_value=done) as run:
            data = self._post("traceroute", "192.0.2.1:8006").get_json()
        self.assertEqual(data, {"host": "192.0.2.1", "output": "1  192.0.2.1\n"})
        self.assertEqual(run.call_args[0][0][-1], "192.0.2.1")

    def test_traceroute_missing_or_slow(self):
        for exc, text in ((FileNotFoundError(), "not installed"),
                          (subprocess.TimeoutExpired("traceroute", 60), "timed out")):
            with mock.patch("subprocess.run", side_effect=exc):
                self.assertIn(text, self._post("traceroute", "192.0.2.1").get_json()["output"])

    def test_nslookup_falls_back_to_python(self):
        with mock.patch("subprocess.run", side_effect=FileNotFoundError()), \
                mock.patch.object(noc_web.socket, "getaddrinfo",
                                  return_value=[(None, None, None, None, ("192.0.2.7", 0))]), \
                mock.patch.object(noc_web.socket, "getfqdn", return_value="box.example"), \
                mock.patch.object(noc_web.socket, "gethostbyaddr", return_value=("box.example", [], [])):
            output = self._post("nslookup", "box.example").get_json()["output"]
        self.assertIn("192.0.2.7", output)
        self.assertIn("box.example", output)


if __name__ == "__main__":
    unittest.main()
