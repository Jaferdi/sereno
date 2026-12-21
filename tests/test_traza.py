import json
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno import traza  # noqa: E402


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def make(**kw):
    lines = []
    clock = Clock()
    return traza.Trace(log=lines.append, clock=clock, **kw), lines, clock


class TraceTest(unittest.TestCase):
    def test_basic_order(self):
        t, _, _ = make()
        oid = t.start("abre kick", "voice", heard=["abre kick", "abre quick"])
        t.add("decision", "local 1.2 s: x", who="local", seconds=1.2)
        t.finish("Hecho.")
        o = t.snapshot()["orders"][0]
        self.assertEqual(o["id"], oid)
        self.assertEqual(o["who"], "local")
        self.assertEqual(o["state"], "done")
        self.assertEqual(o["reply"], "Hecho.")
        self.assertEqual(o["heard"], ["abre kick", "abre quick"])
        self.assertEqual(o["events"][0]["kind"], "decision")

    def test_since(self):
        t, _, _ = make()
        t.start("a", "panel")
        s = t.snapshot()
        r = t.snapshot(since=s["seq"])
        self.assertFalse(r["changed"])
        self.assertEqual(r["orders"], [])
        t.add("note", "algo")
        self.assertTrue(t.snapshot(since=s["seq"])["changed"])
        self.assertTrue(t.snapshot(since=9999)["changed"])

    def test_newest_first_and_keep(self):
        t, _, _ = make(keep=3)
        for i in range(5):
            t.start("o%d" % i, "panel")
            t.finish("ok")
        self.assertEqual([o["id"] for o in t.snapshot()["orders"]], [5, 4, 3])

    def test_events_limit(self):
        t, _, _ = make(events=5)
        t.start("a", "panel")
        for i in range(8):
            t.add("note", "n%d" % i)
        o = t.snapshot()["orders"][0]
        self.assertEqual(len(o["events"]), 5)
        self.assertEqual(o["dropped"], 3)
        self.assertEqual(o["events"][-1]["text"], "n7")

    def test_add_without_order(self):
        t, lines, _ = make()
        self.assertFalse(t.add("action", "web site=x"))
        self.assertEqual(t.snapshot()["orders"], [])
        self.assertEqual(lines, [])
        t.add("say", "Hola")
        o = t.snapshot()["orders"][0]
        self.assertEqual(o["source"], "notice")
        self.assertEqual(o["state"], "done")

    def test_threads(self):
        t, _, _ = make()
        oid = t.start("a", "voice")
        seen = {}

        def other():
            seen["cur"] = t.current()
            seen["lost"] = t.add("note", "x")
            with t.bind(oid):
                seen["bound"] = t.current()
                t.add("note", "dentro")

        th = threading.Thread(target=other)
        th.start()
        th.join()
        self.assertIsNone(seen["cur"])
        self.assertFalse(seen["lost"])
        self.assertEqual(seen["bound"], oid)
        self.assertEqual(t.current(), oid)
        self.assertEqual(t.snapshot()["orders"][0]["events"][0]["text"], "dentro")

    def test_bind_none(self):
        t, _, _ = make()
        with t.bind(None):
            self.assertIsNone(t.current())

    def test_tasks_states(self):
        for why, state in (("risk", "waiting"), ("stuck", "failed"), ("stopped", "stopped"), ("done", "done")):
            t, _, _ = make()
            oid = t.start("x", "voice")
            t.begin_task(oid, "x")
            t.finish("ok")
            self.assertEqual(t.snapshot()["orders"][0]["state"], "running")
            t.end_task(oid, why, "Voy a pulsar…")
            o = t.snapshot()["orders"][0]
            self.assertEqual(o["state"], state, why)
            self.assertEqual(o["tasks"], 0)
            self.assertEqual(o["events"][-1]["data"]["why"], why)

    def test_finish_states(self):
        t, _, _ = make()
        t.start("a", "panel")
        t.finish("?", confirm=True)
        t.start("b", "panel")
        t.finish("?", ok=False)
        t.start("c", "panel")
        t.add("error", "boom")
        t.finish("?")
        t.start("d", "voice")
        t.finish("", state="ignored")
        states = [o["state"] for o in reversed(t.snapshot()["orders"])]
        self.assertEqual(states, ["waiting", "failed", "failed", "ignored"])

    def test_times(self):
        t, _, _ = make()
        t.start("a", "voice")
        t.add("decision", "d", who="claude", seconds=1.0)
        t.finish("ok", times={"transcripcion": 0.84, "cerebro_y_accion": 3.0, "voz": 0.5})
        self.assertEqual(t.snapshot()["orders"][0]["times"],
                         {"transcripcion": 0.8, "cerebro": 1.0, "accion": 2.0, "voz": 0.5})
        t.start("b", "voice")
        t.finish("ok", times={"transcripcion": 0.84, "cerebro_y_accion": 3.0, "voz": 0.5})
        self.assertEqual(t.snapshot()["orders"][0]["times"],
                         {"transcripcion": 0.8, "cerebro_y_accion": 3.0, "voz": 0.5})

    def test_helpers(self):
        self.assertEqual(traza.args_text({"do": "web", "site": "kick.com/imantado", "say": "x", "history": [1],
                                          "hwnd": 5, "vacio": ""}), "web site=kick.com/imantado")
        self.assertEqual(traza.tools_text([{"herramienta": "abrir_web", "consulta": "kick.com/imantado"},
                                           {"herramienta": "en_pantalla", "texto": "dale a seguir"}]),
                         "abrir_web consulta=kick.com/imantado; en_pantalla texto=dale a seguir")
        s = traza.short("a" * 300)
        self.assertEqual(len(s), 200)
        self.assertTrue(s.endswith("…"))
        self.assertEqual(traza.short("a   b\n c"), "a b c")

    def test_log(self):
        t, lines, _ = make()
        oid = t.start("x", "voice")
        self.assertEqual(lines, [])
        t.add("action", "web site=k.com")
        t.add("screen", "pulsar botón «A»", step="step", site="k.com")
        t.begin_task(oid, "x")
        t.end_task(oid, "stuck", "Me he quedado…")
        t.finish("ok")
        self.assertIn("acción: web site=k.com", lines)
        self.assertIn("pantalla paso: pulsar botón «A» (k.com)", lines)
        self.assertIn("pantalla fin (stuck): Me he quedado…", lines)
        self.assertFalse([line for line in lines if line.startswith("orden (")])
        t.start("hola", "panel")
        t.finish("Qué tal")
        self.assertEqual(lines[-1], "orden (panel): hola | respuesta: Qué tal")

    def test_log_skips_empty_screen_text(self):
        t, lines, _ = make()
        t.start("x", "voice")
        t.add("screen", "", step="plan", steps=2)
        self.assertEqual(lines, [])
        self.assertEqual(len(t.snapshot()["orders"][0]["events"]), 1)

    def test_dedupe_say(self):
        t, _, _ = make()
        t.start("a", "voice")
        t.add("error", "No veo X")
        t.add("say", "No veo X")
        ev = t.snapshot()["orders"][0]["events"]
        self.assertEqual(len(ev), 1)
        self.assertIs(ev[0]["data"]["said"], True)

    def test_restart_marks_previous_failed(self):
        t, _, _ = make()
        t.start("a", "voice")
        t.start("b", "voice")
        orders = t.snapshot()["orders"]
        self.assertEqual(orders[1]["state"], "failed")
        self.assertEqual(orders[0]["state"], "running")

    def test_ignored_keeps_current(self):
        t, _, _ = make()
        oid = t.start("a", "voice")
        t.ignored("ruido", "voice", ["ruido"], "no era para mí")
        self.assertEqual(t.current(), oid)
        o = t.snapshot()["orders"][0]
        self.assertEqual(o["state"], "ignored")
        self.assertIn("no era para mí", json.dumps(o, ensure_ascii=False))

    def test_json(self):
        t, _, _ = make()
        oid = t.start("a", "voice", heard=("a", "b"))
        t.add("decision", "d", who="local", seconds=1.0)
        t.begin_task(oid, "a")
        t.finish("ok", times={"cerebro_y_accion": 2.0})
        json.dumps(t.snapshot())


if __name__ == "__main__":
    unittest.main()
