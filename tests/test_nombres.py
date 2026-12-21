import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.asistente import nombres  # noqa: E402
from sereno.windows import ventanas  # noqa: E402


class CorrectTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.names = nombres.Names(os.path.join(self.dir.name, "nombres.json"))
        self.names.add("Wallpaper Engine", ["white paper en cine", "wild paper engine"])
        self.names.add("DaVinci Resolve", ["da vince y resolve"])
        self.names.add("Steam", ["a bristam"])

    def tearDown(self):
        self.dir.cleanup()

    def test_what_the_recognizer_wrote_becomes_the_real_name(self):
        self.assertEqual(self.names.correct("Abre white paper en cine."), "Abre Wallpaper Engine.")
        self.assertEqual(self.names.correct("Abre Wild Paper Engine"), "Abre Wallpaper Engine")
        self.assertEqual(self.names.correct("abre da Vince y resolve, porfa"), "abre DaVinci Resolve, porfa")

    def test_close_misspellings_match_too(self):
        self.assertEqual(self.names.correct("abre whitepaper en cines"), "abre Wallpaper Engine")

    def test_two_names_in_one_order(self):
        self.assertEqual(self.names.correct("cierra white paper en cine y abre Dabinci resolve"),
                         "cierra Wallpaper Engine y abre DaVinci Resolve")

    def test_everyday_orders_are_left_alone(self):
        for text in ("Sube el volumen al 70%.", "Recuérdame en 20 minutos sacar la pizza del horno.",
                     "Manda un mensaje a Laura por WhatsApp, llego en 10 minutos.", "¿Qué tiempo hace mañana?",
                     "Apúntame el dentista el martes a las 5.", "Pon la última canción de Bad Bunny."):
            self.assertEqual(self.names.correct(text), text)

    def test_kept_between_starts(self):
        again = nombres.Names(self.names.path)
        self.assertEqual(again.correct("abre white paper en cine"), "abre Wallpaper Engine")


    def test_a_reading_closer_to_another_name_is_not_used(self):
        # Learning "Spotifast" heard "Spotifi"; that reading turned "abre Spotifi" into the wrong program.
        self.names.add("Spotify", [])
        self.names.add("Spotifast", ["spotifi"])
        self.assertEqual(self.names.correct("abre Spotifi"), "abre Spotify")
        # A reading only slightly nearer another name is still kept.
        self.names.add("Lightshot", [])
        self.names.add("Slay the Spire 2", ["slight speed 2"])
        self.assertEqual(self.names.correct("juega al Slight Spire 2"), "juega al Slay the Spire 2")

class LearnTest(unittest.TestCase):
    """Sereno teaches itself each PC's names with its own synthetic voices: nobody has to record anything."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.names = nombres.Names(os.path.join(self.dir.name, "nombres.json"))
        self.said = []
        self.heard = {"Wallpaper Engine": "White paper en cine.", "Core Keeper": "Ponme el."}

    def tearDown(self):
        self.dir.cleanup()

    def synth(self, text, voice, lang):
        self.said.append((text, voice))
        return text

    def recognize(self, audio):
        return self.heard.get(audio, audio)

    def test_learns_how_each_name_is_heard(self):
        nombres.learn(["Wallpaper Engine"], self.names, self.synth, self.recognize, busy=lambda: False, pause=0)
        self.assertEqual(self.names.correct("abre white paper en cine"), "abre Wallpaper Engine")
        self.assertEqual(len(self.said), len(nombres.VOICES))
        with open(self.names.path, encoding="utf-8") as f:
            stored = json.load(f)
        self.assertIn("Wallpaper Engine", stored)

    def test_names_already_learnt_are_skipped(self):
        nombres.learn(["Wallpaper Engine"], self.names, self.synth, self.recognize, busy=lambda: False, pause=0)
        self.said.clear()
        nombres.learn(["Wallpaper Engine"], self.names, self.synth, self.recognize, busy=lambda: False, pause=0)
        self.assertEqual(self.said, [])

    def test_waits_while_busy(self):
        calls = iter([True, True, False] + [False] * 20)
        waited = []
        nombres.learn(["Wallpaper Engine"], self.names, self.synth, self.recognize, busy=lambda: next(calls),
                      pause=0, sleep=waited.append)
        self.assertGreaterEqual(len(waited), 2)
        self.assertEqual(self.names.correct("abre white paper en cine"), "abre Wallpaper Engine")

    def test_a_reading_unlike_the_name_is_not_kept(self):
        # An English voice saying "Core Keeper" came out as "Ponme el": if kept, it would rename everyday talk.
        nombres.learn(["Core Keeper"], self.names, self.synth, self.recognize, busy=lambda: False, pause=0)
        self.assertEqual(self.names.correct("ponme el volumen al máximo"), "ponme el volumen al máximo")



class WebsTest(unittest.TestCase):
    def profile(self, visits, bookmarks=()):
        import sqlite3
        d = tempfile.mkdtemp()
        db = sqlite3.connect(os.path.join(d, "History"))
        db.execute("create table urls (url text, title text, visit_count int)")
        db.executemany("insert into urls values (?, ?, ?)", visits)
        db.commit()
        db.close()
        with open(os.path.join(d, "Bookmarks"), "w", encoding="utf-8") as f:
            json.dump({"roots": {"bookmark_bar": {"children": [
                {"type": "url", "name": n, "url": u} for n, u in bookmarks]}}}, f)
        return d

    def test_each_visited_site_is_known_by_the_name_its_pages_share(self):
        d = self.profile([
            ("https://tickets.ocineserrallo.es/", "OCINE Serrallo · Cine en Granada · Cartelera y entradas", 40),
            ("https://tickets.ocineserrallo.es/peli/dune", "Dune Parte Tres - OCINE Serrallo", 9),
            ("https://mail.google.com/mail/u/0/#inbox", "Recibidos (676) - alguien@gmail.com - Gmail", 30),
            ("https://mail.google.com/mail/u/0/#sent", "Enviados - alguien@gmail.com - Gmail", 5),
            ("https://x.com/pepe/status/1", 'Pepe en X: "mi secreto de hoy" / X', 20),
            ("https://x.com/ana/status/2", 'Ana en X: "otra cosa privada" / X', 20),
            ("https://sso.example.com/login", "Inicia sesión", 3),
        ], bookmarks=[("Crunchyroll: Mira animes populares, juega a juegos y compra online",
                       "https://www.crunchyroll.com/es")])
        self.assertEqual(ventanas.browser_sites([d]), {
            "OCINE Serrallo": "https://tickets.ocineserrallo.es", "Gmail": "https://mail.google.com",
            "Crunchyroll": "https://www.crunchyroll.com"})

    def test_a_known_site_opens_its_own_address_instead_of_a_search(self):
        known = {"OCINE Serrallo": "https://tickets.ocineserrallo.es"}
        self.assertEqual(ventanas.web_url("Ocine Serrallo", known), "https://tickets.ocineserrallo.es")
        self.assertEqual(ventanas.web_url("la web de ocine serrallo", known), "https://tickets.ocineserrallo.es")
        self.assertIn("duckduckgo", ventanas.web_url("cines Kinépolis", known))


if __name__ == "__main__":
    unittest.main()
