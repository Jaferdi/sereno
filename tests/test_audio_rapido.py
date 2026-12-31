import unittest

from sereno.asistente import reglas

CTX = {
    "devices": [{"id": "mic", "label": "fifine Microphone", "kind": "speaker"},
                {"id": "hp", "label": "HyperX Cloud Stinger Core", "kind": "headset"},
                {"id": "tv", "label": "ASUS VG249Q1A", "kind": "monitor"},
                {"id": "lg", "label": "LG FHD", "kind": "monitor"}],
    "apps": [{"app": "discord.exe", "name": "Discord"}, {"app": "spotify.exe", "name": "Spotify"},
             {"app": "chrome.exe", "name": "Google Chrome"}, {"app": "rocketleague.exe", "name": "Rocket League"}],
    "games": [{"appid": "1", "name": "Rocket League"}], "actions": [], "reading": True,
}


def decided(phrase, ctx=CTX):
    intent = reglas.quick(phrase, ctx)
    return intent and {k: v for k, v in intent.items() if k != "say"}


class AudioRapidoTest(unittest.TestCase):
    def test_app_volume(self):
        for phrase, app, change in (
                ("baja Discord", "discord.exe", {"delta": -15}),
                ("Jarvis baja el volumen de discord", "discord.exe", {"delta": -15}),
                ("sube un poco spotify", "spotify.exe", {"delta": 15}),
                ("baja spotify un 10", "spotify.exe", {"delta": -10}),
                ("discord al 20", "discord.exe", {"level": 20}),
                ("pon discord al 20 por ciento", "discord.exe", {"level": 20}),
                ("silencia discord", "discord.exe", {"mute": True}),
                ("quita el sonido de chrome", "chrome.exe", {"mute": True}),
                ("quita el silencio a spotify", "spotify.exe", {"mute": False}),
                ("baja chrome", "chrome.exe", {"delta": -15}),
                ("baja el navegador", "chrome.exe", {"delta": -15}),
                ("baja el rocket", "rocketleague.exe", {"delta": -15}),
                ("sube solo el juego", "rocketleague.exe", {"delta": 15}),
                ("silencia el juego", "rocketleague.exe", {"mute": True})):
            with self.subTest(phrase):
                self.assertEqual(decided(phrase.replace("Jarvis ", "")), dict({"do": "app", "app": app}, **change))

    def test_general_volume_with_por_ciento(self):
        self.assertEqual(decided("volumen al 30 por ciento"), {"do": "volume", "level": 30})

    def test_output_device(self):
        for phrase, device in (
                ("pasa el sonido a los cascos", "hp"),
                ("ponlo en los cascos", "hp"),
                ("usa los auriculares", "hp"),
                ("pon los cascos", "hp"),
                ("quiero oirlo por los cascos", "hp"),
                ("que suene por los altavoces", "mic"),
                ("devuelve el sonido a los altavoces", "mic"),
                ("cambia el audio al hyperx", "hp"),
                ("pasame el sonido a los cascos", "hp"),
                ("ponme los cascos", "hp"),
                ("ponmelo en los cascos", "hp"),
                ("sonido a los altavoces", "mic"),
                ("pon el sonido en la tele", "tv")):
            with self.subTest(phrase):
                self.assertEqual(decided(phrase), {"do": "device", "id": device})

    def test_other_orders_stay_with_the_model(self):
        for phrase in ("se me bloquea el juego", "baja la persiana", "baja la musica", "pon la pantalla completa",
                       "pon la tele", "ponme la tele", "pon discord", "sube discord y baja spotify", "usa el modo noche",
                       "baja el juego de la estanteria", "cambia de cancion en la tele"):
            with self.subTest(phrase):
                intent = decided(phrase)
                self.assertNotIn(intent and intent["do"], ("app", "device"))

    def test_game_without_sound_is_not_guessed(self):
        self.assertIsNone(decided("baja el juego", dict(CTX, apps=CTX["apps"][:3])))


if __name__ == "__main__":
    unittest.main()
