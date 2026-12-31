"""The local model starts on an order in the pause that ends it: 0.7 s that used to go by before anyone thought."""
import os
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aislado  # noqa: E402,F401
from sereno import acciones, app  # noqa: E402
from sereno.asistente import cerebro, herramientas, ordenes  # noqa: E402
from sereno.voz import escucha, microfono, transcripcion  # noqa: E402
from test_escucha import LOUD, QUIET, run_loop  # noqa: E402


class PauseTest(unittest.TestCase):
    def test_the_text_is_handed_over_while_the_pause_is_still_waited_out(self):
        got = []
        done = threading.Event()
        early = transcripcion.Early(lambda pcm: "sube el volumen", -70, lambda text: (got.append(text), done.set()))
        for chunk in [LOUD] * 3 + [QUIET] * early.PAUSE_CHUNKS:
            early.feed(chunk, lambda: b"")
        self.assertTrue(done.wait(2))
        self.assertEqual(got, ["sube el volumen"])
        self.assertLess(early.PAUSE_CHUNKS, escucha.ORDER_PAUSE_CHUNKS)

    def test_the_order_is_not_closed_while_it_is_being_acted_on(self):
        # Transcribed late, with the PC busy, it was carried out here and there at once: "siguiente" skipped two songs.
        acted = []
        early = transcripcion.Early(lambda pcm: "siguiente canción", -70,
                                    lambda text: (time.sleep(0.05), acted.append(text)))
        for chunk in [LOUD] * 3 + [QUIET] * early.PAUSE_CHUNKS:
            early.feed(chunk, lambda: b"")
        self.assertEqual((early.take(), acted), ("siguiente canción", ["siguiente canción"]))

    def test_talking_again_meanwhile_keeps_it_back(self):
        got, hearing, talked = [], threading.Event(), threading.Event()

        def transcribe(pcm):
            hearing.set()
            talked.wait(2)
            return "sube"
        early = transcripcion.Early(transcribe, -70, got.append)
        for chunk in [LOUD] * 3 + [QUIET] * early.PAUSE_CHUNKS:
            early.feed(chunk, lambda: b"")
        self.assertTrue(hearing.wait(2))
        early.feed(LOUD, lambda: b"")
        talked.set()
        self.assertIsNone(early.take())
        self.assertEqual(got, [])

    def test_the_listener_hands_over_the_order_without_the_wake_word(self):
        early, orders, seen = [], [], threading.Event()

        def on_early(text):
            early.append(text)
            seen.set()

        def command(texts):
            seen.wait(2)
            orders.append((list(early), texts))
        listener = escucha.Listener(lambda f: None, command, lambda f: None, on_early=on_early,
                                   transcribe=lambda pcm: "Jarvis, pon la música")
        run_loop(listener, [b"J" * microfono.CHUNK] + [LOUD] * 5 + [QUIET] * 10)
        self.assertEqual(orders, [(["pon la música"], ["pon la música"])])


class AheadTest(unittest.TestCase):
    def setUp(self):
        self.asked, self.done, self.written = [], [], {}
        self.brain = cerebro.Brain("m", lambda intent: self.done.append(intent) or "", lambda intent: None, lambda: "",
                                   lambda line: None, ".", local_model="q")
        self.brain.claude_off = True
        for name, fake in (("llm_text", self.model), ("loaded_models", lambda url: {})):
            patch = mock.patch.object(cerebro, name, side_effect=fake)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(self.brain, "_pin")
        patch.start()
        self.addCleanup(patch.stop)

    def model(self, url, model, messages, temperature, max_tokens, timeout, on_text=lambda piece: None):
        order = messages[1]["content"].rsplit("Orden: ", 1)[1]
        self.asked.append(order)
        text = self.written.get(order, "volumen_general(nivel=30)")
        if isinstance(text, Exception):
            raise text
        for i in range(0, len(text), 4):
            on_text(text[i:i + 4])
        return text, {}

    def test_the_answer_is_there_when_the_order_is_over(self):
        self.brain.think_ahead("ponlo al 30", {}, "situación")
        self.assertEqual(self.done, [])
        result = self.brain.ask("ponlo al 30", {}, "situación")
        self.assertEqual((self.asked, self.done), (["ponlo al 30"], [{"do": "volume", "level": 30}]))
        self.assertTrue(result["ok"])
        self.brain.ask("ponlo al 30", {}, "situación")
        self.assertEqual(self.asked, ["ponlo al 30"] * 2)  # asked again, it is thought again

    def test_an_order_that_went_on_is_thought_whole(self):
        self.brain.think_ahead("abre Discord", {}, "situación")
        self.brain.ask("abre Discord y ponlo al 30", {}, "situación")
        self.assertEqual(self.asked[-1], "abre Discord y ponlo al 30")
        self.assertEqual(self.done, [{"do": "volume", "level": 30}])

    def test_a_reply_is_still_said_sentence_by_sentence(self):
        self.written["cuéntame algo"] = "Los pulpos tienen tres corazones. Y sangre azul."
        said = []
        self.brain.think_ahead("cuéntame algo", {}, "situación")
        result = self.brain.ask("cuéntame algo", {}, "situación", on_sentence=said.append)
        self.assertEqual(said, ["Los pulpos tienen tres corazones.", "Y sangre azul."])
        self.assertEqual(result["spoken"], " ".join(said))

    def test_its_failure_goes_to_claude_like_any_other(self):
        self.written["ponlo al 30"] = RuntimeError("ocupado")
        self.brain.claude_off = False
        self.brain._call = lambda system, schema, prompt: {"structured_output": {"respuesta": "Vale.", "acciones": []}}
        self.brain.think_ahead("ponlo al 30", {}, "situación")
        self.assertEqual(self.brain.ask("ponlo al 30", {}, "situación")["reply"], "Vale.")

    def test_nothing_is_thought_without_the_local_model_or_during_another_order(self):
        self.brain.use_local = lambda: False
        self.brain.think_ahead("ponlo al 30", {}, "situación")
        self.brain.use_local = lambda: True
        with self.brain.lock:
            self.brain.think_ahead("ponlo al 30", {}, "situación")
        self.assertIsNone(self.brain.ahead)
        self.assertEqual(self.asked, [])


class OrderTest(unittest.TestCase):
    def test_only_what_the_rules_leave_to_the_model(self):
        ctx = {"games": [], "apps": [], "devices": [], "actions": []}
        with mock.patch.object(ordenes, "assistant_context", return_value=ctx), \
                mock.patch.object(ordenes, "situation", return_value=""), \
                mock.patch.object(app, "BRAIN", mock.Mock()) as brain:
            for text in ("sube el volumen", "sí", "no"):
                ordenes.think_ahead(text)
            brain.think_ahead.assert_not_called()
            ordenes.think_ahead("pon algo tranquilo")
            brain.think_ahead.assert_called_once_with("pon algo tranquilo", ctx, "")


class DoneInThePauseTest(unittest.TestCase):
    """What the rules know and does no harm is not kept waiting for the pause to end the order."""
    CTX = {"games": [{"appid": "1", "name": "Rocket League"}], "programs": ["Spotify", "Discord"], "apps": [],
           "devices": [], "actions": []}

    def setUp(self):
        self.done, self.brain, self.level = [], mock.Mock(), 40
        self.brain.ask.side_effect = self.answer
        names = ("volume", "files", "game", "window", "action", "time", "play", "web")
        fakes = {name: (lambda intent: self.done.append(dict(intent)), False) for name in names}
        fakes["volume"] = self.volume, False
        for patch in (mock.patch.object(ordenes, "assistant_context", return_value=self.CTX),
                      mock.patch.object(ordenes, "situation", return_value=""),
                      mock.patch.object(app, "BRAIN", self.brain), mock.patch.dict(acciones._REGISTRY, fakes),
                      mock.patch.object(app, "STATS", mock.Mock())):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(acciones.forget_ahead)

    def volume(self, intent):
        self.done.append(dict(intent))
        self.level = intent["level"] if "level" in intent else self.level + intent["delta"]
        app.STATS.audio = {"volume": self.level}

    def answer(self, text, ctx, situation, alts, on_sentence=None):
        """The model's part, written in the same way as the real one."""
        for tool, args in (("volumen_general", {"cambio": 10}), ("abrir_programa", {"nombre": "Spotify"}),
                           ("poner_musica", {"consulta": "Queen", "que": "artista"})):
            if {"volumen_general": "sube", "abrir_programa": "abre", "poner_musica": "queen"}[tool] in text.lower():
                acciones.run(herramientas.to_intent(tool, args, ctx))
        return {"reply": "Hecho.", "ok": True}

    def did(self):
        return [intent["do"] for intent in self.done]

    def test_it_is_done_once_and_answered_when_the_order_ends(self):
        ordenes.think_ahead("Sube el volumen", act=True)
        self.assertEqual(self.did(), ["volume"])
        ordenes.think_ahead("Sube el volumen", act=True)  # a noise in the pause, and the same words again
        self.assertEqual(ordenes.ask("Sube el volumen.")["reply"], "Subo el volumen.")
        self.assertEqual(self.did(), ["volume"])
        ordenes.ask("Sube el volumen.")  # said a second time it is another order
        self.assertEqual(self.did(), ["volume", "volume"])

    def test_opening_something_is_still_quiet(self):
        ordenes.think_ahead("abre Spotify", act=True)
        self.assertEqual(self.did(), ["files"])
        self.assertTrue(ordenes.ask("abre Spotify")["quiet"])
        self.assertEqual(self.did(), ["files"])

    def test_with_more_to_say_only_the_rest_is_left(self):
        for first, whole, did in (("abre Spotify", "abre Spotify y pon Queen", ["files", "play"]),
                                  ("sube el volumen", "sube el volumen y pon Queen", ["volume", "play"])):
            with self.subTest(whole):
                self.done.clear()
                ordenes.think_ahead(first, act=True)
                ordenes.think_ahead(whole, act=True)
                self.brain.think_ahead.assert_called_with(whole, self.CTX, "")
                ordenes.ask(whole)
                self.assertEqual(self.did(), did)

    def test_the_volume_goes_back_when_the_order_was_for_something_else(self):
        # "baja el volumen… de Spotify" would have turned everything down as well.
        ctx = dict(self.CTX, apps=[{"app": "spotify.exe", "name": "Spotify"}])
        for whole, level in (("baja el volumen de Spotify", 40), ("baja el volumen un poco", 30),
                             ("baja el volumen al 20", 20), ("baja el volumen", 30)):
            with self.subTest(whole), mock.patch.object(ordenes, "assistant_context", return_value=ctx), \
                    mock.patch.dict(acciones._REGISTRY, {"app": (lambda intent: None, False)}):
                self.volume({"level": 40})
                self.brain.ask.side_effect = lambda *a, **k: acciones.run({"do": "volume", "level": 20})
                ordenes.think_ahead("baja el volumen", act=True)
                self.assertEqual(self.level, 30)
                ordenes.ask(whole)
                self.assertEqual(self.level, level)

    def test_the_sound_comes_back_when_only_one_app_was_to_be_silenced(self):
        ctx = dict(self.CTX, apps=[{"app": "discord.exe", "name": "Discord"}])
        with mock.patch.object(ordenes, "assistant_context", return_value=ctx), \
                mock.patch.dict(acciones._REGISTRY, {name: (lambda i: self.done.append(dict(i)), False)
                                                     for name in ("mute", "app")}):
            app.STATS.audio = {"volume": 40, "muted": False}
            ordenes.think_ahead("quita el sonido", act=True)
            self.assertEqual([i["on"] for i in self.done], [True])
            ordenes.ask("quita el sonido de Discord")
        self.assertEqual([(i["do"], i.get("on")) for i in self.done], [("mute", True), ("app", None), ("mute", False)])

    def test_an_order_that_never_came_is_not_taken_back_by_the_next(self):
        self.volume({"level": 40})
        ordenes.think_ahead("sube el volumen", act=True)
        with mock.patch.object(acciones.time, "monotonic", return_value=time.monotonic() + 60):
            ordenes.ask("abre Spotify")
        self.assertEqual(self.level, 50)

    def test_half_a_name_waits_for_the_rest(self):
        # "ábreme el editor… de vídeo" is the Registry Editor when it is cut there.
        ctx = dict(self.CTX, programs=["Editor del Registro", "Bloc de notas"])
        with mock.patch.object(ordenes, "assistant_context", return_value=ctx):
            ordenes.think_ahead("ábreme el editor", act=True)
            self.assertEqual(self.done, [])
            ordenes.think_ahead("ábreme el bloc de notas", act=True)
            self.assertEqual(self.did(), ["files"])

    def test_a_chat_is_opened_in_the_pause(self):
        # What comes after "abre Discord" is done in it anyway; "abre YouTube… y pon gatos" would leave two tabs.
        with mock.patch.object(ordenes, "assistant_context", return_value=dict(self.CTX, programs=[])):
            ordenes.think_ahead("abre YouTube", act=True)
            self.assertEqual(self.done, [])
            ordenes.think_ahead("abre Discord", act=True)
            self.assertEqual(self.did(), ["web"])

    def test_what_cannot_wait_to_be_sure_waits(self):
        for order in ("cierra Discord", "abre Rocket League", "bloquea el pc", "qué hora es"):
            with self.subTest(order):
                self.done.clear()
                ordenes.think_ahead(order, act=True)
                self.assertEqual(self.done, [])
                ordenes.ask(order)
                self.assertEqual(len(self.done), 1)

    def test_only_when_jarvis_was_called(self):
        # A turn opened by a question of his hears whatever is said in the room.
        ordenes.think_ahead("sube el volumen")
        self.assertEqual(self.done, [])

    def test_what_fails_there_fails_again_where_it_is_told(self):
        def broken(intent):
            raise OSError("sin altavoces")
        with mock.patch.dict(acciones._REGISTRY, {"volume": (broken, False)}):
            ordenes.think_ahead("sube el volumen", act=True)
            with self.assertRaisesRegex(OSError, "sin altavoces"):
                ordenes.ask("sube el volumen")


if __name__ == "__main__":
    unittest.main()
