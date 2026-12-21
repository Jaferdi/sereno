import datetime
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aislado  # noqa: E402,F401  (sets up Sereno with a temporary data folder and config)
from sereno import acciones, app  # noqa: E402
from sereno.asistente import herramientas, reglas  # noqa: E402
from sereno.servicios import rutinas  # noqa: E402

MONDAY = datetime.datetime(2026, 1, 5, 8, 0)  # a Monday


class Clock:
    def __init__(self, now=0.0):
        self.now = now

    def __call__(self):
        return self.now


class ParseTest(unittest.TestCase):
    def test_days(self):
        self.assertIsNone(rutinas.parse_days("todos"))
        self.assertIsNone(rutinas.parse_days("todos los días"))
        self.assertIsNone(rutinas.parse_days("cada mañana"))
        self.assertEqual(rutinas.parse_days("entre semana"), [0, 1, 2, 3, 4])
        self.assertEqual(rutinas.parse_days("de lunes a viernes"), [0, 1, 2, 3, 4])
        self.assertEqual(rutinas.parse_days("los fines de semana"), [5, 6])
        self.assertEqual(rutinas.parse_days("los lunes y los miércoles"), [0, 2])
        self.assertEqual(rutinas.parse_days("cada martes"), [1])
        self.assertEqual(rutinas.parse_days("viernes, sábados y domingos"), [4, 5, 6])
        with self.assertRaises(ValueError):
            rutinas.parse_days("los martes y el juernes")

    def test_valid_time(self):
        self.assertEqual(rutinas.valid_time("8:05"), "08:05")
        self.assertEqual(rutinas.valid_time("23:59"), "23:59")
        for bad in ("24:00", "8", "12:60", "", None):
            with self.assertRaises(ValueError):
                rutinas.valid_time(bad)

    def test_describe(self):
        self.assertEqual(rutinas.describe({"time": "08:00", "days": None, "text": "buenos días"}),
                         "todos los días a las ocho, el resumen del día")
        self.assertIn("de lunes a viernes", rutinas.describe({"time": "07:30", "days": [0, 1, 2, 3, 4],
                                                              "text": "buenos días"}))
        self.assertIn("los lunes y miércoles", rutinas.describe({"time": "10:00", "days": [0, 2], "text": "pon música"}))


class RoutinesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "rutinas.json")
        self.clock = Clock()
        self.fired = []
        self.r = rutinas.Routines(on_fire=self.fired.append, path=self.path, clock=self.clock)

    def at(self, moment):
        self.clock.now = moment.timestamp()

    def test_add_and_reload(self):
        item = self.r.add("8:00", "buenos días")
        self.assertEqual((item["time"], item["days"], item["text"]), ("08:00", None, "buenos días"))
        again = rutinas.Routines(path=self.path)
        self.assertEqual([(x["time"], x["text"]) for x in again.list()], [("08:00", "buenos días")])
        self.assertEqual(again.list()[0]["id"], item["id"])  # the id survives the reload
        self.assertNotEqual(again.add("09:00", "otra")["id"], item["id"])  # and a new one never collides

    def test_fires_once_at_its_time_and_not_again_that_day(self):
        self.r.add("08:00", "buenos días")
        self.at(MONDAY)
        self.assertEqual(len(self.r.due()), 1)
        self.assertEqual(self.r.due(), [])
        self.at(MONDAY.replace(hour=8, minute=1))
        self.assertEqual(self.r.due(), [])
        self.at(MONDAY + datetime.timedelta(days=1))
        self.assertEqual(len(self.r.due()), 1)

    def test_a_weekday_routine_waits_for_its_day(self):
        self.r.add("08:00", "pon música", days=[0])
        self.at(MONDAY.replace(day=6))  # Tuesday
        self.assertEqual(self.r.due(), [])
        self.at(MONDAY)
        self.assertEqual(len(self.r.due()), 1)

    def test_check_runs_the_hook_and_survives_its_errors(self):
        calls = []

        def boom(item):
            calls.append(item["text"])
            raise RuntimeError("la voz falló")

        r = rutinas.Routines(on_fire=boom, path=self.path, clock=self.clock)
        r.add("08:00", "buenos días")
        self.at(MONDAY)
        self.assertEqual(len(r.check()), 1)
        self.assertEqual(calls, ["buenos días"])
        self.assertEqual(r.check(), [])

    def test_remove_by_hour_and_clear(self):
        self.r.add("08:00", "buenos días")
        self.r.add("18:00", "pon música")
        self.assertTrue(self.r.remove(when="18:00"))
        self.assertFalse(self.r.remove(when="18:00"))
        self.assertEqual([x["time"] for x in self.r.list()], ["08:00"])
        self.assertEqual(self.r.clear(), 1)
        self.assertEqual(self.r.list(), [])
        self.assertEqual(rutinas.Routines(path=self.path).list(), [])

    def test_empty_order_is_refused(self):
        with self.assertRaises(ValueError):
            self.r.add("08:00", "   ")

    def test_pause_is_remembered_and_stops_every_routine(self):
        self.r.add("08:00", "buenos días")
        self.assertTrue(self.r.pause(True))
        self.at(MONDAY)
        self.assertEqual(self.r.due(), [])
        again = rutinas.Routines(path=self.path, clock=self.clock)
        self.assertTrue(again.paused)
        again.pause(False)
        self.assertEqual(len(again.due()), 1)

    def test_a_disabled_routine_is_skipped_until_enabled_again(self):
        item = self.r.add("08:00", "pon música")
        self.r.set_enabled(item["id"], False)
        self.at(MONDAY)
        self.assertEqual(self.r.due(), [])
        self.assertIsNone(self.r.set_enabled(123456789, True))
        again = rutinas.Routines(path=self.path, clock=self.clock)
        self.assertFalse(again.list()[0]["enabled"])
        again.set_enabled(item["id"], True)
        self.assertEqual(len(again.due()), 1)

    def test_still_due_up_to_half_an_hour_late(self):
        self.r.add("08:00", "buenos días")
        self.at(MONDAY.replace(hour=8, minute=20))
        self.assertEqual(len(self.r.due()), 1)
        other = rutinas.Routines(path=os.path.join(self.tmp.name, "otro.json"), clock=self.clock)
        other.add("08:00", "buenos días")
        self.at(MONDAY.replace(hour=8, minute=45))
        self.assertEqual(other.due(), [])

    def test_find_by_briefing_hour_or_text(self):
        self.r.add("08:00", "buenos días")
        self.r.add("18:00", "pon musica")
        self.assertEqual(self.r.find("el briefing")["time"], "08:00")
        self.assertEqual(self.r.find("de las 18:00")["time"], "18:00")
        self.assertEqual(self.r.find("pon musica")["time"], "18:00")
        self.assertIsNone(self.r.find("no existe nada de eso"))
        self.assertIsNone(self.r.find(""))


class RulesTest(unittest.TestCase):
    def test_routine_sentence(self):
        intent = reglas.interpret("todos los días a las 8 dame el briefing", {})
        self.assertEqual((intent["do"], intent["time"], intent["days"], intent["text"]),
                         ("routine_add", "08:00", None, "buenos días"))
        self.assertIn("todos los días a las ocho", intent["say"])
        self.assertEqual(reglas.quick("todos los dias a las 8 dame el briefing", {}), intent)

    def test_weekdays_and_afternoon(self):
        intent = reglas.interpret("de lunes a viernes a las 7 y media buenos días", {})
        self.assertEqual((intent["time"], intent["days"]), ("07:30", [0, 1, 2, 3, 4]))
        intent = reglas.interpret("cada viernes a las 6 de la tarde pon música", {})
        self.assertEqual((intent["time"], intent["days"], intent["text"]), ("18:00", [4], "pon musica"))

    def test_missing_hour_or_order_asks(self):
        self.assertIn("A qué hora", reglas.interpret("todos los días dame el briefing", {})["say"])
        self.assertIn("Qué quieres que haga", reglas.interpret("todos los días a las 8", {})["say"])

    def test_a_daily_reminder_is_explained(self):
        self.assertIn("recuérdame", reglas.interpret("cada día a las 8 recuérdame la pastilla", {})["say"])

    def test_list_and_cancel(self):
        self.assertEqual(reglas.quick("¿qué rutinas tengo?", {}), {"do": "routines"})
        self.assertEqual(reglas.quick("cancela todas las rutinas", {})["do"], "cancel_routines")
        self.assertEqual(reglas.quick("quita la rutina del briefing", {})["text"], "del briefing")
        self.assertEqual(reglas.quick("borra la rutina a las 8", {})["time"], "08:00")

    def test_pause_resume_run_and_toggle(self):
        self.assertEqual(reglas.quick("pausa las rutinas", {}), {"do": "routine_pause", "on": True,
                                                                 "say": "Rutinas en pausa."})
        self.assertEqual(reglas.quick("reanuda las rutinas", {})["on"], False)
        self.assertEqual(reglas.quick("haz la rutina del briefing", {}),
                         {"do": "routine_run", "text": "del briefing"})
        self.assertEqual(reglas.quick("desactiva la rutina de las 8", {}),
                         {"do": "routine_enable", "on": False, "text": "de las 8"})
        self.assertEqual(reglas.quick("activa la rutina de las 8", {})["on"], True)

    def test_management_tool(self):
        self.assertEqual(herramientas.to_intent("gestionar_rutina", {"que": "pausar", "texto": None}, {}),
                         {"do": "routine_pause", "on": True})
        self.assertEqual(herramientas.to_intent("gestionar_rutina", {"que": "reanudar", "texto": None}, {}),
                         {"do": "routine_pause", "on": False})
        self.assertEqual(herramientas.to_intent("gestionar_rutina", {"que": "ejecutar", "texto": "el briefing"}, {}),
                         {"do": "routine_run", "text": "el briefing"})
        self.assertEqual(herramientas.to_intent("gestionar_rutina", {"que": "desactivar", "texto": "de las 8"}, {}),
                         {"do": "routine_enable", "on": False, "text": "de las 8"})
        self.assertEqual(herramientas.to_intent("gestionar_rutina", {"que": "borrar", "texto": ""}, {}),
                         {"do": "cancel_routines", "text": None, "time": None})
        with self.assertRaises(ValueError):
            herramientas.to_intent("gestionar_rutina", {"que": "volar", "texto": ""}, {})

    def test_tool_to_intent(self):
        intent = herramientas.to_intent("rutina", {"hora": "8:30", "dias": "entre semana", "texto": "buenos días"}, {})
        self.assertEqual((intent["do"], intent["time"], intent["days"], intent["text"]),
                         ("routine_add", "08:30", [0, 1, 2, 3, 4], "buenos días"))
        self.assertEqual(herramientas.to_intent("listar_rutinas", {}, {}), {"do": "routines"})
        self.assertEqual(herramientas.to_intent("cancelar_rutinas", {}, {"order": "cancela las rutinas"}),
                         {"do": "cancel_routines", "time": None})
        with self.assertRaises(ValueError):
            herramientas.to_intent("rutina", {"hora": "25:00", "texto": "x"}, {})


class ActionsTest(unittest.TestCase):
    def setUp(self):
        app.ROUTINES.clear()

    def tearDown(self):
        app.ROUTINES.clear()

    def test_add_list_and_cancel_with_the_rules(self):
        res = acciones.run(reglas.quick("todos los días a las 8 dame el briefing", {}))
        self.assertTrue(res["ok"])
        self.assertIn("todos los días", res["reply"])
        self.assertEqual([(r["time"], r["text"]) for r in app.ROUTINES.list()], [("08:00", "buenos días")])
        listed = acciones.run({"do": "routines"})["reply"]
        self.assertIn("resumen del día", listed)
        self.assertEqual(acciones.run({"do": "cancel_routines", "time": "09:00"})["reply"],
                         "No tengo ninguna rutina a las 09:00.")
        self.assertEqual(acciones.run({"do": "cancel_routines"})["reply"], "Rutinas borradas.")
        self.assertEqual(acciones.run({"do": "routines"})["reply"], "No tienes rutinas programadas.")
        self.assertEqual(acciones.run({"do": "cancel_routines"})["reply"], "No tenías rutinas programadas.")

    def test_pause_toggle_delete_one_and_run_now(self):
        acciones.run(reglas.quick("todos los días a las 8 dame el briefing", {}))
        acciones.run(reglas.quick("cada viernes a las 18:00 pon música", {}))
        self.assertEqual(acciones.run({"do": "routine_pause", "on": True})["reply"], "Rutinas en pausa.")
        self.assertIn("pausa", acciones.run({"do": "routines"})["reply"])
        self.assertEqual(acciones.run({"do": "routine_pause", "on": False})["reply"], "Rutinas reanudadas.")
        self.assertIn("Rutina desactivada", acciones.run({"do": "routine_enable", "on": False, "text": "el briefing"})["reply"])
        self.assertEqual(acciones.run({"do": "routine_enable", "on": True, "text": "no existe"})["reply"],
                         "No encuentro esa rutina.")
        self.assertIn("Rutina borrada", acciones.run({"do": "cancel_routines", "text": "el briefing"})["reply"])
        self.assertEqual([r["text"] for r in app.ROUTINES.list()], ["pon musica"])
        self.assertEqual(acciones.run({"do": "cancel_routines", "text": "no existe"})["reply"],
                         "No encuentro esa rutina.")
        with mock.patch.object(app, "run_routine") as run:
            reply = acciones.run({"do": "routine_run", "text": "pon musica"})["reply"]
            self.assertIn("Vale, hago la rutina", reply)
            for _ in range(50):
                if run.called:
                    break
                time.sleep(0.01)
            self.assertTrue(run.called)
            self.assertEqual(run.call_args[0][0]["text"], "pon musica")
            self.assertIs(run.call_args[1].get("force"), True)
        self.assertEqual(acciones.run({"do": "routine_run", "text": "no existe"})["reply"], "No encuentro esa rutina.")


if __name__ == "__main__":
    unittest.main()
