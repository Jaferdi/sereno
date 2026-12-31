import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.asistente import reglas  # noqa: E402
from sereno.asistente import herramientas  # noqa: E402

VOL = "volumen_general"


class LabFindingsTest(unittest.TestCase):
    """Found by the lab's first real round (data/lab/resultados.jsonl, 2026-12-18)."""

    def test_chat_does_not_change_the_volume(self):
        actions = [{"herramienta": VOL, "nivel": 50}]
        self.assertEqual(herramientas.fix_order(actions, "¿Para qué nos quedamos así de quietos?"), [])

    def test_a_reminder_takes_the_time_that_was_said(self):
        # "en tres cuartos de hora" came back as 15 minutes or as 45 seconds, and "en una hora" as the clock's 18:13.
        for order, wrong, right in (
                ("avísame en tres cuartos de hora para sacar la lavadora", {"segundos": 900}, 2700),
                ("podrías avisarme en una hora que tengo reunión", {"hora": "18:13", "segundos": None}, 3600),
                ("recuérdame en una hora y veinte minutos llamar", {"segundos": 3600}, 4800),
                ("avísame a las siete de la reunión de una hora", {"hora": "19:00", "segundos": None}, None),
                ("avísame en una hora de que no llegue tarde", {"hora": "18:13", "segundos": None}, 3600),
                ("recuérdame a las seis que en dos horas empieza el cine", {"hora": "18:00", "segundos": None}, None),
                ("recuérdame a la una que en dos horas empieza el cine", {"hora": "13:00", "segundos": None}, None),
                ("recuérdame esta noche que en una hora empieza el cine", {"hora": "21:00", "segundos": None}, None),
                ("apaga el equipo en media hora y recuérdame a las ocho cenar", {"hora": "20:00", "segundos": None}, None),
                ("avísame en diez minutos y en veinte", {"segundos": 600}, 600)):
            with self.subTest(order):
                fixed = herramientas.fix_order([dict({"herramienta": "recordatorio", "texto": "x"}, **wrong)], order)[0]
                self.assertEqual((fixed["segundos"], fixed.get("hora")), (right, wrong.get("hora") if not right else None))

    def test_the_time_said_for_a_reminder_does_not_reach_the_others(self):
        pizza = {"herramienta": "recordatorio", "segundos": 600, "hora": None, "texto": "sacar la pizza"}
        for order, hour in (("recuérdame en diez minutos sacar la pizza y a las ocho llamar a mamá", "20:00"),
                            ("recuérdame en diez minutos sacar la pizza y mañana llamar a mamá", "09:00")):
            with self.subTest(order):
                actions = [pizza, dict(pizza, segundos=None, hora=hour, texto="llamar a mamá")]
                self.assertEqual(herramientas.fix_order(actions, order), actions)

    def test_writing_in_a_program_is_still_writing(self):
        # It came back with "hola qué tal" as what to achieve in the notepad, which is nothing to do.
        for goal, order, right in (
                ("hola qué tal", "escribe hola qué tal en el bloc de notas", "escribe hola qué tal"),
                ("Dos kilos de patatas", "escribe dos kilos de patatas en el bloc de notas", "escribe Dos kilos de patatas"),
                ("escribe «hola»", "escribe hola en el bloc de notas", "escribe «hola»"),
                ("manda a Marta: hola", "escribe a Marta por Instagram que hola", "manda a Marta: hola"),
                ("aceptar", "dale a aceptar", "aceptar")):
            fixed = herramientas.fix_order([{"herramienta": "en_pantalla", "texto": goal, "nombre": None}], order)
            self.assertEqual(fixed[0]["texto"], right, order)

    def test_a_little_louder_is_a_step_not_fifty(self):
        for order, sign in (("Porfa, sube un poco el volumen", 1), ("bájalo un poquito", -1),
                            ("¿Podrías subir el volumen general? Justo un poco más que ahora", 1)):
            fixed = herramientas.fix_order([{"herramienta": VOL, "nivel": 50}], order)
            self.assertIsNone(fixed[0].get("nivel"), order)
            self.assertEqual((fixed[0]["cambio"] > 0) - (fixed[0]["cambio"] < 0), sign, order)

    def test_quiet_sound_asked_up_goes_up(self):
        for order in ("El audio va muy bajito, oye y súbelo un mínimo sin exagerar.", "está bajo, ponlo más alto"):
            fixed = herramientas.fix_order([{"herramienta": VOL, "nivel": 50}], order)
            self.assertEqual(fixed[0]["cambio"], 10, order)
        fixed = herramientas.fix_order([{"herramienta": VOL, "nivel": 20}], "bájalo un poco que está muy alto")
        self.assertEqual(fixed[0]["cambio"], -10)

    def test_a_said_number_is_kept(self):
        for order in ("pon el volumen al 60", "pon el sonido al sesenta", "ponlo a sesenta"):
            self.assertEqual(herramientas.fix_order([{"herramienta": VOL, "nivel": 60}], order)[0]["nivel"], 60, order)

    def test_the_speaker_is_the_volume_too(self):
        for order, change in (("aumenta la intensidad del altavoz", 10), ("reduce un poco los altavoces", -10)):
            actions = [{"herramienta": VOL, "cambio": change}]
            self.assertEqual(herramientas.fix_order(actions, order), actions, order)
        self.assertEqual(herramientas.fix_order([{"herramienta": VOL, "nivel": 20}], "reduce el altavoz")[0]["cambio"], -10)

    def test_rules_take_the_everyday_ways(self):
        for text in ("sube un poco el volumen", "baja el volumen un poco", "sube un poco más el volumen"):
            self.assertEqual(reglas.quick(text, {})["do"], "volume", text)
        for text in ("adelanta el tema de ahora", "pasa este tema", "siguiente tema", "salta el tema",
                     "Venga, adelanta el tema de ahora."):
            intent = reglas.quick(text, {})
            self.assertEqual((intent or {}).get("id"), "next", text)


if __name__ == "__main__":
    unittest.main()
