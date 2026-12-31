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

class FindTest(unittest.TestCase):
    """The program someone means, however they say it. With the old fuzzy match "VS Code" opened RSCode, "OBS"
    Obsidian and "Teams", not installed, Steam."""
    PROGRAMS = ["Actualización de EA app", "ARC Raiders", "balenaEtcher", "Calculadora", "Cliente de Riot",
                "Configuración", "Configuración del sistema", "Copias de seguridad de Windows", "Counter-Strike 2",
                "DaVinci Control Panels", "Epic Games Launcher",
                "DaVinci Resolve", "Destiny 2", "Developer PowerShell for VS", "EA", "English Academy",
                "Explorador de archivos", "GitHub Desktop", "Grand Theft Auto V Enhanced", "KeePassXC",
                "KeePassXC - User Guide", "League of Legends", "Microsoft Store", "Microsoft To Do", "Notepad++",
                "OBS Studio", "Obsidian", "Panel de control", "Path of Exile 2", "Python 3.12 (64-bit)",
                "Python 3.12 Manuals (64-bit)", "R.E.P.O.", "Rocket League sin EAC", "Rocket League Tracker", "RSCode",
                "rustyfiles", "Skydive", "Spotifast", "Spotify", "Steam", "Telegram Desktop",
                "The Binding of Isaac Rebirth", "UniGetUI", "Visual Studio Code", "Visual Studio Installer",
                "Wallpaper Engine", "WhatsApp", "Windows PowerShell", "XBOX", "YouTube Music"]

    def test_the_ways_people_say_a_name(self):
        cases = {"Visual Studio Code": ("VS Code", "vscode", "visual studio", "visual studio code"),
                 "OBS Studio": ("OBS", "obs estudio"), "EA": ("ea", "EA app"), "ARC Raiders": ("arc", "el arc raiders"),
                 "Grand Theft Auto V Enhanced": ("gta", "el GTA 5", "gta v", "GTA cinco", "Grand Theft Auto"),
                 "League of Legends": ("lol", "el LoL"), "Counter-Strike 2": ("cs", "CS 2", "el counter"),
                 "Epic Games Launcher": ("epic", "epic games", "el launcher de Epic"),
                 "Path of Exile 2": ("poe 2", "path of exile dos"), "Notepad++": ("notepad plus plus", "notepad"),
                 "The Binding of Isaac Rebirth": ("el Isaac",), "R.E.P.O.": ("repo", "el repo"),
                 "Windows PowerShell": ("powershell",), "Python 3.12 (64-bit)": ("python",),
                 "Cliente de Riot": ("Riot Client", "riot"), "Microsoft Store": ("la tienda de Microsoft", "la tienda"),
                 "Configuración": ("ajustes", "los ajustes", "la configuración"), "KeePassXC": ("keepass",),
                 "Telegram Desktop": ("telegram", "la app de Telegram"), "Microsoft To Do": ("to do",),
                 "Rocket League sin EAC": ("Rocket League", "el rocket"), "DaVinci Resolve": ("da vinci", "resolve"),
                 "WhatsApp": ("wasap", "whats"), "Spotify": ("spotifi", "la aplicación de Spotify"),
                 "balenaEtcher": ("etcher",), "Explorador de archivos": ("el explorador",),
                 "Calculadora": ("la calcul",), "GitHub Desktop": ("github",), "Steam": ("steam",)}
        for name, said in cases.items():
            for text in said:
                with self.subTest(text=text):
                    self.assertEqual(nombres.find(text, self.PROGRAMS), name)

    def test_what_is_not_installed_is_not_mistaken_for_another(self):
        for text in ("Teams", "Microsoft Teams", "Roblox", "Skype", "Discord", "Rust", "Unity", "Unreal Engine", "Blender",
                     "Photoshop", "Destiny 3", "panel de escritorio", "la app", "el juego", "", None):
            with self.subTest(text=text):
                self.assertIsNone(nombres.find(text, self.PROGRAMS))

    def test_every_name_finds_itself(self):
        for name in self.PROGRAMS:
            self.assertEqual(nombres.find(name, self.PROGRAMS), name)

    def test_least_asks_for_a_surer_match(self):
        self.assertEqual(nombres.find("el counter", self.PROGRAMS, least=nombres.SURE), "Counter-Strike 2")
        self.assertEqual(nombres.find("telegram", self.PROGRAMS, least=nombres.SAME_NAME), "Telegram Desktop")
        # Something else is being asked for ("youtube" is the web) or more is being said than the name.
        self.assertIsNone(nombres.find("youtube", self.PROGRAMS, least=nombres.SAME_NAME))
        self.assertIsNone(nombres.find("spotify y pon musica", self.PROGRAMS, least=nombres.SURE))

    def test_items_with_a_key(self):
        games = [{"appid": "730", "name": "Counter-Strike 2"}, {"appid": "1", "name": "Path of Exile 2"}]
        self.assertEqual(nombres.find("poe", games, key=lambda g: g["name"])["appid"], "1")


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
