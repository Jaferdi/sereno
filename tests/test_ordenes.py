import datetime
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.asistente import reglas  # noqa: E402
from sereno.asistente import cerebro  # noqa: E402
from sereno.asistente import herramientas  # noqa: E402
from sereno.asistente import frases  # noqa: E402
from sereno.windows import ventanas  # noqa: E402

EVENING = datetime.datetime(2026, 12, 7, 18, 0)


class ClockTest(unittest.TestCase):
    def secs(self, text, now=EVENING):
        return reglas.clock_seconds(reglas.numbers_to_digits(reglas.norm(text)), now)

    def test_next_occurrence_without_period(self):
        self.assertEqual(self.secs("alarma a las siete"), 3600)  # 19:00, not tomorrow at 7
        self.assertEqual(self.secs("alarma a las 7", datetime.datetime(2026, 12, 7, 6, 0)), 3600)

    def test_half_quarter_and_period(self):
        self.assertEqual(self.secs("a las 7 y media de la mañana"), 13 * 3600 + 1800)
        self.assertEqual(self.secs("a las 8 menos cuarto de la tarde"), 3600 + 45 * 60)
        self.assertEqual(self.secs("a las 20:15"), 2 * 3600 + 900)

    def test_twelve_at_night_is_midnight(self):
        self.assertEqual(self.secs("a las 12 de la noche"), 6 * 3600)

    def test_goodnight_only_when_said_to_jarvis(self):
        self.assertEqual(reglas.interpret("me voy a dormir", {})["do"], "goodnight")
        self.assertNotEqual((reglas.interpret("dile buenas noches a mi madre", {}) or {}).get("do"), "goodnight")

    def test_rule_sets_an_alarm_with_its_text(self):
        intent = reglas.interpret("pon una alarma a las 7 y media de la mañana para el gimnasio", {})
        self.assertEqual(intent["do"], "remind")
        self.assertEqual(intent["text"], "el gimnasio")

    def test_brain_alarm_by_clock(self):
        intent = herramientas.to_intent("recordatorio", {"hora": "07:30", "segundos": None, "texto": "Alarma"}, {})
        self.assertGreater(intent["seconds"], 0)
        self.assertLessEqual(intent["seconds"], 86400)
        with self.assertRaises(ValueError):
            herramientas.to_intent("recordatorio", {"hora": None, "segundos": None, "texto": "x"}, {})

    def test_discord_presses_its_own_keybind_buttons(self):
        self.assertEqual(herramientas.to_intent("discord", {"accion": "microfono"}, {})["id"], "discordmute")
        self.assertEqual(herramientas.to_intent("discord", {"accion": "ensordecer"}, {})["id"], "discorddeafen")
        with self.assertRaises(ValueError):
            herramientas.to_intent("discord", {"accion": None}, {})

    def test_wake_up_alarm_without_period_is_in_the_morning(self):
        self.assertEqual(self.secs("alarma a las 7 y media para despertarme"), 13 * 3600 + 1800)

    def test_brain_wake_up_alarm_is_in_the_morning(self):
        args = {"hora": "07:30", "segundos": None, "texto": "Alarma"}
        intent = herramientas.to_intent("recordatorio", args, {"order": "despiértame a las 7 y media"}, now=EVENING)
        self.assertEqual(intent["seconds"], 13 * 3600 + 1800)
        intent = herramientas.to_intent("recordatorio", args, {"order": "alarma a las 7 y media"}, now=EVENING)
        self.assertEqual(intent["seconds"], 5400)


class YesTest(unittest.TestCase):
    def test_only_a_real_yes_confirms(self):
        for said in ("sí", "vale, hazlo", "dale", "sí, apágalo"):
            self.assertTrue(frases.is_yes(said), said)
        for said in ("vale, no lo hagas", "déjalo", "para", "olvídalo", "mejor no", "espera"):
            self.assertFalse(frases.is_yes(said), said)

    def test_goodnight_asks_before_shutting_down(self):
        self.assertIn("confirm", reglas.interpret("buenas noches", {}))


class PrivateModeTest(unittest.TestCase):
    def test_voice_can_enter_private_mode(self):
        for said in ("modo privado", "Jarvis, deja de escucharme", "no me escuches"):
            self.assertEqual(reglas.interpret(said, {}), {"do": "private", "on": True}, said)
        self.assertEqual(reglas.interpret("quita el modo privado", {}), {"do": "private", "on": False})
        self.assertEqual(herramientas.to_intent("modo_privado", {"silenciar": True}, {}), {"do": "private", "on": True})


class WebTest(unittest.TestCase):
    def test_known_sites_and_addresses(self):
        self.assertEqual(ventanas.web_url("Netflix"), "https://www.netflix.com")
        self.assertEqual(ventanas.web_url("mi correo"), "https://mail.google.com")
        # «entra en el canal de imantado en Kick» opens the page itself; the path used to be glued to the domain.
        self.assertEqual(ventanas.web_url("kick.com/imantado"), "https://kick.com/imantado")
        self.assertEqual(ventanas.web_url("youtube.com/results?search_query=imantado"),
                         "https://youtube.com/results?search_query=imantado")
        self.assertEqual(ventanas.web_url("marca.com"), "https://marca.com")
        self.assertEqual(ventanas.web_url("marca punto com"), "https://marca.com")
        self.assertEqual(ventanas.web_url("https://mail.google.com"), "https://mail.google.com")

    def test_unknown_site_goes_to_first_result(self):
        self.assertTrue(ventanas.web_url("la web del Real Madrid").startswith("https://duckduckgo.com/?q=%21ducky"))

    def test_rules(self):
        self.assertEqual(reglas.interpret("abre Netflix", {}), {"do": "web", "site": "netflix"})
        self.assertEqual(reglas.interpret("ábreme marca.com", {})["site"], "marca.com")
        self.assertEqual(herramientas.to_intent("abrir_web", {"consulta": "twitch.tv"}, {}), {"do": "web", "site": "twitch.tv"})


class WindowTest(unittest.TestCase):
    WINDOWS = [(1, "YouTube - Google Chrome", "chrome"), (2, "Gmail - Google Chrome", "chrome"),
               (3, "#general | Discord", "Discord"), (4, "Documento1 - Word", "WINWORD"),
               (5, "Descargas", "explorer"), (6, "Configuración", "ApplicationFrameHost"),
               (7, "WhatsApp", "WhatsApp.Root")]

    def test_closing_never_guesses_by_title(self):
        windows = self.WINDOWS + [(8, "Claude Code - Terminal", "WindowsTerminal")]
        self.assertEqual(ventanas.match_windows("app", windows, closing=True), [])
        self.assertEqual(ventanas.match_windows("claude", windows, closing=True), [])
        self.assertEqual(ventanas.match_windows("chrome", windows, closing=True), [1, 2])
        self.assertEqual(ventanas.match_windows("whatsapp", windows, closing=True), [7])
        self.assertEqual(ventanas.match_windows("la configuración", windows, closing=True), [6])

    def test_closing_an_app_whose_process_is_called_something_else(self):
        # 90 of the 150 programs of a real PC: "cierra Paint" saw no window of Paint.
        windows = [(1, "Sin título - Paint", "mspaint"), (2, "DaVinci Resolve - Boda", "Resolve"),
                   (3, "League of Legends", "LeagueClientUx"), (4, "claude", "WindowsTerminal"),
                   (5, "Paint - Wikipedia - Vivaldi", "vivaldi"), (6, "Battle.net", "explorer"),
                   (7, "Trucos para Paint - Obsidian", "Obsidian"), (8, "Gatos - YouTube Music", "vivaldi")]
        for name, closed in (("Paint", [1]), ("DaVinci Resolve", [2]), ("League of Legends", [3]), ("Claude", []),
                             ("Wikipedia", []), ("YouTube Music", [8])):
            self.assertEqual(ventanas.match_windows(name, windows, closing=True), closed, name)

    def test_matches_by_process_then_title(self):
        self.assertEqual(ventanas.match_windows("Chrome", self.WINDOWS), [1, 2])
        self.assertEqual(ventanas.match_windows("el Discord", self.WINDOWS), [3])
        self.assertEqual(ventanas.match_windows("Word", self.WINDOWS), [4])
        self.assertEqual(ventanas.match_windows("explorador de archivos", self.WINDOWS), [5])
        # Someone whose folders open in another program calls that one "el explorador" too.
        with mock.patch.object(ventanas, "folder_app", return_value="rustyfiles"):
            other = (9, "Fotos - rustyfiles", "rustyfiles")
            self.assertEqual(ventanas.match_windows("el explorador", [other] + self.WINDOWS), [5])
            self.assertEqual(ventanas.match_windows("el explorador", [other]), [9])
        self.assertEqual(ventanas.match_windows("la configuración", self.WINDOWS), [6])
        self.assertEqual(ventanas.match_windows("WhatsApp", self.WINDOWS), [7])
        self.assertEqual(ventanas.match_windows("Spotify", self.WINDOWS), [])
        self.assertEqual(ventanas.match_windows("", self.WINDOWS), [])

    def test_a_window_that_only_mentions_the_app_is_not_the_app(self):
        # With this chat in front, "manda un mensaje por WhatsApp" would have been typed into Claude.
        chat = (8, "Automatización de WhatsApp y Discord — Claude", "claude")
        self.assertEqual(ventanas.match_windows("WhatsApp", [chat] + self.WINDOWS), [7])
        self.assertEqual(ventanas.match_windows("WhatsApp", [chat]), [])
        self.assertEqual(ventanas.match_windows("Discord", [chat]), [])
        self.assertEqual(ventanas.match_windows("Claude", [chat]), [8])

    def test_a_site_is_found_by_its_part_of_the_title(self):
        windows = [(1, "(3) Gatos y WhatsApp - YouTube - Vivaldi", "vivaldi"), (2, "(2) WhatsApp - Vivaldi", "vivaldi"),
                   (3, "Sereno - Microsoft Visual Studio", "devenv")]
        self.assertEqual(ventanas.match_windows("YouTube", windows), [1])
        self.assertEqual(ventanas.match_windows("WhatsApp", windows), [2])
        self.assertEqual(ventanas.match_windows("Visual Studio", windows), [3])

    def test_rules(self):
        self.assertEqual(reglas.interpret("minimiza todo", {}), {"do": "window", "action": "minimizar_todo"})
        self.assertEqual(reglas.interpret("cierra Chrome", {}), {"do": "window", "action": "cerrar", "name": "chrome"})
        self.assertEqual(reglas.interpret("cierra el micro", {})["do"], "mic")

    def test_the_window_in_front_needs_no_name(self):
        shown, front = [], 7
        with mock.patch.object(ventanas, "list_windows", return_value=[(5, "Uno", "uno"), (7, "Dos", "dos")]), \
                mock.patch.object(ventanas, "user32", mock.Mock(GetForegroundWindow=lambda: front,
                                                                ShowWindow=lambda *a: shown.append(a))):
            self.assertEqual(ventanas.run("minimizar"), "Minimizo la ventana.")
            self.assertEqual(shown, [(7, ventanas.SW["minimizar"])])
            front = 99  # the desktop or the taskbar
            self.assertEqual(ventanas.run("maximizar"), "No hay ninguna ventana delante.")
            self.assertEqual(len(shown), 1)
            with self.assertRaises(ValueError):
                ventanas.run("cerrar")

    def test_brain_tool(self):
        self.assertIn("ventana", herramientas.build_schema({})["properties"]["acciones"]["items"]["properties"]
                      ["herramienta"]["enum"])
        self.assertEqual(herramientas.to_intent("ventana", {"accion": "cerrar", "nombre": "Discord"}, {}),
                         {"do": "window", "action": "cerrar", "name": "Discord"})


if __name__ == "__main__":
    unittest.main()


class QuickTest(unittest.TestCase):
    """Short, unambiguous orders skip the model: about a second less, and nothing for qwen to get wrong."""
    CTX = {"devices": [{"id": "1", "label": "Altavoces"}, {"id": "2", "label": "Auriculares"}],
           "apps": [{"app": "spotify.exe", "name": "Spotify"}]}

    def test_clear_orders_go_straight_to_the_rules(self):
        cases = {
            "Sube el volumen": ("volume", "delta", 10),
            "baja el volumen": ("volume", "delta", -10),
            "pon el volumen al 30": ("volume", "level", 30),
            "volumen al veinte": ("volume", "level", 20),
            "pausa la música": ("media", "play", False),
            "pon la música": ("media", "play", True),
            "siguiente canción": ("action", "id", "next"),
            "silencia el micro": ("mic", "on", True),
            "activa el micrófono": ("mic", "on", False),
            "¿Qué hora es?": ("time", None, None),
            "qué día es hoy": ("date", None, None),
            "baja un poco el Spotify": ("app", "delta", -15),
            "cancela el apagado": ("action", "id", "cancelshutdown"),
            "oye, bloquea el pc por favor": ("action", "id", "lock"),
        }
        for text, (do, key, value) in cases.items():
            with self.subTest(text=text):
                intent = reglas.quick(text, self.CTX)
                self.assertIsNotNone(intent)
                self.assertEqual(intent["do"], do)
                if key:
                    self.assertEqual(intent[key], value)

    def test_everyday_orders_the_small_model_got_wrong(self):
        # It went back a song for "baja la música", paused for "play" and turned it up for "silencia el ordenador".
        louder, quieter = {"do": "volume", "delta": 10}, {"do": "volume", "delta": -10}
        play, pause = {"do": "media", "play": True}, {"do": "media", "play": False}
        following, previous = {"do": "action", "id": "next"}, {"do": "action", "id": "prev"}
        muted, unmuted = {"do": "mute", "on": True}, {"do": "mute", "on": False}
        desktop = {"do": "window", "action": "minimizar_todo"}
        cases = {
            "baja la música": quieter, "bájame un poco la música": quieter, "baja el sonido": quieter, "más bajo": quieter,
            "sube un poco la música": louder, "súbele al volumen": louder, "más alto": louder,
            "sube el volumen al 50": {"do": "volume", "level": 50}, "baja la música a 20": {"do": "volume", "level": 20},
            "bájame el volumen un 20": {"do": "volume", "delta": -20},
            "quita el sonido": muted, "silencia el ordenador": muted, "quita el silencio": unmuted,
            "vuelve a poner el sonido": unmuted, "pon el sonido": unmuted,
            "play": play, "dale al play": play, "reanuda": play, "pon música": play, "continúa la música": play,
            "sigue con la música": play, "para la canción": pause,
            "la siguiente": following, "cambia de canción": following, "pon otra canción": following, "salta esta": following,
            "la anterior": previous, "vuelve a la canción anterior": previous,
            "minimiza todo": desktop, "minimiza todas las ventanas": desktop, "enséñame el escritorio": desktop,
            "muestra el escritorio": desktop,
            "minimiza esto": {"do": "window", "action": "minimizar"},
            "maximiza la ventana": {"do": "window", "action": "maximizar"},
        }
        for text, wanted in cases.items():
            with self.subTest(text=text):
                intent = reglas.quick(text, self.CTX)
                self.assertEqual({k: v for k, v in (intent or {}).items() if k != "say"}, wanted)

    def test_anything_else_is_left_to_the_model(self):
        for text in ["sube el bolumen un poquito", "baja el volumen y pausa la música",
                     "no apagues el ordenador todavía", "más", "se me bloquea el juego", "para",
                     "recuérdame en 10 minutos sacar la pizza", "silencia el micro de Discord", "pon el último vídeo de Ibai",
                     "apaga el pc", "qué hora es en Tokio", "pon música de Queen", "baja la música y pon la luz",
                     "otra canción de Queen", "cambia de canción en la tele", "silencia el ordenador en diez minutos",
                     "vuelve a la anterior", "pon el sonido de la lluvia", "minimiza los riesgos", "más alto que ayer", "play Bohemian Rhapsody"]:
            with self.subTest(text=text):
                self.assertIsNone(reglas.quick(text, self.CTX))


class BrainNoteTest(unittest.TestCase):
    def test_a_quick_order_is_kept_for_the_follow_up(self):
        brain = cerebro.Brain.__new__(cerebro.Brain)
        brain.history, brain.last = [], 0.0
        brain.lock = threading.Lock()
        brain.note("sube el volumen", "Subo el volumen.")
        self.assertEqual(brain.history, [("Usuario", "sube el volumen"), ("Jarvis", "Subo el volumen.")])
        self.assertGreater(brain.last, 0)


class BareWordTest(unittest.TestCase):
    """A bare "qué" (an agent's truncated order) locked the PC mid-game: "que" sits inside "bloquear"."""
    CTX = {"actions": [{"id": "lock", "label": "Bloquear"}, {"id": "calc", "label": "Calculadora"}],
           "games": [{"appid": "1", "name": "Path of Exile 2"}], "apps": [], "devices": []}

    def test_a_word_inside_another_does_not_match(self):
        for text in ["qué", "que", "oque"]:
            with self.subTest(text=text):
                self.assertIsNone(reglas.interpret(text, self.CTX).get("do"))

    def test_the_start_of_a_word_still_matches(self):
        self.assertEqual(reglas.interpret("abre la calcul", self.CTX).get("id"), "calc")
        self.assertEqual(reglas.interpret("juega al path", self.CTX).get("appid"), "1")


class SchemaTest(unittest.TestCase):
    def test_repeated_names_are_listed_once(self):
        # Two audio sessions of the same game made Claude reject the whole schema ("enum must NOT have duplicate items").
        ctx = {"apps": [{"app": "poe.exe", "name": "Path of Exile 2"}, {"app": "poe.exe", "name": "Path of Exile 2"},
                        {"app": "discord.exe", "name": "Discord"}]}
        self.assertEqual(herramientas._choices(ctx)["app"], ["Path of Exile 2", "Discord"])


class ShutdownNotGoodnightTest(unittest.TestCase):
    """qwen picked buenas_noches for "apaga el pc en media hora" 2 of 3 times: the music paused and Jarvis said goodbye."""

    def intent(self, order, seconds):
        return herramientas.to_intent("buenas_noches", {"segundos": seconds}, {"order": order})

    def test_a_timed_shutdown_is_just_a_shutdown(self):
        self.assertEqual(self.intent("apaga el pc en media hora", 1800), {"do": "shutdown_in", "seconds": 1800})
        self.assertEqual(self.intent("apágame el ordenador", None), {"do": "shutdown_in", "seconds": 15})

    def test_going_to_bed_is_still_goodnight(self):
        for order in ("buenas noches jarvis", "me voy a dormir, apaga en una hora", "me acuesto ya"):
            with self.subTest(order):
                self.assertEqual(self.intent(order, None)["do"], "goodnight")


class SmallTalkTest(unittest.TestCase):
    """ "hola jarvis" or "jajaja qué bueno" came back as a volume change ~2 times in 10."""
    VOLUME = [{"herramienta": "volumen_general", "cambio": 10}]

    def test_small_talk_drops_actions(self):
        for order in ("hola jarvis", "gracias", "muchas gracias jarvis", "jajaja qué bueno", "Jajajaja", "¡Qué bueno!",
                      "hasta luego", "genial, gracias"):
            with self.subTest(order):
                self.assertEqual(herramientas.fix_order(self.VOLUME, order), [])

    def test_orders_and_answers_keep_them(self):
        confirm = [{"herramienta": "confirmar_pendiente"}]
        for order, actions in (("sube el volumen", self.VOLUME), ("vale", confirm), ("ok", confirm), ("sí", confirm),
                               ("gracias, y sube el volumen", self.VOLUME)):
            with self.subTest(order):
                self.assertEqual(herramientas.fix_order(actions, order), actions)


class DontShutDownTest(unittest.TestCase):
    """qwen answered "no apagues el ordenador todavía" with confirmar_pendiente 3 of 3 and, on the next run, with
    buenas_noches 3 of 3: either way the panel ended up asking to shut down."""

    def test_any_shutdown_becomes_cancel(self):
        cancel = [{"herramienta": "boton_panel", "id": "cancelshutdown"}]
        for tool in ("buenas_noches", "apagar_en", "confirmar_pendiente"):
            for order in ("no apagues el ordenador todavía", "No, no lo apagues", "espera, no quiero que apagues"):
                with self.subTest(tool=tool, order=order):
                    self.assertEqual(herramientas.fix_order([{"herramienta": tool, "segundos": 1800}], order), cancel)

    def test_other_actions_and_orders_are_kept(self):
        music = [{"herramienta": "musica", "accion": "pausar"}]
        self.assertEqual(herramientas.fix_order(music, "no apagues el ordenador y pausa la música"), music)
        off = [{"herramienta": "apagar_en", "segundos": 1800}]
        self.assertEqual(herramientas.fix_order(off, "apaga el pc en media hora"), off)


class DontShutDownRemindersTest(unittest.TestCase):
    def test_reminders_are_not_cancelled_unless_named(self):
        cancel = [{"herramienta": "boton_panel", "id": "cancelshutdown"}]
        rem = [{"herramienta": "cancelar_recordatorios"}]
        self.assertEqual(herramientas.fix_order(rem, "no apagues el ordenador todavía"), cancel)
        self.assertEqual(herramientas.fix_order(rem, "no apagues el pc pero borra las alarmas"), rem)


class NeedsInternetTest(unittest.TestCase):
    """qwen sometimes says it has to look something up and calls nothing, or says nothing at all; Claude takes those."""

    def test_says_it_must_search_or_says_nothing(self):
        for reply in ("Para saber quién ganó el partido del Betis de ayer, necesito buscar esa información.",
                      "Buscando la información sobre el resultado.", "Tendría que consultarlo en internet.", "", "  "):
            with self.subTest(reply):
                self.assertTrue(herramientas.needs_internet({"respuesta": reply, "acciones": []}))

    def test_an_answer_or_an_action_stays_local(self):
        self.assertFalse(herramientas.needs_internet({"respuesta": "¡Hola! ¿En qué te ayudo?", "acciones": []}))
        self.assertFalse(herramientas.needs_internet({"respuesta": "Buscando en YouTube.",
                                                 "acciones": [{"herramienta": "poner_video"}]}))


class ClaimsDoneTest(unittest.TestCase):
    """The local model answers "He subido el volumen" with no action in 1 order in 8 (bench): nothing was done."""

    def test_claim_without_action_goes_to_claude(self):
        for reply in ("He subido el volumen diez puntos.", "He bajado un poco el volumen.", "Bajo el volumen diez puntos.",
                      "Hecho.", "Vale, he puesto la canción anterior.", "De acuerdo, voy a poner la canción anterior."):
            with self.subTest(reply):
                self.assertTrue(herramientas.claims_done({"respuesta": reply, "acciones": []}))

    def test_claim_with_action_or_plain_answer_stays_local(self):
        action = [{"herramienta": "volumen_general"}]
        self.assertFalse(herramientas.claims_done({"respuesta": "He subido el volumen.", "acciones": action}))
        for reply in ("¡Hola! ¿En qué te ayudo?", "El volumen está bajo, ¿lo subo?", "Ja, sí.", ""):
            with self.subTest(reply):
                self.assertFalse(herramientas.claims_done({"respuesta": reply, "acciones": []}))


class BareNumberIsMinutesTest(unittest.TestCase):
    """After "recuérdame en 10 minutos sacar la pizza", "mejor en 20" came back as 20 seconds 1 time in 3."""

    def remind(self, seconds, order):
        return herramientas.fix_order([{"herramienta": "recordatorio", "segundos": seconds, "texto": "pizza"}], order)

    def test_a_number_without_unit_is_minutes(self):
        self.assertEqual(self.remind(20, "mejor en 20")[0]["segundos"], 1200)
        self.assertEqual(self.remind(5, "avísame en 5")[0]["segundos"], 300)

    def test_a_said_unit_or_converted_value_is_kept(self):
        self.assertEqual(self.remind(20, "mejor en 20 segundos")[0]["segundos"], 20)
        self.assertEqual(self.remind(1200, "mejor en 20")[0]["segundos"], 1200)
        self.assertEqual(self.remind(7200, "en 2 horas")[0]["segundos"], 7200)
        self.assertEqual(self.remind(90, "en 90 seg")[0]["segundos"], 90)


class StopWordTest(unittest.TestCase):
    """Idea from Freefall (is_stop): a whole order that only says stop stops, without the model. qwen took "basta" for
    buenas_noches 1 in 3 and "cállate" for private mode 3 in 3; "vale, para ya" confirmed what was pending."""

    def test_stop_orders_only_hush(self):
        for said in ("basta", "¡Basta ya, Jarvis!", "cállate", "calla", "cállate ya", "ya vale", "deja de hablar"):
            with self.subTest(said):
                self.assertEqual(reglas.quick(said, {}), {"do": "hush"})

    def test_orders_with_more_still_go_on(self):
        for said in ("para la música", "pausa", "para el temporizador", "basta de música, pon noticias", "calla el micro"):
            with self.subTest(said):
                self.assertNotEqual(reglas.quick(said, {}), {"do": "hush"})

    def test_a_stop_is_not_a_yes(self):
        for said in ("vale, para ya", "vale para", "basta", "cállate"):
            with self.subTest(said):
                self.assertFalse(frases.is_yes(said))
        self.assertTrue(frases.is_yes("vale"))
