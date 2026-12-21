import json
import os
import sys
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aislado  # noqa: E402,F401  (sets up Sereno with a temporary data folder and config)
from sereno import app  # noqa: E402
from sereno.panel import servidor  # noqa: E402


class LoginLimitTest(unittest.TestCase):
    def setUp(self):
        app.CONFIG["pin"] = "246810"
        servidor.FAILED.clear()
        self.addCleanup(servidor.FAILED.clear)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), servidor.Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def login(self, pin):
        body = urllib.parse.urlencode({"pin": pin}).encode()
        request = urllib.request.Request("http://127.0.0.1:%d/api/login" % self.port, data=body,
                                         headers={"X-Panel": "1", "Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(request, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_five_wrong_pins_block_this_device_for_a_minute(self):
        for _ in range(5):
            self.assertEqual(self.login("000000"), 401)
        self.assertEqual(self.login("246810"), 429)

    def test_a_blocked_device_does_not_block_this_one(self):
        servidor.FAILED["192.168.1.99"] = {"count": 0, "until": time.time() + 60}
        self.assertEqual(self.login("246810"), 200)

    def test_unrelated_devices_are_forgotten(self):
        for i in range(60):
            servidor.FAILED["10.0.0.%d" % i] = {"count": 1, "until": 0.0}
        self.assertEqual(self.login("000000"), 401)
        self.assertLessEqual(len(servidor.FAILED), 51)


if __name__ == "__main__":
    unittest.main()
