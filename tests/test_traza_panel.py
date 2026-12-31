import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aislado  # noqa: E402,F401
from sereno import app, traza  # noqa: E402
from sereno.panel import servidor  # noqa: E402

TOKEN = "token-de-prueba-traza"


class TrazaEndpointTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), servidor.Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        with app.CONFIG_LOCK:
            app.CONFIG["tokens"].append(TOKEN)
        self.trace = traza.Trace()
        patch = mock.patch.object(traza, "TRACE", self.trace)
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        with app.CONFIG_LOCK:
            app.CONFIG["tokens"].remove(TOKEN)

    def get(self, query="", cookie=True):
        headers = {"Host": "127.0.0.1:%d" % self.port}
        if cookie:
            headers["Cookie"] = "pt=" + TOKEN
        request = urllib.request.Request("http://127.0.0.1:%d/api/traza%s" % (self.port, query), headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=5) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def test_without_cookie_it_asks_to_log_in(self):
        self.assertEqual(self.get(cookie=False)[0], 401)

    def test_returns_the_orders(self):
        self.trace.start("abre kick", "panel")
        status, body = self.get()
        self.assertEqual(status, 200)
        self.assertTrue(body["changed"])
        self.assertEqual(body["orders"][0]["text"], "abre kick")

    def test_since_the_current_seq_nothing_changed(self):
        self.trace.start("abre kick", "panel")
        seq = self.get()[1]["seq"]
        status, body = self.get("?since=%d" % seq)
        self.assertEqual((status, body["changed"], body["orders"]), (200, False, []))

    def test_a_bad_since_counts_as_zero(self):
        self.trace.start("abre kick", "panel")
        status, body = self.get("?since=abc")
        self.assertEqual((status, body["changed"]), (200, True))


if __name__ == "__main__":
    unittest.main()
