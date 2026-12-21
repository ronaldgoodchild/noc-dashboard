"""Web page, certificate and check-in monitoring, the status page, the CSV files and the extra alert channels.

Pages are served by a small server on this PC; messages are always mocked."""
import csv
import datetime
import io
import json
import os
import ssl
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_checks
import noc_web

IP = "192.0.2.1"


class _Page(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/slow":
            time.sleep(1.5)
        self.send_response(302 if self.path == "/moved" else 503 if self.path == "/broken" else 200)
        if self.path == "/moved":
            self.send_header("Location", "/")
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write("<h1>Willkommen Käse</h1>".encode())

    def log_message(self, *args):
        pass


def _serve(case, cert=None):
    server = HTTPServer(("127.0.0.1", 0), _Page)
    server.handle_error = lambda *args: None        # a checker that gave up waiting is expected
    if cert:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert)
        server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    case.addCleanup(server.server_close)
    case.addCleanup(server.shutdown)
    return f"http{'s' if cert else ''}://127.0.0.1:{server.server_port}"


def _certificate(days):
    """A self-signed certificate that ends in so many days, as (key and certificate in PEM, certificate in DER)."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "nas.example")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=400))
            .not_valid_after(now + datetime.timedelta(days=days, hours=1)).sign(key, hashes.SHA256()))
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()) + cert.public_bytes(serialization.Encoding.PEM)
    return pem, cert.public_bytes(serialization.Encoding.DER)


class TestPages(unittest.TestCase):
    def test_answers_words_and_codes(self):
        base = _serve(self)
        for path, text, status, good, reason in (
                ("/", "", 0, True, ""), ("/moved", "", 0, True, ""),
                ("/", "willkommen käse", 0, True, ""), ("/", "Login", 0, False, '"Login" is not on the page'),
                ("/broken", "", 0, False, "the page answered 503"), ("/broken", "", 503, True, ""),
                ("/", "", 204, False, "the page answered 200 instead of 204")):
            online, ms, why = noc_checks.check_url(base + path, text, status)
            self.assertEqual((online, why), (good, reason), path)
            self.assertGreater(ms, 0)

    def test_no_answer(self):
        base = _serve(self)
        self.assertEqual(noc_checks.check_url(base + "/slow", timeout=0.3), (False, 0, "no answer in time"))
        online, _, why = noc_checks.check_url("http://127.0.0.1:1/", timeout=3)
        self.assertFalse(online)
        self.assertIn("no answer", why)

    def test_certificates_also_self_signed_and_expired(self):
        for days in (30, 0, -5, 365 * 40):                   # after 2049 the date is written differently
            pem, der = _certificate(days)
            self.assertEqual(int((noc_checks.cert_expiry(der) - time.time()) // 86400), days)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "c.pem")
            with open(path, "wb") as f:
                f.write(_certificate(9)[0])
            url = _serve(self, path)
        self.assertEqual(noc_checks.check_url(url)[0], True)
        self.assertEqual(noc_checks.cert_days(url), 9)
        self.assertIsNone(noc_checks.cert_days("http://127.0.0.1/"))


class TestCleanNode(unittest.TestCase):
    def test_fills_in_an_address_and_token(self):
        node = {"name": "Nightly Backup!", "ip": "", "check": {"type": "checkin", "minutes": "90"}}
        self.assertIsNone(noc_checks.clean_node(node, [{"ip": "job-nightly-backup"}]))
        self.assertEqual((node["ip"], node["check"]["minutes"]), ("job-nightly-backup-2", 90))
        token = node["check"]["token"]
        self.assertGreater(len(token), 16)
        noc_checks.clean_node(node)
        self.assertEqual(node["check"]["token"], token)       # editing keeps the address of the job

        page = {"name": "Shop", "check": {"type": "url", "url": " https://shop.example:8443/cart?x=1 ", "status": ""}}
        self.assertIsNone(noc_checks.clean_node(page))
        self.assertEqual((page["ip"], page["check"]["status"]), ("shop.example", 0))
        page["ip"] = ""
        noc_checks.clean_node(page, [{"ip": "shop.example"}])
        self.assertEqual(page["ip"], "shop.example:8443/cart")

    def test_refuses_what_cannot_work(self):
        for check in ({"type": "url", "url": "shop.example"}, {"type": "url", "url": "file:///etc/passwd"},
                      {"type": "url", "url": "http://a:b/"}, {"type": "url", "url": "http://a/", "status": "ok"},
                      {"type": "checkin", "minutes": 0}, {"type": "checkin"}):
            self.assertTrue(noc_checks.clean_node({"name": "x", "check": check}), check)

    def test_a_normal_server_has_no_check(self):
        for check in (None, "", {}, {"type": "junk"}):
            node = {"ip": IP, "check": check}
            self.assertIsNone(noc_checks.clean_node(node))
            self.assertEqual(node, {"ip": IP})


class _Noc(unittest.TestCase):
    """The web app with its state replaced, and no message or log leaving it."""
    nodes = []

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        noc_web.app.config["TESTING"] = True
        self.client = noc_web.app.test_client()
        values = {"nodes": json.loads(json.dumps(self.nodes)), "sms_config": {"alert_offline": True, "alert_online": True},
                  "maintenance_ips": set(), "down_alerted": set(), "saved_history": None, "_cfg": {},
                  "HISTORY_FILE": os.path.join(self.tmp.name, "h.db")}
        values.update({name: {} for name in ("node_statuses", "prev_statuses", "ping_history", "uptime_data", "down_since",
                                             "checkins", "level_alerted", "busy_since", "service_info", "sms_cooldowns")})
        for p in [mock.patch.object(noc_web, name, value) for name, value in values.items()] + [
                mock.patch.object(noc_web, name) for name in
                ("log_event", "save_config", "_write_status_json", "fetch_all_service_stats")]:
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(noc_web, "send_alert")
        self.send = p.start()
        self.addCleanup(p.stop)
        noc_web._start_history()

    def _login(self):
        with self.client.session_transaction() as session:
            session.update(noc_web.session_for(noc_web.users.get("owner")))

    def _sent(self):
        sent = [c.args for c in self.send.call_args_list]
        self.send.reset_mock()
        return sent


class TestFailuresInARow(_Noc):
    nodes = [{"name": "Box", "ip": IP, "connections": [{"type": "HTTP", "port": 80}]}]

    def _scan(self, *answers):
        for up in answers:
            with mock.patch.object(noc_web, "check_port", return_value=(up, 5 if up else 0)):
                noc_web.do_scan()
        return [subject for subject, _ in self._sent()]

    def test_one_lost_check_sends_nothing(self):
        self.assertEqual(self._scan(True, False, True, False, True), [])
        self.assertEqual(self._scan(False, False), ["NOC: Box OFFLINE"])
        self.assertEqual(self._scan(False, False), [])
        self.assertEqual(self._scan(True), ["NOC: Box ONLINE"])

    def test_the_number_can_be_changed(self):
        noc_web._cfg["alert_after_fails"] = 1
        self.assertEqual(self._scan(True, False), ["NOC: Box OFFLINE"])
        noc_web.sms_cooldowns.clear()
        noc_web._cfg["alert_after_fails"] = 4
        self.assertEqual(self._scan(True), ["NOC: Box ONLINE"])
        self.assertEqual(self._scan(False, False, False), [])
        self.assertEqual(self._scan(False), ["NOC: Box OFFLINE"])

    def test_down_before_the_noc_started_is_not_news(self):
        self.assertEqual(self._scan(False, False, False), [])
        self.assertEqual(self._scan(True), ["NOC: Box ONLINE"])

    def test_still_down_when_maintenance_ends(self):
        self._scan(True)
        noc_web.maintenance_ips.add(IP)
        self.assertEqual(self._scan(False, False, False), [])
        noc_web.maintenance_ips.clear()
        self.assertEqual(self._scan(False), ["NOC: Box OFFLINE"])


class TestJobs(_Noc):
    nodes = [{"name": "Backup", "ip": "job-backup", "check": {"type": "checkin", "minutes": 60, "token": "tok"}}]

    def setUp(self):
        super().setUp()
        self.now = 1_800_000_000.0
        p = mock.patch.object(noc_web.time, "time", lambda: self.now)
        p.start()
        self.addCleanup(p.stop)

    def _scan(self, minutes=0):
        self.now += minutes * 60
        noc_web.do_scan()
        return noc_web.node_statuses["job-backup"]

    def test_a_new_job_gets_its_full_time(self):
        self.assertTrue(self._scan()["online"])
        self.assertTrue(self._scan(59)["online"])
        self.assertEqual(self._scan(2)["reason"], "it never checked in")

    def test_silence_is_an_outage_and_a_check_in_ends_it(self):
        self._scan()
        self.assertEqual(self.client.get("/checkin/wrong").status_code, 404)
        self.assertEqual(self.client.post("/checkin/tok").data, b"OK\n")      # no login needed
        self.assertTrue(self._scan(50)["online"])
        self.assertIn("no check-in since", self._scan(11)["reason"])
        self._scan(1)
        (subject, body), = self._sent()
        self.assertEqual(subject, "NOC: Backup OFFLINE")
        self.assertIn("no check-in since", body)
        self.client.get("/checkin/tok")
        self._scan()
        (subject, body), = self._sent()
        self.assertEqual(subject, "NOC: Backup ONLINE")
        self.assertNotIn("None", body)
        self.assertEqual(noc_web.ping_history, {})                              # there is no response time

    def test_check_ins_survive_a_restart(self):
        self.client.get("/checkin/tok")
        noc_web.checkins.clear()
        noc_web._start_history()
        self.assertEqual(noc_web.checkins, {"tok": [self.now, True]})

    def test_the_api_shows_and_keeps_the_check(self):
        self._login()
        self._scan()
        node = self.client.get("/api/status").get_json()["nodes"][0]
        self.assertEqual((node["ms"], node["check"]["token"]), (None, "tok"))
        self.assertIn("Waiting", node["check_note"])
        bad = {"name": "Page", "check": {"type": "url", "url": "nonsense"}}
        self.assertEqual(self.client.post("/api/nodes", json=bad).status_code, 400)
        self.assertEqual(self.client.put("/api/nodes", json={"index": 0, "node": bad}).status_code, 400)
        self.assertEqual(len(noc_web.nodes), 1)
        self.assertEqual(self.client.get("/report").status_code, 200)
        self.assertEqual(self.client.get("/report/job-backup").status_code, 200)
        self.assertEqual(self.client.get("/api/overview").status_code, 200)


class TestPageScan(_Noc):
    nodes = [{"name": "Shop", "ip": "shop.example", "check": {"type": "url", "url": "https://shop.example/", "text": "Cart"}}]

    def _scan(self, answer=(True, 20, ""), days=60):
        with mock.patch.object(noc_checks, "check_url", return_value=answer) as check, \
                mock.patch.object(noc_checks, "cert_days", return_value=days), \
                mock.patch.object(noc_web, "check_port") as port:
            noc_web.do_scan()
            noc_web.check_level_alerts()
        port.assert_not_called()
        self.assertEqual(check.call_args.args[:3], ("https://shop.example/", "Cart", 0))
        return self._sent()

    def test_reason_is_in_the_message_and_the_list(self):
        self._scan()
        self._scan((False, 20, '"Cart" is not on the page'))
        (_, body), = self._scan((False, 20, '"Cart" is not on the page'))
        self.assertTrue(body.endswith(': "Cart" is not on the page'), body)
        self.assertEqual(noc_web._current_problems()[0]["reason"], '"Cart" is not on the page')

    def test_certificate_is_reported_once_and_when_it_is_renewed(self):
        self.assertEqual(self._scan(days=15), [])
        self.assertEqual(self._scan(days=14), [("NOC: certificate ends soon", "Shop: the certificate ends in 14 days")])
        self.assertEqual(self._scan(days=1), [])
        self.assertEqual(noc_web._current_problems()[0]["days"], 1)
        self.assertEqual(self._scan(days=89), [("NOC: back to normal", "Shop: the certificate is good for 89 days again")])
        noc_web._cfg["cert_alert_days"] = 0
        self.assertEqual(self._scan(days=-1), [])
        self.assertEqual(noc_web._current_problems(), [])

    def test_a_page_that_hangs_counts_as_down(self):
        done = threading.Event()
        self.addCleanup(done.set)
        clock = iter([0] + [100] * 50)
        with mock.patch.object(noc_web, "_check_node", side_effect=lambda node: done.wait(10)), \
                mock.patch.object(noc_web.time, "monotonic", lambda: next(clock)):
            noc_web.do_scan()
        self.assertEqual(noc_web.node_statuses["shop.example"]["reason"], "no answer in time")


class TestStatusPageAndCsv(_Noc):
    nodes = [{"name": "Web <b>shop</b>", "ip": IP, "group": "=cmd()", "public_status": True},
             {"name": "Secret NAS", "ip": "192.0.2.2"}]

    def _scan(self, up):
        with mock.patch.object(noc_web, "check_port", return_value=(up, 5)), \
                mock.patch.object(noc_web, "ping_host", return_value=(up, 5)):
            noc_web.do_scan()
        noc_web._record_history()

    def test_status_page_shows_only_what_was_ticked_and_no_address(self):
        self._scan(True)
        page = self.client.get("/status").get_data(as_text=True)                # no login
        self.assertIn("Web &lt;b&gt;shop", page)
        self.assertIn("Everything is working", page)
        self.assertIn('title="100.0%"', page)
        for private in ("Secret NAS", "192.0.2"):
            self.assertNotIn(private, page)
        self._scan(False)
        self.assertIn("1 of 1 is down", self.client.get("/status").get_data(as_text=True))

    def test_status_page_does_not_exist_until_something_is_ticked(self):
        noc_web.nodes[0]["public_status"] = False
        self.assertEqual(self.client.get("/status").status_code, 404)

    def test_csv_files(self):
        self.assertEqual(self.client.get("/export/servers.csv").status_code, 302)
        self.assertEqual(self.client.get("/export/outages.csv").status_code, 302)
        self._login()
        self._scan(True)
        self._scan(False)

        def table(name):
            return list(csv.DictReader(io.StringIO(self.client.get(f"/export/{name}.csv").data.decode("utf-8-sig"))))

        server = table("servers")[0]
        self.assertEqual((server["Server"], server["Status"], server["Uptime % (30 days)"]), ("Web <b>shop</b>", "OFFLINE", "50.0"))
        self.assertEqual(server["Group"], "'=cmd()")                            # not run as a formula
        self.assertEqual([(o["Address"], o["Still down"]) for o in table("outages")], [(IP, "yes"), ("192.0.2.2", "yes")])


class TestPushChannels(unittest.TestCase):
    def setUp(self):
        noc_web.app.config["TESTING"] = True
        self.client = noc_web.app.test_client()
        with self.client.session_transaction() as session:
            session.update(noc_web.session_for(noc_web.users.get("owner")))
        self.config = {}
        for p in (mock.patch.object(noc_web, "log_event"), mock.patch.object(noc_web, "sms_config", self.config)):
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(noc_web.urllib.request, "urlopen")
        self.urlopen = p.start()
        self.addCleanup(p.stop)

    def test_every_channel_gets_the_message(self):
        self.config.update(telegram_token="1:AB/c", telegram_chat="42", pushover_user="u", pushover_token="t",
                           custom_webhook="https://hook.example/x")
        self.assertEqual(noc_web._post_push("Box & Co OFFLINE", "line", False),
                         {"Telegram": "", "Pushover": "", "Webhook": ""})
        telegram, pushover, hook = (c.args[0] for c in self.urlopen.call_args_list)
        self.assertEqual(telegram.full_url, "https://api.telegram.org/bot1:AB%2Fc/sendMessage")
        self.assertIn(b"chat_id=42", telegram.data)
        self.assertIn(b"title=Box+%26+Co+OFFLINE", pushover.data)
        self.assertIn(b"priority=1", pushover.data)
        sent = json.loads(hook.data)
        self.assertEqual((sent["title"], sent["message"], sent["ok"]), ("Box & Co OFFLINE", "line", False))

    def test_half_filled_in_sends_nothing(self):
        self.config.update(telegram_token="1:AB", pushover_user="u")
        self.assertEqual(noc_web._post_push("s", "b"), {})
        self.assertEqual(self.client.post("/api/push-test").status_code, 400)
        self.urlopen.assert_not_called()

    def test_button_reports_what_was_refused(self):
        self.config.update(telegram_token="1:SECRET", telegram_chat="42")
        self.assertTrue(self.client.post("/api/push-test").get_json()["ok"])
        self.urlopen.side_effect = urllib.error.HTTPError("https://x/bot1:SECRET/", 401, "Unauthorized", {}, None)
        answer = self.client.post("/api/push-test")
        self.assertEqual(answer.status_code, 502)
        self.assertIn("Telegram: HTTP Error 401", answer.get_json()["error"])
        self.assertNotIn("SECRET", answer.get_data(as_text=True) + str(noc_web.log_event.call_args_list))


if __name__ == "__main__":
    unittest.main()
