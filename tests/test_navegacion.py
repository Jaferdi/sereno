import os
import sys
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aislado  # noqa: E402,F401  (sets up Sereno with a temporary data folder and config)
from sereno.asistente import reglas  # noqa: E402
from sereno.asistente import cerebro  # noqa: E402
from sereno.voz import escucha  # noqa: E402
from sereno.voz import microfono  # noqa: E402
from sereno import acciones  # noqa: E402
from sereno import app  # noqa: E402
from sereno.asistente import ordenes  # noqa: E402
from sereno.voz import puente  # noqa: E402
from sereno.windows import ventanas  # noqa: E402


class NavRuleTest(unittest.TestCase):
    def nav(self, text):
        intent = reglas.quick(text, {})
        return (intent["key"], intent.get("count", 1)) if intent and intent.get("do") == "nav" else None

    def test_short_moves(self):
        cases = {"Baja.": ("pagina_abajo", 1), "bajar": ("pagina_abajo", 1), "Subir.": ("pagina_arriba", 1), "más abajo": ("pagina_abajo", 1), "Sube": ("pagina_arriba", 1),
                 "baja un poco": ("abajo", 1), "Sube un poco más.": ("arriba", 1), "abajo del todo": ("final", 1),
                 "vuelve arriba del todo": ("principio", 1), "Vuelve atrás.": ("atras", 1), "atrás": ("atras", 1),
                 "adelante": ("adelante", 1), "recarga la página": ("recargar", 1), "nueva pestaña": ("nueva_pestana", 1),
                 "siguiente pestaña": ("pestana_siguiente", 1), "pestaña anterior": ("pestana_anterior", 1),
                 "Oye, baja por favor": ("pagina_abajo", 1), "Venga, atrás un poco": ("atras", 1),
                 "Porfa, página antes.": ("atras", 1), "Atrás, que no sé qué he hecho": ("atras", 1),
                 "vuelve a la página anterior": ("atras", 1)}
        for text, want in cases.items():
            self.assertEqual(self.nav(text), want, text)

    def test_repeated_word_moves_that_many_times(self):
        self.assertEqual(self.nav("Baja, baja, baja."), ("pagina_abajo", 3))
        self.assertEqual(self.nav("baja baja baja baja baja baja baja"), ("pagina_abajo", 5))
        self.assertEqual(self.nav("sube un poco, sube un poco"), ("arriba", 2))
        self.assertIsNone(self.nav("recarga, recarga"))  # reloading a gun, not the page
        self.assertEqual(self.nav("Bajar un poco."), ("abajo", 1))  # how Parakeet often writes it

    def test_longer_orders_are_not_moves(self):
        for text in ("baja el volumen", "baja spotify", "sube a por la cena", "baja a comprar pan",
                     "abre una nueva pestaña con youtube", "vuelve a poner la canción", "más"):
            self.assertIsNone(self.nav(text), text)
        self.assertEqual(reglas.quick("baja el volumen", {})["do"], "volume")

    def test_baja_means_the_volume_unless_a_page_is_in_front(self):
        # "Jarvis, baja" with a game or Spotify in front lowered the volume before; it still goes to the model.
        away = {"reading": False}
        for text in ("baja", "baja un poco", "sube", "súbele un poco"):
            self.assertIsNone(reglas.quick(text, away), text)
        for text in ("más abajo", "atrás", "nueva pestaña", "abajo del todo"):
            self.assertEqual(reglas.quick(text, away)["do"], "nav", text)


class NavExecuteTest(unittest.TestCase):
    def setUp(self):
        self.pressed = []
        self.old = ventanas.press, app.GAME.on
        ventanas.press = lambda *vks: self.pressed.append(vks)

    def tearDown(self):
        ventanas.press, app.GAME.on = self.old

    def test_moves_press_keys_and_say_nothing(self):
        result = acciones.run({"do": "nav", "key": "pagina_abajo", "count": 3})
        self.assertEqual(result["reply"], "")
        self.assertTrue(result["quiet"])
        self.assertEqual(self.pressed, [(0x22,)] * 3)

    def test_never_types_into_a_game(self):
        app.GAME.on = True
        result = acciones.run({"do": "nav", "key": "pagina_abajo"})
        self.assertEqual(self.pressed, [])
        self.assertFalse(result.get("quiet"))
        self.assertTrue(result["reply"])


class QuietBrainTest(unittest.TestCase):
    def brain(self, acciones, run_intent=lambda intent: "Abriendo YouTube."):
        brain = cerebro.Brain("m", run_intent, lambda intent: None, lambda: "", lambda line: None, ".")
        brain._think = lambda ctx, prompt: ({"structured_output": {"respuesta": "Te abro YouTube.",
                                                                   "acciones": acciones}}, "claude")
        return brain.ask("abre youtube", {}, "situación")

    def test_opening_a_web_is_done_quietly(self):
        result = self.brain([{"herramienta": "abrir_web", "consulta": "youtube"}])
        self.assertEqual(result["reply"], "")
        self.assertTrue(result["quiet"])

    def test_a_failure_is_still_spoken(self):
        def boom(intent):
            raise OSError("no")
        result = self.brain([{"herramienta": "abrir_web", "consulta": "youtube"}], boom)
        self.assertTrue(result["reply"])
        self.assertFalse(result.get("quiet"))

    def test_answers_are_still_spoken(self):
        result = self.brain([{"herramienta": "abrir_web", "consulta": "youtube"},
                             {"herramienta": "tiempo", "ciudad": None, "dia": "hoy"}])
        self.assertFalse(result.get("quiet"))


class NavWindowTest(unittest.TestCase):
    """After a quiet move, short moves follow without the wake word; anything else said then is not an order."""

    def setUp(self):
        self.voice = puente.Voice()
        self.voice._log = lambda line: None
        self.spoken, self.beeps, self.opened, self.asked = [], [], [], []
        self.voice.say = lambda text: self.spoken.append(text) or {}
        self.voice._beep = self.beeps.append
        self.voice.listener = type("L", (), {"listen_now": lambda s, *a, **k: self.opened.append((a, k)),
                                             "woke": False})()
        self.voice.conv_until = time.time() + 30
        self.old_ask = ordenes.ask
        ordenes.ask = lambda text, **kw: self.asked.append(text) or self.result
        self.result = {"reply": "", "ok": True, "quiet": True}

    def tearDown(self):
        ordenes.ask = self.old_ask

    def test_a_quiet_move_chimes_and_opens_the_window(self):
        self.voice._command(["baja"])
        self.assertEqual(self.spoken, [])
        self.assertEqual(self.beeps, ["ok"])
        self.assertEqual(len(self.opened), 1)
        self.assertTrue(self.opened[0][1].get("followup") or self.opened[0][0][2])

    def test_chat_in_the_window_is_ignored(self):
        self.voice._command(["baja"])
        self.voice._command(["madre mía chico qué partida"])
        self.assertEqual(self.asked, ["baja"])

    def test_moves_keep_coming_in_the_window(self):
        self.voice._command(["baja"])
        self.voice._command(["sube un poco"])
        self.voice._command(["más"])
        self.assertEqual(self.asked, ["baja", "sube un poco", "sube un poco"])
        self.assertEqual(len(self.opened), 3)

    def test_noise_in_another_alphabet_after_a_reply_is_not_an_order(self):
        # Right after «Sigo con ello…» a noise came out as «tři», went to Claude and he asked what it meant.
        self.voice._command(["tři"])
        self.voice._command(["sí"])
        self.assertEqual(self.asked, ["sí"])

    def test_wake_word_in_the_window_is_a_normal_order(self):
        self.voice._command(["baja"])
        self.voice.listener.woke = True
        self.voice._command(["abre la carpeta de descargas"])
        self.assertEqual(self.asked, ["baja", "abre la carpeta de descargas"])

    def test_no_window_while_playing(self):
        old = app.GAME.on
        app.GAME.on = True
        try:
            self.voice._command(["abre youtube"])
        finally:
            app.GAME.on = old
        self.assertEqual(self.opened, [])

    def test_the_window_ends_a_move_without_waiting_for_the_long_pause(self):
        self.voice._command(["baja"])
        eager = self.opened[0][1].get("eager")
        self.assertTrue(eager("baja un poco"))
        self.assertFalse(eager("madre mía"))

    def test_a_spoken_reply_opens_no_window(self):
        self.result = {"reply": "Estás jugando; no toco el teclado.", "ok": False}
        self.voice._command(["baja"])
        self.assertEqual(self.opened, [])
        self.assertEqual(self.beeps, [])
        self.assertFalse(self.voice.nav_turn)


class EagerEndTest(unittest.TestCase):
    """The listener waits ORDER_PAUSE_CHUNKS of silence to close an order; in the move window, a transcription that
    already reads as a move ends the turn sooner."""

    def run_listener(self, eager, said="baja"):
        commands = []
        listener = escucha.Listener(lambda f: None, commands.append, lambda f: None, transcribe=lambda pcm: said)
        listener.listen_now(0, 8, followup=True, eager=eager)
        loud = b"\x00\x40" * (microfono.CHUNK // 2)
        chunks = [b"\0" * microfono.CHUNK] + [loud] * 5 + [b"\0" * microfono.CHUNK] * (escucha.ORDER_PAUSE_CHUNKS - 2)
        reads = iter(range(len(chunks)))
        listener.enabled = lambda: next(reads, None) is not None

        def read():
            time.sleep(0.02)
            return chunks.pop(0) if chunks else b"\0" * microfono.CHUNK
        listener._loop(types.SimpleNamespace(heard=lambda pcm: False, reset=lambda: None), types.SimpleNamespace(read=read))
        return commands

    def test_a_move_ends_the_turn_before_the_long_pause(self):
        self.assertEqual(self.run_listener(lambda text: text == "baja"), [["baja"]])

    def test_without_eager_it_waits(self):
        self.assertEqual(self.run_listener(None), [])

    def test_an_order_that_is_not_a_move_waits(self):
        self.assertEqual(self.run_listener(lambda text: reglas.nav(reglas.clean(text)) is not None, "abre youtube"), [])


class EmptyFollowupTest(unittest.TestCase):
    """22:33: the move window heard nothing and its silence replaced the recording of the order before it."""

    def test_an_empty_follow_up_keeps_the_last_recording(self):
        saved = []
        listener = escucha.Listener(lambda f: None, lambda t: None, lambda f: None)
        listener._save_audio = lambda: saved.append(True)
        listener.followup = True
        listener._finish()
        self.assertEqual(saved, [])
        listener.followup = False
        listener._finish()
        self.assertEqual(saved, [True])



if __name__ == "__main__":
    unittest.main()
