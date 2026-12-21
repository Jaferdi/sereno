import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import aislado  # noqa: E402,F401
from sereno import traza  # noqa: E402
from sereno.asistente import cerebro, ordenes  # noqa: E402

PRUEBA = {"do": "prueba", "say": "Vale.", "consulta": "x"}


class OrderTraceTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(traza, "TRACE", traza.Trace())
        self.t = patch.start()
        self.addCleanup(patch.stop)
        self.patches = [
            mock.patch.object(ordenes.reglas, "quick", lambda text, ctx: dict(PRUEBA)),
            mock.patch.object(ordenes, "assistant_context", lambda: {}),
            mock.patch.object(ordenes.acciones, "run", lambda intent: {"reply": intent["say"]}),
            mock.patch.object(ordenes.app, "BRAIN", None),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def orders(self):
        return self.t.snapshot()["orders"]

    def test_panel_order_is_traced_with_rules_as_decider(self):
        ordenes.ask("abre x")
        o = self.orders()[0]
        self.assertEqual((o["source"], o["text"], o["who"], o["state"], o["reply"]),
                         ("panel", "abre x", "reglas", "done", "Vale."))
        self.assertEqual([e["kind"] for e in o["events"]], ["decision"])
        self.assertTrue({"cerebro_y_accion", "cerebro"} & set(o["times"]))
        self.assertIsNone(self.t.current())

    def test_inside_an_order_no_second_one_is_created(self):
        self.t.start("y", "voice")
        ordenes.ask("abre x")
        self.assertEqual(len(self.orders()), 1)
        self.assertEqual(self.orders()[0]["source"], "voice")

    def test_expired_token(self):
        ordenes.ask("", token="nada")
        o = self.orders()[0]
        self.assertEqual(o["text"], "(confirmación desde el panel)")
        self.assertIn("error", [e["kind"] for e in o["events"]])
        self.assertEqual(o["state"], "failed")

    def test_exception_marks_failed_and_reraises(self):
        with mock.patch.object(ordenes, "assistant_context", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                ordenes.ask("abre x")
        self.assertEqual(self.orders()[0]["state"], "failed")
        self.assertIsNone(self.t.current())


class BrainTraceTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(traza, "TRACE", traza.Trace())
        self.t = patch.start()
        self.addCleanup(patch.stop)
        self.brain = cerebro.Brain("m", lambda i: "", lambda i: None, lambda: "", lambda *_: None, ".")
        out = {"respuesta": "", "acciones": [{"herramienta": "abrir_web", "consulta": "kick.com/imantado"}]}
        self.brain._think = lambda ctx, prompt: ({"structured_output": out}, "local")

    def test_decision_has_provider_and_tools(self):
        self.t.start("abre kick", "panel")
        self.brain.ask("abre kick", {}, "sit")
        o = self.t.snapshot()["orders"][0]
        first = o["events"][0]
        self.assertEqual(first["kind"], "decision")
        self.assertEqual(first["data"]["who"], "local")
        self.assertTrue(first["text"].startswith("local "))
        self.assertIn("abrir_web consulta=kick.com/imantado", first["text"])
        self.assertEqual(o["who"], "local")

    def test_without_an_order_nothing_is_traced(self):
        self.brain.ask("abre kick", {}, "sit")
        self.assertEqual(self.t.snapshot()["orders"], [])


if __name__ == "__main__":
    unittest.main()
