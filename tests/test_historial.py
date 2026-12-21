import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aislado  # noqa: E402,F401  (sets up Sereno with a temporary data folder and config)
from sereno import acciones, traza  # noqa: E402
from sereno.asistente import herramientas, reglas  # noqa: E402

TODAY = time.mktime((2026, 12, 21, 12, 0, 0, 0, 0, -1))  # local noon


class Clock:
    def __init__(self, now=TODAY):
        self.now = now

    def __call__(self):
        return self.now


class PersistenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "ordenes.jsonl")
        self.clock = Clock()
        self.t = traza.Trace(clock=self.clock, path=self.path)

    def test_orders_survive_a_restart(self):
        oid = self.t.start("abre kick", "voice", heard=["abre kick", "abre quick"])
        self.t.add("decision", "local 1.2 s: abrir_web consulta=kick.com", who="local", seconds=1.2)
        self.t.finish("Abriendo kick.")
        self.t.ignored("ruido", "voice", ["ruido"], "no era para mí")
        reloaded = traza.Trace(clock=self.clock, path=self.path)
        orders = reloaded.snapshot()["orders"]
        self.assertEqual([o["text"] for o in orders], ["ruido", "abre kick"])
        old = orders[1]
        self.assertEqual((old["id"], old["state"], old["reply"], old["who"], old["heard"]),
                         (oid, "done", "Abriendo kick.", "local", ["abre kick", "abre quick"]))
        self.assertEqual(orders[0]["state"], "ignored")
        self.assertEqual(reloaded.next_id, oid + 2)  # after "abre kick" (oid) and "ruido" (oid + 1)

    def test_a_task_that_ends_later_is_saved_again(self):
        oid = self.t.start("reserva en el cine", "voice")
        self.t.begin_task(oid, "cine: reserva")
        self.t.finish("Sigo con ello.")
        self.t.end_task(oid, "pay", "Ha llegado al pago.")
        reloaded = traza.Trace(clock=self.clock, path=self.path)
        o = reloaded.snapshot()["orders"][0]
        self.assertEqual((o["state"], o["events"][-1]["kind"]), ("waiting", "end"))

    def test_notices_are_saved_and_shown(self):
        self.t.add("say", "Aviso: ha llegado correo")
        reloaded = traza.Trace(clock=self.clock, path=self.path)
        self.assertEqual(reloaded.snapshot()["orders"][0]["source"], "notice")

    def test_a_broken_file_or_line_is_skipped(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("no es json\n{\"id\": 1}\n")
        self.assertEqual(self.t.snapshot()["orders"], [])
        self.t.start("hola", "voice")
        self.t.finish("Hola.")
        with open(self.path, "a", encoding="utf-8") as f:
            f.write("basura\n")
        reloaded = traza.Trace(clock=self.clock, path=self.path)
        self.assertEqual([o["text"] for o in reloaded.snapshot()["orders"]], ["hola"])

    def test_history_for_the_voice(self):
        self.clock.now = TODAY - 86400
        self.t.start("pon Aitana ayer", "voice")
        self.t.finish("Poniendo Aitana.")
        self.clock.now = TODAY
        self.t.start("abre kick", "voice")
        self.t.finish("Abriendo kick.")
        self.t.add("say", "un aviso que no es una orden")
        self.assertEqual([o["text"] for o in self.t.recent(day="hoy")], ["abre kick"])
        self.assertEqual([o["text"] for o in self.t.recent(day="ayer")], ["pon Aitana ayer"])
        self.assertEqual([o["text"] for o in self.t.recent()], ["abre kick", "pon Aitana ayer"])
        self.assertEqual(self.t.recent(limit=1)[0]["state"], "done")


class HistoryOrderTest(unittest.TestCase):
    def setUp(self):
        clock = Clock()
        self.trace = traza.Trace(clock=clock)
        patch = mock.patch.object(traza, "TRACE", self.trace)
        patch.start()
        self.addCleanup(patch.stop)

    def test_rules_and_tool(self):
        self.assertEqual(reglas.quick("¿qué te pedí ayer?", {}), {"do": "history", "day": "ayer"})
        self.assertEqual(reglas.quick("¿qué órdenes he dado hoy?", {}), {"do": "history", "day": "hoy"})
        self.assertEqual(reglas.quick("¿qué te pedí?", {}), {"do": "history", "day": None})
        self.assertEqual(herramientas.to_intent("historial", {"que": "ayer"}, {}), {"do": "history", "day": "ayer"})
        self.assertEqual(herramientas.to_intent("historial", {}, {}), {"do": "history", "day": None})
        self.assertIn("historial", herramientas.SPOKEN_TOOLS)

    def test_the_action_reads_the_recent_orders(self):
        self.assertEqual(acciones.run({"do": "history"})["reply"], "No tengo órdenes guardadas.")
        self.trace.start("abre kick", "voice")
        self.trace.finish("Abriendo kick.")
        reply = acciones.run({"do": "history", "day": "hoy"})["reply"]
        self.assertIn("«abre kick»", reply)
        self.assertIn("hecha", reply)
        self.assertEqual(acciones.run({"do": "history", "day": "ayer"})["reply"], "No tengo órdenes guardadas de ayer.")


if __name__ == "__main__":
    unittest.main()
