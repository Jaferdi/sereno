import copy
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aislado  # noqa: E402,F401  (sets up Sereno with a temporary data folder and config)
from sereno import ajustes, app, config, rutas  # noqa: E402
from sereno.windows import arranque  # noqa: E402


class AjustesTest(unittest.TestCase):
    def setUp(self):
        self.before = copy.deepcopy(app.CONFIG)
        self.addCleanup(self.restore)

    def restore(self):
        with app.CONFIG_LOCK:
            app.CONFIG.clear()
            app.CONFIG.update(self.before)
        app.BRAIN.prestart_always = self.before.get("claude_prearranque", True)

    def saved(self):
        with open(rutas.CONFIG, encoding="utf-8") as f:
            return json.load(f)

    def test_snapshot_shows_defaults_and_the_editable_values(self):
        snap = ajustes.snapshot()
        self.assertEqual(snap["wake_word"], "jarvis")
        self.assertEqual(snap["cortar_hablando"], "no")
        self.assertIn(snap["stt_precision"], ajustes.STT)
        self.assertIn("local_model", snap)
        self.assertIsInstance(snap["allowed_ips"], list)
        self.assertIn("wake_word", snap["restart"])

    def test_changes_are_saved_and_apply_at_once(self):
        changed = ajustes.apply({"ciudad": "Granada", "voice": "0", "cortar_hablando": "auto",
                                 "avisar_correo": "0", "claude_prearranque": "0"})
        self.assertIn("ciudad", changed)
        with app.CONFIG_LOCK:
            self.assertEqual(app.CONFIG["ciudad"], "Granada")
            self.assertIs(app.CONFIG["voice"], False)
            self.assertEqual(app.CONFIG["cortar_hablando"], "auto")
            self.assertIs(app.CONFIG["avisar_correo"], False)
        self.assertIs(app.BRAIN.prestart_always, False)
        saved = self.saved()
        self.assertEqual((saved["ciudad"], saved["voice"], saved["cortar_hablando"]), ("Granada", False, "auto"))
        self.assertEqual(ajustes.snapshot()["cortar_hablando"], "auto")

    def test_bad_values_change_nothing(self):
        cases = ({"wake_word": "jarvis 2"}, {"stt_precision": "turbo"}, {"cortar_hablando": "quizas"},
                 {"add_ip": "no-es-una-ip"}, {"ciudad": "x" * 61}, {"local_model": "  "})
        for form in cases:
            with self.assertRaises(ValueError, msg=form):
                ajustes.apply(form)
        with app.CONFIG_LOCK:
            self.assertEqual(app.CONFIG.get("ciudad"), self.before.get("ciudad"))
            self.assertEqual(app.CONFIG.get("wake_word", "jarvis"), "jarvis")

    def test_allowed_devices_are_added_and_removed(self):
        ajustes.apply({"add_ip": "192.168.1.50"})
        self.assertIn("192.168.1.50", app.CONFIG["allowed_ips"])
        self.assertIn("192.168.1.50", self.saved()["allowed_ips"])
        ajustes.apply({"remove_ip": "192.168.1.50"})
        self.assertNotIn("192.168.1.50", app.CONFIG["allowed_ips"])
        self.assertNotIn("192.168.1.50", self.saved().get("allowed_ips", []))

    def test_changing_the_pin_asks_the_old_one_and_ends_other_sessions(self):
        with app.CONFIG_LOCK:
            app.CONFIG["pin"] = "1234"
            app.CONFIG["tokens"] = ["tok1", "tok2"]
        with self.assertRaises(ValueError):
            ajustes.apply({"pin_actual": "0000", "pin_nueva": "9876"}, token="tok2")
        with self.assertRaises(ValueError):
            ajustes.apply({"pin_actual": "1234", "pin_nueva": "12"}, token="tok2")
        changed = ajustes.apply({"pin_actual": "1234", "pin_nueva": "9876"}, token="tok2")
        self.assertIn("pin", changed)
        with app.CONFIG_LOCK:
            self.assertTrue(config.verify_pin("9876", app.CONFIG["pin"]))
            self.assertEqual(app.CONFIG["tokens"], ["tok2"])
        saved = self.saved()["pin"]
        self.assertTrue(saved.startswith(config.PIN_PREFIX + "$"))  # never in clear text
        self.assertTrue(config.verify_pin("9876", saved))
        self.assertFalse(config.verify_pin("1234", saved))

    def test_voice_settings_are_validated_and_saved(self):
        changed = ajustes.apply({"mic": "Micrófono (Fifine)", "tts_voice": "em_santa", "tts_speed": "1.2",
                                 "wake_threshold": "0.8"})
        self.assertEqual(sorted(changed), ["mic", "tts_speed", "tts_voice", "wake_threshold"])
        with app.CONFIG_LOCK:
            self.assertEqual((app.CONFIG["mic"], app.CONFIG["tts_voice"]), ("Micrófono (Fifine)", "em_santa"))
            self.assertAlmostEqual(app.CONFIG["tts_speed"], 1.2)
            self.assertAlmostEqual(app.CONFIG["wake_threshold"], 0.8)
        snap = ajustes.snapshot()
        self.assertEqual((snap["mic"], snap["tts_voice"], snap["tts_speed"], snap["wake_threshold"]),
                         ("Micrófono (Fifine)", "em_santa", 1.2, 0.8))
        self.assertTrue(snap["voices"] and isinstance(snap["microphones"], list))
        self.assertIn("tts_voice", snap["restart"])
        self.assertIn("wake_threshold", snap["restart"])
        self.assertNotIn("mic", snap["restart"])

    def test_bad_voice_settings_change_nothing(self):
        for form in ({"tts_speed": "2.0"}, {"tts_speed": "rapido"}, {"wake_threshold": "0.1"},
                     {"tts_voice": "voz con espacios"}, {"mic": "x" * 81}):
            with self.assertRaises(ValueError, msg=form):
                ajustes.apply(form)
        self.assertEqual(app.CONFIG.get("tts_voice", "em_alex"), self.before.get("tts_voice", "em_alex"))

    def test_an_empty_mic_goes_back_to_automatic(self):
        self.assertIn("mic", ajustes.apply({"mic": "Algo"}))
        self.assertIn("mic", ajustes.apply({"mic": ""}))
        self.assertEqual(app.CONFIG["mic"], "")

    def test_empty_pin_fields_leave_the_pin_alone(self):
        before = app.CONFIG.get("pin")
        changed = ajustes.apply({"pin_actual": "", "pin_nueva": "   "})
        self.assertNotIn("pin", changed)
        self.assertEqual(app.CONFIG.get("pin"), before)

    @unittest.skipUnless(shutil.which("powershell"), "necesita PowerShell para crear el acceso directo")
    def test_autostart_creates_and_removes_the_startup_shortcut(self):
        with tempfile.TemporaryDirectory() as startup:
            self.assertFalse(arranque.enabled(startup=startup))
            changed = ajustes.apply({"autostart": "1"}, startup=startup)
            self.assertIn("autostart", changed)
            self.assertTrue(arranque.enabled(startup=startup))
            changed = ajustes.apply({"autostart": "0"}, startup=startup)
            self.assertIn("autostart", changed)
            self.assertFalse(arranque.enabled(startup=startup))

    def test_autostart_unchanged_does_not_touch_windows(self):
        with tempfile.TemporaryDirectory() as startup:
            self.assertEqual(ajustes.apply({"autostart": "0"}, startup=startup), [])
            self.assertFalse(arranque.enabled(startup=startup))


if __name__ == "__main__":
    unittest.main()
