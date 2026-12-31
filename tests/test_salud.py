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
from sereno import app, salud  # noqa: E402
from sereno.panel import servidor  # noqa: E402


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class HealthTest(unittest.TestCase):
    def test_a_failure_is_listed_and_cleared_when_the_service_answers(self):
        h = salud.Health(clock=Clock())
        h.fail("mail", "Gmail no me deja entrar")
        snap = h.snapshot()
        self.assertEqual(len(snap), 1)
        self.assertEqual((snap[0]["source"], snap[0]["name"], snap[0]["fails"]), ("mail", "el correo", 1))
        h.ok("mail")
        self.assertEqual(h.snapshot(), [])
        self.assertEqual(h.fail("mail", "otra vez"), 1)  # the count restarts after recovering

    def test_notifies_only_once_when_the_failure_repeats(self):
        said = []
        h = salud.Health(notify=lambda source, text: said.append(text))
        h.fail("games", "boom")
        self.assertEqual(said, [])
        h.fail("games", "boom")
        h.fail("games", "boom")
        h.fail("games", "boom")
        self.assertEqual(len(said), 1)
        self.assertIn("la vigilancia de juegos", said[0])

    def test_counts_how_long_it_has_been_down(self):
        clock = Clock()
        h = salud.Health(clock=clock)
        h.fail("mail", "x")
        clock.now += 125
        self.assertEqual(h.snapshot()[0]["down_for"], 125)

    def test_a_broken_notify_does_not_break_the_watcher(self):
        def boom(source, text):
            raise RuntimeError("voz rota")
        h = salud.Health(notify=boom)
        h.fail("mail", "x")
        self.assertEqual(h.fail("mail", "x"), 2)


class StateEndpointTest(unittest.TestCase):
    TOKEN = "token-de-prueba-salud"

    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), servidor.Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        with app.CONFIG_LOCK:
            app.CONFIG["tokens"].append(self.TOKEN)
        self.health = salud.Health()
        for patch in (mock.patch.object(salud, "SALUD", self.health),
                      mock.patch.object(app, "STATS", mock.Mock(snapshot=lambda: {"cpu": 1.0}))):
            patch.start()
            self.addCleanup(patch.stop)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        with app.CONFIG_LOCK:
            app.CONFIG["tokens"].remove(self.TOKEN)

    def get(self, path, cookie=True):
        headers = {"Host": "127.0.0.1:%d" % self.port}
        if cookie:
            headers["Cookie"] = "pt=" + self.TOKEN
        request = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=5) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def test_state_includes_the_failing_services(self):
        self.health.fail("mail", "Gmail no contesta")
        status, body = self.get("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(body["salud"][0]["source"], "mail")
        self.health.ok("mail")
        self.assertEqual(self.get("/api/state")[1]["salud"], [])

    def test_state_needs_the_cookie(self):
        self.assertEqual(self.get("/api/state", cookie=False)[0], 401)


if __name__ == "__main__":
    unittest.main()
