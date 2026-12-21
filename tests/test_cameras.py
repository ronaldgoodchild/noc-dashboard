import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web")))

import noc_web


class TestCameras(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for p in (mock.patch.object(noc_web, "CAMERAS_FILE", os.path.join(self.tmp.name, "noc_cameras.json")),
                  mock.patch.object(noc_web, "log_event")):
            p.start()
            self.addCleanup(p.stop)
        self.client = noc_web.app.test_client()
        with self.client.session_transaction() as sess:
            sess.update(noc_web.session_for(noc_web.users.get("owner")))

    def _save(self, *cams):
        return self.client.post("/api/cameras", json={"cameras": list(cams)})

    def test_login_is_required(self):
        self.assertEqual(noc_web.app.test_client().get("/api/cameras").status_code, 302)

    def test_save_and_load(self):
        self.assertEqual(self.client.get("/api/cameras").get_json(), {"cameras": []})
        saved = self._save({"name": " Porch ", "url": "https://cams.example/grid", "type": "link"},
                           {"name": ""}, "junk").get_json()["cameras"]
        self.assertEqual(len(saved), 1)      # nameless and malformed rows are dropped
        self.assertEqual((saved[0]["name"], saved[0]["group"], saved[0]["type"]), ("Porch", "Cameras", "link"))
        self.assertTrue(saved[0]["id"])
        self.assertEqual(self.client.get("/api/cameras").get_json()["cameras"], saved)

    def test_unsafe_values_are_refused(self):
        for field in ("url", "snapshot"):
            resp = self._save({"name": "x", field: "javascript:alert(1)"})
            self.assertEqual(resp.status_code, 400, field)
        cam = self._save({"name": "x", "id": "a');alert(1)//", "type": "<b>"}).get_json()["cameras"][0]
        self.assertRegex(cam["id"], r"^[0-9a-f]{8}$")
        self.assertEqual(cam["type"], "iframe")

    def test_list_is_required(self):
        self.assertEqual(self.client.post("/api/cameras", json={"cameras": "nope"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
