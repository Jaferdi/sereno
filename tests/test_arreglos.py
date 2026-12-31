"""Regression tests for the bugs fixed after the full code review (one test per bug, named after what broke)."""
import datetime
import html
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.servicios import agenda  # noqa: E402
from sereno.windows import archivos  # noqa: E402
from sereno import mcp  # noqa: E402
from sereno.asistente import memoria  # noqa: E402
from sereno.servicios import recordatorios  # noqa: E402
from sereno.asistente import reglas  # noqa: E402
from sereno.servicios import calendario  # noqa: E402
from sereno.asistente import herramientas  # noqa: E402
from sereno.asistente import frases  # noqa: E402
from sereno.servicios import correo  # noqa: E402
from sereno.servicios.correo import imap  # noqa: E402
from sereno.windows import pantalla  # noqa: E402
import aislado  # noqa: E402,F401  (sets up Sereno with a temporary data folder)
from sereno import config  # noqa: E402
from sereno.acciones import confirmar  # noqa: E402
from sereno.panel import servidor  # noqa: E402
from sereno.servicios import juegos  # noqa: E402
from sereno.voz import puente  # noqa: E402
from sereno.windows import audio  # noqa: E402
from sereno.windows import multimedia  # noqa: E402
from sereno.windows import procesos  # noqa: E402

EVENING = datetime.datetime(2026, 12, 7, 20, 0)


def said(text):
    return reglas.numbers_to_digits(reglas.norm(text))


class ClockTest(unittest.TestCase):
    def at(self, text, now=EVENING):
        return now + datetime.timedelta(seconds=reglas.clock_seconds(said(text), now))

    def test_minutes_after_y_and_menos(self):
        self.assertEqual(self.at("a las siete y veinte").time(), datetime.time(7, 20))
        self.assertEqual(self.at("a las ocho menos diez").time(), datetime.time(7, 50))

    def test_a_la_una(self):
        self.assertEqual(self.at("a la una y media de la tarde"), datetime.datetime(2026, 12, 8, 13, 30))

    def test_tomorrow_is_not_today(self):
        self.assertEqual(self.at("mañana a las 9", datetime.datetime(2026, 12, 7, 8, 0)),
                         datetime.datetime(2026, 12, 8, 9, 0))
        self.assertEqual(self.at("pasado mañana a las 10 de la mañana"), datetime.datetime(2026, 12, 9, 10, 0))
        self.assertEqual(self.at("mañana por la mañana a las 8"), datetime.datetime(2026, 12, 8, 8, 0))

    def test_morning_said_is_not_tomorrow(self):
        self.assertEqual(reglas.day_offset(said("a las 9 de la mañana")), 0)

    def test_compound_durations(self):
        self.assertEqual(reglas.seconds_in(said("en dos horas y media")), 9000)
        self.assertEqual(reglas.seconds_in(said("en una hora y 20 minutos")), 4800)
        for order, minutes in (("en tres cuartos de hora", 45), ("en un cuarto de hora", 15), ("en hora y media", 90),
                               ("en una hora y cuarto", 75), ("en dos horas y cuarto", 135)):
            self.assertEqual(reglas.seconds_in(said(order)), minutes * 60, order)

    def test_model_time_keeps_the_period_and_day_of_the_order(self):
        args = {"herramienta": "recordatorio", "texto": "llamar al banco", "hora": "09:00"}
        morning = herramientas.to_intent("recordatorio", args, {"order": "recuérdame a las 9 de la mañana llamar"}, EVENING)
        self.assertEqual(EVENING + datetime.timedelta(seconds=morning["seconds"]), datetime.datetime(2026, 12, 8, 9, 0))
        ten = datetime.datetime(2026, 12, 7, 10, 0)
        midnight = herramientas.to_intent("recordatorio", dict(args, hora="00:00"), {"order": "a las 12 de la noche"}, ten)
        self.assertEqual(ten + datetime.timedelta(seconds=midnight["seconds"]), datetime.datetime(2026, 12, 8, 0, 0))


class OrdersTest(unittest.TestCase):
    def test_music_pause_and_resume_do_not_open_spotify(self):
        self.assertEqual(reglas.quick("para la música", {})["do"], "media")
        self.assertEqual(reglas.quick("reanuda la música", {}), {"do": "media", "play": True, "say": ""})

    def test_quita_el_silencio_unmutes(self):
        self.assertEqual(reglas.interpret("quita el silencio", {})["on"], False)

    def test_conditional_shutdown_is_not_a_refusal(self):
        off = [{"herramienta": "apagar_en", "segundos": 3600}]
        for order in ("si no vuelvo en una hora apaga el ordenador", "no te olvides de apagar el pc en una hora"):
            with self.subTest(order):
                self.assertEqual(herramientas.fix_order(off, order), off)

    def test_yes_then_take_back(self):
        for text in ("vale, cancela", "claro que no", "ok, déjalo", "sí… no, no", "vale, espera"):
            with self.subTest(text):
                self.assertFalse(frases.is_yes(text))
        self.assertTrue(frases.is_yes("sí, no te preocupes"))


class SafetyTest(unittest.TestCase):
    def test_risky_controls_ask_first(self):
        for name in ("No guardar", "Descartar borrador", "Mover a la papelera", "Eliminarlo", "Apagar", "Suscribirse"):
            with self.subTest(name):
                self.assertTrue(pantalla.RISKY.search(pantalla.norm(name)))
        for name in ("Bluetooth", "Aleatorio", "Mensajes directos", "Enviar"):
            with self.subTest(name):
                self.assertFalse(pantalla.RISKY.search(pantalla.norm(name)))

    def test_trailing_dot_cannot_hide_an_executable(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(archivos, "known_folder", return_value=tmp):
            with self.assertRaises(ValueError):
                archivos.create_file("Escritorio/run.bat.", "echo hola")
            self.assertFalse(os.path.exists(os.path.join(tmp, "run.bat")))

    def test_move_refuses_a_whole_known_folder(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(archivos, "known_folder", return_value=tmp):
            with self.assertRaises(ValueError):
                archivos.move("Musica", "Escritorio/cosas")

    def test_volume_rejects_nan(self):
        with self.assertRaises(ValueError):
            audio.set_volume(float("nan"))
        with self.assertRaises(ValueError):
            audio.set_app_volume("x.exe", level=float("nan"))

    def test_pin_compare_survives_numbers_and_accents(self):
        self.assertTrue(config.same_secret("123456", 123456))
        self.assertFalse(config.same_secret("ñ", "123456"))

    def test_spotify_page_escapes_the_message(self):
        page = servidor.SPOTIFY_PAGE % {"status": "x", "msg": html.escape("<script>"), "redirect": "r",
                                      "nonce": "n"}
        self.assertNotIn("<script>", page)

    def test_push_to_talk_is_still_a_method(self):
        self.assertTrue(callable(puente.Voice().talk))


class BrokenFeaturesTest(unittest.TestCase):
    def test_bad_subject_does_not_raise(self):
        self.assertIsInstance(imap._decode("=?UTF-8?B?Q?="), str)

    def test_mail_dates_windows_cannot_convert(self):
        self.assertEqual(correo.when({"date": "1969-07-20T20:17:00+00:00"}), datetime.datetime.min)

    def test_score_in_a_subject_is_not_a_time(self):
        self.assertIn("98:95", agenda.speakable("Resultado 98:95"))

    def test_calendar_day_keeps_year_and_skips_short_months(self):
        today = datetime.date(2026, 1, 31)
        self.assertEqual(calendario.parse_day("el 20/12/2027", today), datetime.date(2027, 12, 20))
        self.assertEqual(calendario.parse_day("22 de diciembre de 2027", today), datetime.date(2027, 12, 22))
        self.assertEqual(calendario.parse_day("el 30", today), datetime.date(2026, 3, 30))



def ics(*events):
    return "BEGIN:VCALENDAR\n" + "".join("BEGIN:VEVENT\n" + "\n".join(e) + "\nEND:VEVENT\n" for e in events) + \
        "END:VCALENDAR"


def titles(text, day):
    return [e["title"] for e in agenda.day_events(text, datetime.date.fromisoformat(day))]


class CalendarFeedTest(unittest.TestCase):
    def test_monthly_by_weekday_ordinal(self):
        text = ics(["UID:a", "DTSTART:20260113T100000", "RRULE:FREQ=MONTHLY;BYDAY=2TU", "SUMMARY:Segundo martes"])
        self.assertEqual(titles(text, "2026-03-10"), ["Segundo martes"])
        self.assertEqual(titles(text, "2026-03-13"), [])

    def test_daily_on_weekdays_skips_the_weekend(self):
        text = ics(["UID:b", "DTSTART:20260105T080000", "RRULE:FREQ=DAILY;BYDAY=MO,TU,WE,TH,FR", "SUMMARY:Lab"])
        self.assertEqual(titles(text, "2026-02-13"), ["Lab"])
        self.assertEqual(titles(text, "2026-02-14"), [])

    def test_bymonthday_31_skips_short_months(self):
        text = ics(["UID:f", "DTSTART:20260131T090000", "RRULE:FREQ=MONTHLY;BYMONTHDAY=31", "SUMMARY:D31"])
        self.assertEqual(titles(text, "2026-02-28"), [])
        self.assertEqual(titles(text, "2026-03-31"), ["D31"])

    def test_tzid_is_converted_and_quoted_tzid_is_kept(self):
        with mock.patch.object(agenda, "_zone", wraps=agenda._zone):
            text = ics(["UID:c", 'DTSTART;TZID="(UTC+01:00) Madrid":20260210T120000', "SUMMARY:Outlook"])
            self.assertEqual(titles(text, "2026-02-10"), ["Outlook"])
        london = datetime.datetime(2026, 2, 10, 10, 0, tzinfo=agenda._zone(";TZID=Europe/London"))
        text = ics(["UID:d", "DTSTART;TZID=Europe/London:20260210T100000", "SUMMARY:Londres"])
        start = agenda.day_events(text, datetime.date(2026, 2, 10))[0]["start"]
        self.assertEqual(start, london.astimezone().replace(tzinfo=None))

    def test_duration_gives_the_end(self):
        text = ics(["UID:e", "DTSTART:20260210T150000", "DURATION:PT2H", "SUMMARY:Dura"])
        event = agenda.day_events(text, datetime.date(2026, 2, 10))[0]
        self.assertEqual(event["end"] - event["start"], datetime.timedelta(hours=2))


class ScreenAgentTest(unittest.TestCase):
    class Window:
        def __init__(self, elements):
            self.elements, self.done = elements, []

        def read(self):
            return "Ventana", [dict(e) for e in self.elements]

        def act(self, element, step, more=False):
            self.done.append(step)

    def plans(self, *plans):
        queue = list(plans)
        return lambda system, schema, prompt: queue.pop(0)

    def test_enter_in_a_dialog_with_a_risky_button_asks(self):
        win = self.Window([{"role": "botón", "name": "Guardar"}, {"role": "botón", "name": "No guardar"},
                           {"role": "botón", "name": "Cancelar"}])
        out = pantalla.run("cierra", self.plans({"falta": "", "pasos": [
            {"accion": "tecla", "control": None, "texto": "enter"}], "frase": ""}), win)
        self.assertIn("pending", out)
        self.assertEqual(win.done, [])

    def test_repeating_a_step_that_changes_the_window_is_not_stuck(self):
        win = self.Window([{"role": "botón", "name": "Cinco"}, {"role": "texto", "name": "0"}])
        step = {"accion": "pulsar", "control": "Cinco", "texto": None}

        def act(element, step_, more):
            win.done.append(step_)
            win.elements[1] = {"role": "texto", "name": "5" * len(win.done)}
        win.act = act
        out = pantalla.run("555", self.plans({"falta": "", "pasos": [step] * 3, "frase": ""},
                                             {"falta": "", "pasos": [], "frase": "Listo."}), win)
        self.assertEqual(out, {"say": "Listo."})

    def test_a_field_named_password_is_not_sent_or_typed_into(self):
        elements = pantalla.label([{"role": "campo", "name": "Contraseña", "value": "secreta", "password": True}])
        self.assertNotIn("secreta", pantalla.table("x", elements))
        self.assertTrue(pantalla.SECRET.search(pantalla.norm("Contraseña")))

    def test_window_closed_after_an_approved_step_is_success(self):
        win = self.Window([{"role": "botón", "name": "Cerrar"}])

        def act(element, step):
            win.elements = []
        win.act = act
        out = pantalla.run("cierra", self.plans(), win, approved={"accion": "pulsar", "control": "Cerrar",
                                                                  "texto": None})
        self.assertEqual(out, {"say": "Hecho; la ventana se ha cerrado."})


class MoreOrdersTest(unittest.TestCase):
    def test_relative_volume(self):
        self.assertEqual(reglas.interpret("sube el volumen 20 puntos", {})["delta"], 20)
        self.assertEqual(reglas.interpret("sube el volumen al 50", {})["level"], 50)

    def test_remember_request_phrased_as_a_question(self):
        self.assertFalse(frases.is_question("¿Puedes recordar que soy alérgico a las nueces?"))
        self.assertTrue(frases.is_question("¿recuerdas que juego los martes?"))

    def test_forget_needs_more_than_one_shared_word(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = memoria.Memory(os.path.join(tmp, "m.db"))
            mem.save("Le gusta el café solo", "preferencia")
            self.assertIsNone(mem.forget("le gusta el fútbol"))
            self.assertEqual(mem.forget("le gusta el café"), "Le gusta el café solo")
            mem.db.close()

    def test_far_reminder_waits_in_hops(self):
        armed = []
        with mock.patch.object(recordatorios.threading, "Timer") as timer:
            timer.side_effect = lambda secs, fn, args: armed.append((secs, fn)) or mock.Mock()
            recordatorios.Reminders().add(60 * 24 * 3600, "dentro de dos meses")
        self.assertEqual(armed[0][0], recordatorios.CHUNK)
        self.assertLess(armed[0][0], 49 * 24 * 3600)


class ServerTest(unittest.TestCase):
    def test_confirmation_runs_once(self):
        confirmar.PENDING.update(token="t", intent={"do": "x"}, until=9e12)
        self.assertEqual(confirmar.take_pending("t"), {"do": "x"})
        self.assertIsNone(confirmar.take_pending("t"))
        self.assertIsNone(confirmar.take_pending())

    def test_host_header(self):
        self.assertTrue(config.host_allowed("localhost:8800"))
        self.assertTrue(config.host_allowed("127.0.0.1:8800"))
        self.assertFalse(config.host_allowed("evil.example:8800"))

    def test_media_source_labels(self):
        self.assertEqual(multimedia.media_source("AppleInc.AppleMusicWin_nzyj5cx40ttqa!App", ""), "Applemusicwin")
        with mock.patch.object(multimedia, "now_playing", return_value=None):
            self.assertEqual(multimedia.media_source("308046B0AF4A39CB", ""), "Navegador")
            self.assertNotEqual(multimedia.media_source("Blizzard.StarCraft!App", ""), "Navegador")

    def test_odd_epic_manifest_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(juegos, "EPIC_MANIFESTS", tmp), \
                mock.patch.object(procesos, "running_paths", return_value=[]):
            for name, body in (("a.item", '{"AppName": "x", "AppCategories": null, "InstallLocation": null}'),
                               ("b.item", "[1, 2]"), ("c.item", '{"AppName": "y", "DisplayName": "Juego"}')):
                with open(os.path.join(tmp, name), "w", encoding="utf-8") as f:
                    f.write(body)
            self.assertEqual(sorted(g["appid"] for g in juegos.epic_games()), ["epic:x", "epic:y"])


class McpTest(unittest.TestCase):
    def test_slow_order_is_not_reported_as_panel_down(self):
        panel = mcp.Panel.__new__(mcp.Panel)
        panel.url, panel.token = "http://127.0.0.1:1", ""
        with mock.patch.object(mcp.urllib.request, "urlopen", side_effect=TimeoutError()):
            with self.assertRaises(mcp.PanelSlow):
                panel._request("/api/ask", {"text": "x"})


if __name__ == "__main__":
    unittest.main()
