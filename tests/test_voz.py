import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.voz import habla  # noqa: E402
import aislado  # noqa: E402,F401  (sets up Sereno with a temporary data folder)
from sereno import acciones  # noqa: E402
from sereno import app  # noqa: E402
from sereno.acciones import confirmar  # noqa: E402
from sereno.asistente import ordenes  # noqa: E402
from sereno.voz import puente  # noqa: E402
from sereno.windows import archivos  # noqa: E402
from sereno.windows import audio  # noqa: E402
from sereno.windows import ventanas  # noqa: E402


class SentencesTest(unittest.TestCase):
    def test_splits_at_sentence_ends_only(self):
        self.assertEqual(habla.sentences("Buenos días. Hoy tienes dentista a las 17:30. ¿Te lo recuerdo?  Vale…  Hecho"),
                         ["Buenos días.", "Hoy tienes dentista a las 17:30.", "¿Te lo recuerdo?", "Vale…", "Hecho"])
        self.assertEqual(habla.sentences("Volumen al 70%."), ["Volumen al 70%."])
        self.assertEqual(habla.sentences("  "), [])

    def test_long_sentences_split_at_commas(self):
        # Kokoro makes ~55 characters/s and reads ~16: a long second sentence left 1.4 s of silence after a short first.
        long = ("Hoy tienes dentista a las cinco de la tarde y dos correos importantes, uno de una empresa que te ha "
                "contestado sobre la oferta, y otro del banco.")
        parts = habla.sentences("Buenos días. " + long)
        self.assertEqual(parts[0], "Buenos días.")
        self.assertEqual(" ".join(parts[1:]), long)
        self.assertTrue(all(len(p) <= 80 for p in parts), parts)
        self.assertEqual(habla.sentences("Vale, hecho."), ["Vale, hecho."])


class StreamTest(unittest.TestCase):
    """The PC voice starts on the first sentence while the rest is still being made."""

    def setUp(self):
        self.voice = puente.Voice()
        self.made, self.played = [], []
        self.voice.speaker = self.fake_kokoro
        self.voice._play = lambda wav: self.played.append(wav.decode())
        self.voice._log = lambda line: None
        self.old = dict(app.CONFIG)
        app.CONFIG["pc_voice"] = True

    def tearDown(self):
        app.CONFIG.clear()
        app.CONFIG.update(self.old)

    def fake_kokoro(self, text):
        self.made.append(text)
        return text.encode(), 0.2

    def wait_played(self, n):
        until = time.time() + 2
        while len(self.played) < n and time.time() < until:
            time.sleep(0.01)

    def test_first_sentence_plays_before_the_rest_is_made(self):
        out = self.voice.say("Uno. Dos dos. Tres tres tres.")
        self.assertEqual(self.played, ["Uno."])
        self.assertEqual(self.made[0], "Uno.")
        self.assertTrue(out["pc"])
        self.assertAlmostEqual(out["dur"], round(0.2 + len("Dos dos. Tres tres tres.") / 16.0, 1))
        self.wait_played(3)
        self.assertEqual(self.played, ["Uno.", "Dos dos.", "Tres tres tres."])

    def test_wake_word_cuts_the_rest(self):
        self.voice.say("Uno. Dos. Tres.")
        with self.voice.lock:
            self.voice.hush += 1
        time.sleep(0.6)
        self.assertEqual(self.played, ["Uno."])

    def test_a_new_reply_cuts_the_old_one(self):
        self.voice.say("Uno. Dos. Tres.")
        self.voice.say("Otra.")
        time.sleep(0.6)
        self.assertEqual(self.played, ["Uno.", "Otra."])

    def test_without_pc_voice_the_phone_gets_the_whole_clip(self):
        app.CONFIG["pc_voice"] = False
        out = self.voice.say("Uno. Dos.")
        self.assertEqual(self.made, ["Uno. Dos."])
        self.assertEqual(self.played, [])
        self.assertIn("audio", out)


if __name__ == "__main__":
    unittest.main()


class BargeServerTest(unittest.TestCase):
    """Talking over Jarvis only cuts him when he can't hear himself: PC voice on a headset, or forced in the config."""

    def setUp(self):
        self.voice = puente.Voice()
        self.voice._log = lambda line: None
        self.old = dict(app.CONFIG)
        self.old_devices = audio.output_devices
        app.CONFIG.update(pc_voice=True)
        app.CONFIG.pop("cortar_hablando", None)

    def tearDown(self):
        app.CONFIG.clear()
        app.CONFIG.update(self.old)
        audio.output_devices = self.old_devices

    def output(self, label):
        audio.output_devices = lambda: [{"label": "Altavoces", "default": False}, {"label": label, "default": True}]

    def test_headset_or_speakers(self):
        app.CONFIG["cortar_hablando"] = "auto"
        for label, can in (("HyperX Cloud Stinger Core", True), ("Auriculares (Realtek)", True),
                           ("LG FHD", False), ("Altavoces (Realtek)", False)):
            with self.subTest(label):
                self.output(label)
                self.voice.headset = self.voice._headset()
                self.voice.speak_until = time.time() + 5
                self.assertEqual(self.voice._can_be_cut(), can)

    def test_config_forces_it_and_silence_means_no(self):
        self.output("LG FHD")
        self.voice.headset = self.voice._headset()
        self.voice.speak_until = time.time() + 5
        app.CONFIG["cortar_hablando"] = True
        self.assertTrue(self.voice._can_be_cut())
        app.CONFIG["cortar_hablando"] = False
        self.voice.headset = True
        self.assertFalse(self.voice._can_be_cut())
        app.CONFIG.pop("cortar_hablando")
        self.voice.speak_until = 0
        self.assertFalse(self.voice._can_be_cut())
        self.voice.speak_until = time.time() + 5
        app.CONFIG["pc_voice"] = False  # the phone speaks, and the room's microphone may hear it
        self.assertFalse(self.voice._can_be_cut())

    def test_barge_hushes(self):
        self.voice.speak_until, hush = time.time() + 5, self.voice.hush
        app.CONFIG["pc_voice"] = False  # no winsound in the test
        self.voice._barge()
        self.assertEqual(self.voice.hush, hush + 1)
        self.assertEqual(self.voice.speak_until, 0.0)


class VoiceModelTest(unittest.TestCase):
    def test_the_int8_voice_is_used_when_it_is_there(self):
        # int8 keeps ~124 MB after speaking against ~537 MB for the full model with onnxruntime's arena.
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            open(os.path.join(root, "kokoro-v1.0.onnx"), "w").close()
            self.assertEqual(os.path.basename(habla.voice_model(root)), "kokoro-v1.0.onnx")
            open(os.path.join(root, "kokoro-v1.0.int8.onnx"), "w").close()
            self.assertEqual(os.path.basename(habla.voice_model(root)), "kokoro-v1.0.int8.onnx")


class AppOrWebTest(unittest.TestCase):
    """Asked to open something, the panel uses whichever side the PC has: the installed app, else the website."""

    def run_intent(self, intent, programs):
        opened = []
        programs = {name: "shell:AppsFolder\\" + app for name, app in programs.items()}
        with mock.patch.object(archivos, "programs", return_value=programs), \
                mock.patch.object(ventanas, "list_windows", return_value=[]), \
                mock.patch.object(os, "startfile", side_effect=opened.append):
            reply = acciones.run(intent)["reply"]
        return reply, opened

    def test_a_site_opens_its_app_when_installed(self):
        reply, opened = self.run_intent({"do": "web", "site": "WhatsApp"}, {"WhatsApp": "5319275A.WhatsApp!App"})
        self.assertEqual(opened, ["shell:AppsFolder\\5319275A.WhatsApp!App"])
        self.assertEqual(reply, "Abriendo WhatsApp.")

    def test_a_site_address_opens_its_app_when_installed(self):
        # "Abre WhatsApp de escritorio" reached here as "web.whatsapp.com" and opened the browser.
        _, opened = self.run_intent({"do": "web", "site": "web.whatsapp.com"}, {"WhatsApp": "5319275A.WhatsApp!App"})
        self.assertEqual(opened, ["shell:AppsFolder\\5319275A.WhatsApp!App"])
        _, opened = self.run_intent({"do": "web", "site": "marca.com"}, {"WhatsApp": "5319275A.WhatsApp!App"})
        self.assertEqual(opened, ["https://marca.com"])

    def test_a_program_that_is_gone_is_not_opened_nor_mistaken_for_another(self):
        # Uninstalled, Discord left its shortcut behind: opening it, Windows asked whether to delete it and the order
        # hung until someone answered; without it in the list, the closest name was RSCode.
        listed = json.dumps([dict(item, From="AppsFolder") for item in (
            {"Name": "Discord", "AppID": "Discord", "Target": r"C:\nada\Discord.exe"},
            {"Name": "RSCode", "AppID": "RSCode", "Target": sys.executable},
            {"Name": "Portal", "AppID": "Portal", "Target": "steam://rungameid/400"},
            {"Name": "WhatsApp", "AppID": "W!App", "Target": None})]).encode()
        opened = []
        with mock.patch.dict(archivos._APPS, {"at": 0.0, "list": {}}), \
                mock.patch.object(subprocess, "run", return_value=mock.Mock(stdout=listed)), \
                mock.patch.object(archivos, "_uninstall_list", return_value=[]), \
                mock.patch.object(ventanas, "list_windows", return_value=[]), \
                mock.patch.object(os, "startfile", side_effect=opened.append):
            self.assertEqual(sorted(archivos.programs()), ["Portal", "RSCode", "WhatsApp"])
            for intent in ({"do": "files", "op": "abrir_programa", "nombre": "Discord"},
                           {"do": "web", "site": "Discord"}):
                reply = acciones.run(intent)["reply"]
                self.assertEqual((reply, opened.pop()), (reply, "https://discord.com/app"))
        self.assertEqual(opened, [])

    def test_a_site_opens_in_the_browser_without_its_app(self):
        _, opened = self.run_intent({"do": "web", "site": "WhatsApp"}, {})
        self.assertEqual(opened, ["https://web.whatsapp.com"])

    def test_a_program_that_is_not_installed_opens_its_website(self):
        reply, opened = self.run_intent({"do": "files", "op": "abrir_programa", "nombre": "WhatsApp"}, {})
        self.assertEqual(opened, ["https://web.whatsapp.com"])
        self.assertEqual(reply, "No tienes WhatsApp instalado; te abro la web.")

    def test_an_unknown_program_still_says_it_is_not_there(self):
        with self.assertRaises(ValueError):
            self.run_intent({"do": "files", "op": "abrir_programa", "nombre": "Fotochop raro"}, {})


class HushTest(unittest.TestCase):
    def test_hush_drops_the_pending_confirmation_and_says_nothing(self):
        confirmar.PENDING.update(token="t", intent={"do": "shutdown_in", "seconds": 1800}, until=time.time() + 60)
        self.assertEqual(acciones.run({"do": "hush"})["reply"], "")
        self.assertIsNone(confirmar.PENDING["intent"])
        self.assertEqual(confirmar.confirm_pending(), "No hay nada pendiente de confirmar.")


class FollowupTest(unittest.TestCase):
    """Listening without the wake word after a reply sent friends' chat to the brain as orders ("madre mía chico")."""

    def setUp(self):
        self.voice = puente.Voice()
        self.voice._log = lambda line: None
        self.voice.say = lambda text: {}
        self.opened = []
        self.voice.listener = type("L", (), {"listen_now": lambda s, *a, **k: self.opened.append(a)})()
        self.voice.conv_until = time.time() + 30
        self.old_ask = ordenes.ask

    def tearDown(self):
        ordenes.ask = self.old_ask

    def reply(self, result):
        ordenes.ask = lambda text, **kw: result
        self.voice._command(["lo que sea"])
        return self.opened

    def test_a_plain_reply_needs_the_wake_word_again(self):
        self.assertEqual(self.reply({"reply": "He bajado el volumen al 20%."}), [])

    def test_a_question_waits_for_the_answer(self):
        self.assertEqual(len(self.reply({"reply": "¿A quién se lo mando?"})), 1)

    def test_a_confirmation_waits_for_the_answer(self):
        self.assertEqual(len(self.reply({"reply": "Voy a apagar el PC. Dime sí para hacerlo.", "confirm": "t"})), 1)

    def test_an_order_is_only_done_in_its_pause_when_he_was_called(self):
        with mock.patch.object(ordenes, "think_ahead") as ahead, mock.patch.object(app, "BRAIN", mock.Mock()):
            for self.voice.listener.followup in (False, True):
                self.voice._early("sube el volumen")
        self.assertEqual([call.kwargs["act"] for call in ahead.call_args_list], [True, False])

    def test_talking_over_him_does_not_cut_by_default(self):
        self.voice.headset, self.voice.speak_until = True, time.time() + 5
        old = dict(app.CONFIG)
        app.CONFIG.pop("cortar_hablando", None)
        app.CONFIG["pc_voice"] = True
        try:
            self.assertFalse(self.voice._can_be_cut())
        finally:
            app.CONFIG.clear()
            app.CONFIG.update(old)


class TranscribeTest(unittest.TestCase):
    """Parakeet transcribes; what it wrote for an installed name is fixed before the brain sees it."""

    def setUp(self):
        import tempfile
        from sereno.asistente import nombres
        self.dir = tempfile.TemporaryDirectory()
        self.voice = puente.Voice()
        self.voice.names = nombres.Names(os.path.join(self.dir.name, "nombres.json"))
        self.voice.names.add("Wallpaper Engine", ["white paper en cine"])

    def tearDown(self):
        self.dir.cleanup()

    def test_parakeet_text_comes_corrected(self):
        self.voice.stt = type("P", (), {"model": object(), "status": "listo",
                                        "__call__": lambda s, pcm: "Abre white paper en cine."})()
        self.assertEqual(self.voice._transcribe(b"\0\0"), "Abre Wallpaper Engine.")

    def test_without_parakeet_whisper_takes_over(self):
        self.voice.stt = type("P", (), {"model": None, "status": "no disponible: falta onnx_asr"})()
        self.voice.whisper = lambda pcm, prompt: "abre white paper en cine"
        self.assertEqual(self.voice._transcribe(b"\0\0"), "abre Wallpaper Engine")
