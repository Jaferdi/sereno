import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aislado  # noqa: E402,F401
from sereno import traza  # noqa: E402
from sereno.asistente import ordenes  # noqa: E402
from sereno.voz import puente  # noqa: E402


class VoiceTraceTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(traza, "TRACE", traza.Trace())
        self.t = patch.start()
        self.addCleanup(patch.stop)
        self.voice = puente.Voice()
        self.voice._log = lambda line: None
        self.voice.say = lambda text: {}
        self.voice._beep = lambda name: None
        self.woke = True
        self.voice.listener = type("L", (), {"listen_now": lambda s, *a, **k: None, "woke": True})()
        self.voice.conv_until = time.time() + 30
        self.old_ask = ordenes.ask
        self.result = {"reply": "Abriendo kick.", "ok": True}
        ordenes.ask = lambda text, **kw: self.result
        self.addCleanup(setattr, ordenes, "ask", self.old_ask)

    def order(self):
        return self.t.snapshot()["orders"][0]

    def test_a_voice_order_is_recorded_with_what_was_heard_and_the_times(self):
        self.voice._command(["abre kick", "abre quick"])
        o = self.order()
        self.assertEqual((o["source"], o["text"], o["reply"], o["state"]), ("voice", "abre kick", "Abriendo kick.", "done"))
        self.assertEqual(o["heard"], ["abre kick", "abre quick"])
        for key in ("transcripcion", "voz", "cerebro_y_accion"):
            self.assertIn(key, o["times"])
        self.assertIsNone(self.t.current())

    def test_an_exception_in_the_brain_marks_the_order_failed(self):
        def boom(text, **kw):
            raise RuntimeError("roto")
        ordenes.ask = boom
        self.voice._command(["abre kick"])
        o = self.order()
        self.assertEqual(o["state"], "failed")
        self.assertIn("error", [e["kind"] for e in o["events"]])

    def test_a_follow_up_in_another_language_is_ignored(self):
        self.voice.listener.woke = False
        self.voice._command(["привет"])
        o = self.order()
        self.assertEqual(o["state"], "ignored")
        self.assertEqual(o["events"][0]["kind"], "note")

    def test_chat_in_the_navigation_window_is_ignored(self):
        self.voice.listener.woke = False
        self.voice.nav_turn = True
        self.voice._command(["madre mía chico"])
        self.assertEqual(self.order()["state"], "ignored")

    def test_waking_up_without_understanding_is_ignored(self):
        self.voice._idle(False)
        o = self.order()
        self.assertEqual(o["state"], "ignored")
        self.assertIn("no entendí nada", o["events"][0]["text"])

    def test_an_announcement_is_a_loose_notice_or_joins_the_bound_order(self):
        self.voice.announce("La partida ha terminado.")
        self.assertEqual(self.order()["source"], "notice")
        oid = self.t.start("abre kick", "panel")
        self.t.start("otra", "panel")
        with self.t.bind(oid):
            self.voice.announce("Listo.")
        o = next(x for x in self.t.snapshot()["orders"] if x["id"] == oid)
        self.assertIn("say", [e["kind"] for e in o["events"]])


if __name__ == "__main__":
    unittest.main()
