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
from sereno import app, config, traza  # noqa: E402
from sereno.panel import servidor  # noqa: E402
from unittest import mock  # noqa: E402


class LoginLimitTest(unittest.TestCase):
    def setUp(self):
        self.before_tokens = list(app.CONFIG.get("tokens", []))
        app.CONFIG["pin"] = "246810"
        servidor.FAILED.clear()
        self.addCleanup(servidor.FAILED.clear)
        self.addCleanup(self.restore_tokens)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), servidor.Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def restore_tokens(self):
        with app.CONFIG_LOCK:
            app.CONFIG["tokens"] = self.before_tokens

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def request(self, method, path, form=None, cookie=None):
        body = urllib.parse.urlencode(form).encode() if form is not None else None
        headers = {"X-Panel": "1", "Content-Type": "application/x-www-form-urlencoded"}
        if cookie:
            headers["Cookie"] = "pt=" + cookie
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=body, headers=headers,
                                     method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read(), r.headers.get("Set-Cookie") or ""
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers.get("Set-Cookie") or ""

    def login(self, pin):
        return self.request("POST", "/api/login", {"pin": pin})

    def test_five_wrong_pins_block_this_device_for_a_minute(self):
        for _ in range(5):
            self.assertEqual(self.login("000000")[0], 401)
        self.assertEqual(self.login("246810")[0], 429)

    def test_a_blocked_device_does_not_block_this_one(self):
        servidor.FAILED["192.168.1.99"] = {"count": 0, "until": time.time() + 60}
        self.assertEqual(self.login("246810")[0], 200)

    def test_unrelated_devices_are_forgotten(self):
        for i in range(60):
            servidor.FAILED["10.0.0.%d" % i] = {"count": 1, "until": 0.0}
        self.assertEqual(self.login("000000")[0], 401)
        self.assertLessEqual(len(servidor.FAILED), 51)

    def test_login_creates_a_session_that_expires(self):
        status, _, set_cookie = self.login("246810")
        self.assertEqual(status, 200)
        self.assertIn("Max-Age=%d" % (config.SESSION_DAYS * 86400), set_cookie)
        token = set_cookie.split(";")[0].split("=", 1)[1]
        entry = next(t for t in app.CONFIG["tokens"] if isinstance(t, dict) and t["id"] == token)
        self.assertGreater(entry["until"], time.time())
        self.assertEqual(self.request("GET", "/api/settings", cookie=token)[0], 200)

    def test_expired_sessions_are_refused(self):
        now = time.time()
        with app.CONFIG_LOCK:
            app.CONFIG["tokens"] = [{"id": "viejo", "at": 0, "until": now - 10},
                                    {"id": "nuevo", "at": now, "until": now + 100}]
        self.assertEqual(self.request("GET", "/api/settings", cookie="viejo")[0], 401)
        self.assertEqual(self.request("GET", "/api/settings", cookie="nuevo")[0], 200)

    def test_logout_ends_only_this_session(self):
        now = time.time()
        with app.CONFIG_LOCK:
            app.CONFIG["tokens"] = [{"id": "aqui", "at": now, "until": now + 100},
                                    {"id": "otro", "at": now, "until": now + 100}]
        status, _, set_cookie = self.request("POST", "/api/logout", {}, cookie="aqui")
        self.assertEqual(status, 200)
        self.assertIn("Max-Age=0", set_cookie)
        self.assertEqual(self.request("GET", "/api/settings", cookie="aqui")[0], 401)
        self.assertEqual(self.request("GET", "/api/settings", cookie="otro")[0], 200)

    def test_logout_everywhere_ends_all_sessions(self):
        now = time.time()
        with app.CONFIG_LOCK:
            app.CONFIG["tokens"] = [{"id": "aqui", "at": now, "until": now + 100},
                                    {"id": "otro", "at": now, "until": now + 100}]
        self.assertEqual(self.request("POST", "/api/logout", {"all": "1"}, cookie="aqui")[0], 200)
        with app.CONFIG_LOCK:
            self.assertEqual(app.CONFIG["tokens"], [])

    def test_diagnostic_zip_has_no_secrets(self):
        now = time.time()
        with app.CONFIG_LOCK:
            app.CONFIG["tokens"] = [{"id": "mio", "at": now, "until": now + 100}]
        trace = traza.Trace()
        trace.start("hola", "panel")
        trace.add("say", "Hola.")
        with mock.patch.object(traza, "TRACE", trace), \
                mock.patch("sereno.diagnostico.llm.loaded_models", return_value={"modelo": ["1"]}):
            status, body, _ = self.request("GET", "/api/diag", cookie="mio")
        self.assertEqual(status, 200)
        import io
        import zipfile
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            names = z.namelist()
            self.assertIn("estado.json", names)
            self.assertIn("config.json", names)
            cfg = json.loads(z.read("config.json"))
            self.assertEqual((cfg["pin"], cfg["tokens"]), ("(borrado)", "(borrados)"))
            estado = json.loads(z.read("estado.json"))
            self.assertIn("ajustes", estado)


if __name__ == "__main__":
    unittest.main()
