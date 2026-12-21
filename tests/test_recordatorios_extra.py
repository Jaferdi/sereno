import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aislado  # noqa: E402,F401  (sets up Sereno with a temporary data folder and config)
from sereno import acciones, app  # noqa: E402
from sereno.asistente import herramientas, reglas  # noqa: E402


class ReglasTest(unittest.TestCase):
    def test_cancel_one_reminder_by_name(self):
        intent = reglas.interpret("quita el recordatorio de la pizza", {})
        self.assertEqual(intent, {"do": "cancel_reminder", "text": "pizza"})
        self.assertEqual(reglas.interpret("borra el temporizador de llamar a Pedro", {})["text"], "llamar a pedro")
        self.assertEqual(reglas.quick("quita el recordatorio de la pizza", {}), intent)

    def test_cancel_all_still_clears_everything(self):
        self.assertEqual(reglas.interpret("cancela los recordatorios", {})["do"], "cancel_reminders")
        self.assertEqual(reglas.interpret("cancela todos los temporizadores", {})["do"], "cancel_reminders")

    def test_snooze_a_reminder(self):
        intent = reglas.interpret("aplaza la pizza 10 minutos", {})
        self.assertEqual((intent["do"], intent["seconds"], intent["text"]), ("snooze_reminder", 600, "pizza"))
        intent = reglas.interpret("aplaza el recordatorio de llamar a Pedro media hora", {})
        self.assertEqual((intent["do"], intent["seconds"], intent["text"]),
                         ("snooze_reminder", 1800, "llamar a pedro"))
        self.assertIn("Cuánto", reglas.interpret("aplaza la pizza", {})["say"])

    def test_other_orders_do_not_look_like_snoozing(self):
        self.assertNotEqual(reglas.interpret("pasa la canción", {}).get("do"), "snooze_reminder")
        self.assertNotEqual(reglas.interpret("recuérdame en 10 minutos la pizza", {}).get("do"), "snooze_reminder")


class AccionesTest(unittest.TestCase):
    def setUp(self):
        app.REMINDERS.cancel_all()

    def tearDown(self):
        app.REMINDERS.cancel_all()

    def test_cancel_one_and_all(self):
        app.REMINDERS.add(3600, "sacar la pizza")
        app.REMINDERS.add(3600, "llamar a Pedro")
        self.assertEqual(acciones.run({"do": "cancel_reminder", "text": "pizza"})["reply"],
                         "Recordatorio borrado: sacar la pizza.")
        self.assertEqual([r["text"] for r in app.REMINDERS.snapshot()["reminders"]], ["llamar a Pedro"])
        self.assertEqual(acciones.run({"do": "cancel_reminder", "text": "no existe"})["reply"],
                         "No tengo ningún recordatorio de no existe.")
        self.assertEqual(acciones.run({"do": "cancel_reminder", "text": ""})["reply"], "Recordatorios borrados.")

    def test_snooze_action(self):
        app.REMINDERS.add(60, "pizza")
        reply = acciones.run({"do": "snooze_reminder", "seconds": 600, "text": "pizza"})["reply"]
        self.assertEqual(reply, "Vale, te aviso de pizza en 10 minutos.")
        item = app.REMINDERS.snapshot()["reminders"][0]
        self.assertGreater(item["due"], (time.time() + 550) * 1000)
        self.assertEqual(acciones.run({"do": "snooze_reminder", "seconds": 60, "text": "otra"})["reply"],
                         "No tengo ningún recordatorio de otra.")
        self.assertIn("Cuánto", acciones.run({"do": "snooze_reminder", "seconds": 0})["reply"])

    def test_snooze_with_nothing_pending(self):
        self.assertEqual(acciones.run({"do": "snooze_reminder", "seconds": 60})["reply"],
                         "No tienes recordatorios pendientes.")


class HerramientasTest(unittest.TestCase):
    def test_to_intent(self):
        self.assertEqual(herramientas.to_intent("cancelar_recordatorio", {"texto": "la pizza"}, {}),
                         {"do": "cancel_reminder", "text": "la pizza"})
        intent = herramientas.to_intent("aplazar_recordatorio", {"texto": "pizza", "segundos": 600}, {})
        self.assertEqual((intent["do"], intent["seconds"], intent["text"]), ("snooze_reminder", 600, "pizza"))
        with self.assertRaises(ValueError):
            herramientas.to_intent("aplazar_recordatorio", {"texto": "pizza"}, {})

    def test_the_tools_are_offered(self):
        ctx = {}
        names = herramientas.build_schema(ctx)["properties"]["acciones"]["items"]["properties"]["herramienta"]["enum"]
        for tool in ("cancelar_recordatorio", "aplazar_recordatorio", "gestionar_rutina", "enviar_correo"):
            self.assertIn(tool, names)


class DictadoTest(unittest.TestCase):
    def test_dictate_keeps_case_and_accents(self):
        intent = reglas.interpret("dicta Hola, ¿qué tal estás?", {})
        self.assertEqual(intent, {"do": "type", "text": "Hola, ¿qué tal estás?", "say": "Escrito."})
        self.assertEqual(reglas.interpret("escribe hola mundo", {})["text"], "hola mundo")


if __name__ == "__main__":
    unittest.main()
