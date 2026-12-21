import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aislado  # noqa: E402,F401  (sets up Sereno with a temporary data folder and config)
from sereno import config, secretos  # noqa: E402
from sereno.servicios import musica  # noqa: E402
from sereno.servicios.correo import imap  # noqa: E402

WINDOWS = os.name == "nt"


class SecretosTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "correo.json")

    @unittest.skipUnless(WINDOWS, "DPAPI es de Windows")
    def test_protect_and_unprotect_round_trip(self):
        hidden = secretos.protect("contraseña de aplicación")
        self.assertTrue(hidden.startswith(secretos.PREFIX))
        self.assertNotIn("aplicación", hidden)
        self.assertEqual(secretos.unprotect(hidden), "contraseña de aplicación")

    def test_plain_values_stay_working(self):
        self.assertEqual(secretos.protected({"clave_app": ""}, ("clave_app",))["clave_app"], "")
        self.assertEqual(secretos.opened({"clave_app": "plano"}, ("clave_app",))["clave_app"], "plano")

    @unittest.skipUnless(WINDOWS, "DPAPI es de Windows")
    def test_a_corrupted_blob_does_not_crash(self):
        self.assertEqual(secretos.unprotect("dpapi:no-es-base64"), "")
        self.assertEqual(secretos.unprotect("dpapi:" + "AAAA"), "")

    @unittest.skipUnless(WINDOWS, "DPAPI es de Windows")
    def test_migrate_encrypts_a_plain_file_once(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"usuario": "yo@gmail.com", "clave_app": "abcd efgh ijkl mnop"}, f)
        self.assertTrue(secretos.migrate(self.path, ("clave_app",)))
        with open(self.path, encoding="utf-8") as f:
            raw = f.read()
        self.assertNotIn("abcd efgh", raw)
        self.assertEqual(imap.load_credentials(self.path), ("yo@gmail.com", "abcdefghijklmnop"))
        self.assertFalse(secretos.migrate(self.path, ("clave_app",)))

    def test_migrate_ignores_missing_or_broken_files(self):
        self.assertFalse(secretos.migrate(os.path.join(self.tmp.name, "no-existe.json"), ("clave_app",)))
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("roto")
        self.assertFalse(secretos.migrate(self.path, ("clave_app",)))

    @unittest.skipUnless(WINDOWS, "DPAPI es de Windows")
    def test_spotify_saves_the_refresh_token_protected(self):
        path = os.path.join(self.tmp.name, "spotify.json")
        spotify = musica.Spotify(path, "http://127.0.0.1:8800/spotify/callback")
        spotify._save({"client_id": "a" * 32, "refresh_token": "token-secreto"})
        with open(path, encoding="utf-8") as f:
            raw = f.read()
        self.assertNotIn("token-secreto", raw)
        self.assertTrue(spotify.linked())
        self.assertEqual(spotify._load()["refresh_token"], "token-secreto")


class PinYTokensTest(unittest.TestCase):
    def test_pin_hash_and_verify(self):
        stored = config.hash_pin("246810")
        self.assertTrue(stored.startswith(config.PIN_PREFIX + "$"))
        self.assertNotIn("246810", stored)
        self.assertTrue(config.verify_pin("246810", stored))
        self.assertFalse(config.verify_pin("000000", stored))
        self.assertFalse(config.verify_pin("x", "pbkdf2_sha256$mal"))

    def test_plain_pins_from_old_configs_or_tests_still_work(self):
        self.assertTrue(config.verify_pin("246810", "246810"))
        self.assertTrue(config.verify_pin("246810", 246810))
        self.assertFalse(config.verify_pin("000000", "246810"))

    def test_old_configs_get_their_pin_hashed_on_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "panel-config.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"pin": "135790", "tokens": [], "version": 4, "actions": []}, f)
            from unittest import mock
            with mock.patch("sereno.rutas.CONFIG", path):
                cfg = config.load_config()
            self.assertEqual(cfg["version"], config.CONFIG_VERSION)
            self.assertTrue(cfg["pin"].startswith(config.PIN_PREFIX + "$"))
            self.assertTrue(config.verify_pin("135790", cfg["pin"]))
            with open(path, encoding="utf-8") as f:
                self.assertNotIn("135790", f.read())

    def test_valid_tokens_drop_the_expired_ones(self):
        tokens = ["sin-caducidad", {"id": "vivo", "at": 0, "until": 200}, {"id": "muerto", "at": 0, "until": 50}]
        self.assertEqual(config.valid_tokens(tokens, now=100), ["sin-caducidad", "vivo"])
        self.assertTrue(config.token_valid(tokens, "vivo", now=100))
        self.assertFalse(config.token_valid(tokens, "muerto", now=100))
        self.assertFalse(config.token_valid(tokens, "", now=100))


if __name__ == "__main__":
    unittest.main()
