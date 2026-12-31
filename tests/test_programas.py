import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import aislado  # noqa: E402,F401
from sereno import acciones, app, rutas  # noqa: E402
from sereno.asistente import herramientas, ordenes, reglas  # noqa: E402
from sereno.servicios import juegos, uso  # noqa: E402
from sereno.windows import archivos, ventanas  # noqa: E402

HERE = sys.executable  # a file that is there


def item(name, app_id, target=None, place="AppsFolder"):
    return {"From": place, "Name": name, "AppID": app_id, "Target": target}


class ListTest(unittest.TestCase):
    """Everything the user can open by name: "tiene que pillar todas las aplicaciones que tengo"."""

    def listed(self, items, uninstall=()):
        with mock.patch.dict(archivos._APPS, {"at": 0.0, "list": {}}), \
                mock.patch.object(subprocess, "run", return_value=mock.Mock(stdout=json.dumps(items).encode())), \
                mock.patch.object(archivos, "_uninstall_list", return_value=list(uninstall)):
            return archivos.programs()

    def test_a_broken_old_shortcut_does_not_hide_the_one_that_works(self):
        # Epic moved to another folder and left the old shortcut behind: with both in the menu, Sereno saw neither.
        self.assertEqual(self.listed([item("Epic Games Launcher", "viejo", r"C:\nada\EpicGamesLauncher.exe"),
                                      item("Epic Games Launcher", "nuevo", HERE)]),
                         {"Epic Games Launcher": "shell:AppsFolder\\nuevo"})

    def test_a_program_that_uninstalls_others_is_a_program(self):
        self.assertEqual(list(self.listed([item("BCUninstaller", "bcu", HERE), item("Desinstalar BCUninstaller", "x", HERE),
                                           item("Uninstall AnyDesk", "y", HERE), item("Uninstall", "z", HERE)])),
                         ["BCUninstaller"])

    def test_what_is_only_on_the_desktop_counts(self):
        found = self.listed([item("Snapt", "snapt", HERE), item("Snapt", r"C:\D\Snapt.lnk", HERE, "Desktop"),
                             item("Directos", r"C:\D\Directos.lnk", HERE, "Desktop"),
                             item("px.exe", r"C:\D\px.exe", None, "Desktop"),
                             item("Portal", r"C:\D\Portal.url", None, "Common Desktop"),
                             item("Roto", r"C:\D\Roto.lnk", r"C:\nada\Roto.exe", "Desktop"),
                             item("lista de la compra.txt", r"C:\D\lista de la compra.txt", None, "Desktop"),
                             item("Fotos", r"C:\D\Fotos", None, "Desktop"),
                             item("Este equipo", "::{20D04FE0-3AEA-1069-A2D8-08002B30309D}", None, "Desktop")])
        self.assertEqual(found, {"Snapt": "shell:AppsFolder\\snapt", "Directos": r"C:\D\Directos.lnk",
                                 "px": r"C:\D\px.exe", "Portal": r"C:\D\Portal.url"})

    def test_the_shortcut_of_the_panel_itself_is_left_out(self):
        # Opened again it only shows a console saying that Sereno is already running.
        self.assertEqual(self.listed([item("Panel de escritorio", r"C:\D\Panel de escritorio.lnk",
                                           os.path.join(rutas.ROOT, "Iniciar panel.bat"), "Desktop")]), {})

    def test_a_game_with_no_shortcut_comes_from_the_uninstall_list(self):
        # GTA V: only its own launcher and that list know it is there.
        with tempfile.TemporaryDirectory() as folder:
            def put(*path):
                os.makedirs(os.path.dirname(os.path.join(folder, *path)), exist_ok=True)
                open(os.path.join(folder, *path), "w").close()
                return os.path.join(folder, *path)
            gta, play, editor = put("gta", "GTA5_Enhanced.exe"), put("gta", "PlayGTAV.exe"), put("ed", "editor.exe")
            found = self.listed([item("El editor", "ed", editor)], [
                {"DisplayName": "Grand Theft Auto V Enhanced", "DisplayIcon": '"%s"' % gta},
                {"DisplayName": "Editor 1.2.3", "DisplayIcon": editor.upper() + ",0"},
                {"DisplayName": "Suelto", "DisplayIcon": put("suelto", "suelto.exe") + ",-3"},
                {"DisplayName": "Borrado", "DisplayIcon": os.path.join(folder, "no", "esta.exe")},
                {"DisplayName": "Solo icono", "DisplayIcon": put("x", "icono.ico")},
                {"DisplayName": "Runtime", "DisplayIcon": put("Package Cache", "{1}", "runtime.exe")},
                {"DisplayName": "Con desinstalador", "DisplayIcon": put("y", "unins000.exe")},
                {"DisplayName": "Pieza", "DisplayIcon": put("z", "pieza.exe"), "SystemComponent": 1},
                {"DisplayName": "Parche", "DisplayIcon": put("w", "parche.exe"), "ParentKeyName": "Otro"},
                {"DisplayIcon": put("v", "sin nombre.exe")}])
            self.assertEqual(found, {"El editor": "shell:AppsFolder\\ed", "Grand Theft Auto V Enhanced": play,
                                     "Suelto": os.path.join(folder, "suelto", "suelto.exe")})

    def test_an_old_list_is_served_while_the_new_one_is_read(self):
        # The order that found it 10 minutes old waited 0.7 s for a new one.
        reads = []

        def read():
            reads.append(1)
            return {"Nuevo": "nuevo"}
        with mock.patch.dict(archivos._APPS, {"at": time.time() - 3600, "list": {"Viejo": "viejo"}}), \
                mock.patch.object(archivos, "_installed", read), \
                mock.patch.object(archivos.threading, "Thread") as thread:
            self.assertEqual(archivos.programs(), {"Viejo": "viejo"})
            self.assertEqual(reads, [])
            thread.call_args.kwargs["target"]()
            self.assertEqual(archivos.programs(), {"Nuevo": "nuevo"})
        self.assertEqual(len(reads), 1)


class OpenTest(unittest.TestCase):
    def open(self, name, programs, later=None, games=()):
        """What Windows is asked to open. later: what the list has when it is read again."""
        opened, lists = [], [later or programs, programs]
        with mock.patch.object(archivos, "programs", side_effect=lambda fresh=False: lists[not fresh]), \
                mock.patch.object(juegos, "steam_games", return_value=list(games)), \
                mock.patch.object(os, "startfile", side_effect=opened.append):
            reply = acciones.run({"do": "files", "op": "abrir_programa", "nombre": name})["reply"]
        return reply, opened

    def test_it_opens_the_one_that_was_said(self):
        programs = {"RSCode": "shell:AppsFolder\\rscode", "Visual Studio Code": "shell:AppsFolder\\code"}
        self.assertEqual(self.open("VS Code", programs), ("Abriendo Visual Studio Code.", ["shell:AppsFolder\\code"]))

    def test_a_program_installed_a_moment_ago_is_found(self):
        self.assertEqual(self.open("Krita", {"Paint": "paint"}, later={"Paint": "paint", "Krita": "krita"})[1], ["krita"])

    def test_a_site_whose_name_starts_like_a_program_stays_on_the_web(self):
        self.assertEqual(self.open("YouTube", {"YouTube Music": "music"})[1], ["https://www.youtube.com"])
        self.assertEqual(self.open("GitHub", {"GitHub Desktop": "desktop"})[1], ["desktop"])

    def test_a_steam_game_with_no_shortcut_opens_too(self):
        game = {"appid": "250900", "name": "The Binding of Isaac: Rebirth"}
        with mock.patch.object(uso, "count_use"):
            self.assertEqual(self.open("el Isaac", {"Paint": "paint"}, games=[game])[1], ["steam://rungameid/250900"])


class WindowTest(unittest.TestCase):
    def test_a_window_is_found_by_the_name_of_the_program(self):
        # Nothing in it says "lol", which is how everybody calls it.
        done = []
        with mock.patch.object(archivos, "programs", return_value={"League of Legends": "lol", "Paint": "paint"}), \
                mock.patch.object(ventanas, "list_windows",
                                  return_value=[(5, "League of Legends", "LeagueClientUx"), (6, "Paint", "mspaint")]), \
                mock.patch.object(ventanas, "user32", mock.Mock(PostMessageW=lambda hwnd, *a: done.append(hwnd))):
            self.assertEqual(acciones.run({"do": "window", "action": "cerrar", "name": "lol"})["reply"], "Cierro lol.")
            self.assertEqual(acciones.run({"do": "window", "action": "cerrar", "name": "Spotify"})["reply"],
                             "No veo ninguna ventana de Spotify abierta.")
        self.assertEqual(done, [5])


class OpenOrderTest(unittest.TestCase):
    """"Abre X" is the most common order and the model only repeated the name back: 1 s with the local one, 5 to 12 s
    with Claude."""
    CTX = {"programs": {"League of Legends": "lol", "Spotify": "spotify", "YouTube Music": "music", "WhatsApp": "wa",
                        "GitHub Desktop": "github", "The Binding of Isaac Rebirth": "isaac", "Counter-Strike 2": "cs",
                        "Configuración": "ajustes", "Configuración del sistema": "msconfig"},
           "games": [{"appid": "730", "name": "Counter-Strike 2"},
                     {"appid": "250900", "name": "The Binding of Isaac: Rebirth"}],
           "actions": [{"id": "browser", "label": "Navegador"}, {"id": "shutdown", "label": "Apagar"},
                       {"id": "calc", "label": "Calculadora"}], "apps": [], "devices": []}

    def quick(self, text):
        intent = reglas.quick(text, self.CTX)
        return intent and {k: v for k, v in intent.items() if k != "say"}

    def test_an_installed_program(self):
        for text in ("abre el LoL", "Ábreme League of Legends", "quiero jugar al LoL", "oye, lanza el lol por favor",
                     "puedes abrir League of Legends"):
            with self.subTest(text=text):
                self.assertEqual(self.quick(text), {"do": "files", "op": "abrir_programa", "nombre": "League of Legends",
                                                    "quiet": True})

    def test_a_steam_game_is_launched_as_a_game(self):
        self.assertEqual(self.quick("juega al Counter"), {"do": "game", "appid": "730"})
        self.assertEqual(self.quick("abre The Binding of Isaac"), {"do": "game", "appid": "250900"})

    def test_a_known_site(self):
        self.assertEqual(self.quick("Abre YouTube"), {"do": "web", "site": "youtube", "quiet": True})
        self.assertEqual(self.quick("abre mi correo"), {"do": "web", "site": "mi correo", "quiet": True})
        self.assertEqual(self.quick("abre WhatsApp")["nombre"], "WhatsApp")

    def test_a_button_that_only_opens_something(self):
        self.assertEqual(self.quick("abre el navegador"), {"do": "action", "id": "browser"})
        self.assertEqual(self.quick("abre los ajustes")["nombre"], "Configuración")

    def test_closing_it_too(self):
        self.assertEqual(self.quick("cierra Spotify"), {"do": "window", "action": "cerrar", "name": "spotify"})
        self.assertEqual(self.quick("minimiza el LoL")["action"], "minimizar")

    def test_anything_else_is_left_to_the_model(self):
        for text in ("abre Spotify y pon a Bad Bunny", "abre la configuración de Bluetooth", "abre una carpeta nueva",
                     "abre el grupo de la familia en WhatsApp", "ejecuta apagar", "inicia una partida", "abre Marca",
                     "abre el juego", "cierra todo", "cierra la pestaña", "cierra sesión", "lanza un dado",
                     "abre Photoshop", "abre"):
            with self.subTest(text=text):
                self.assertIsNone(self.quick(text))

    def test_it_works_without_a_list_of_programs(self):
        self.assertIsNone(reglas.quick("abre Spotify", {}))

    def test_opened_and_seen_it_needs_no_words(self):
        # As when the model opens it: a chime, not "Abriendo Spotify." over the program.
        with mock.patch.object(ordenes, "assistant_context", lambda: self.CTX), mock.patch.object(app, "BRAIN", None), \
                mock.patch.object(archivos, "programs", return_value=self.CTX["programs"]), \
                mock.patch.object(os, "startfile"):
            result = ordenes.ask("abre Spotify")
        self.assertEqual((result["reply"], result["quiet"], result["ok"]), ("", True, True))


class ModelTest(unittest.TestCase):
    CTX = OpenOrderTest.CTX

    def test_the_model_can_say_any_game(self):
        # Held to the names of Steam's, the local model launched The Binding of Isaac for "abre el LoL y pon música",
        # Overwatch for Hearthstone and Golf It! for "échate un GTA".
        for schema in (herramientas.build_schema(self.CTX), herramientas.build_schema_local(self.CTX)):
            self.assertNotIn("Counter-Strike 2", str(schema))
            self.assertIn("lanzar_juego", str(schema))

    def test_what_it_says_is_looked_for_in_everything_installed(self):
        def intent(game):
            return herramientas.to_intent("lanzar_juego", {"juego": game}, self.CTX)
        self.assertEqual(intent("el Isaac")["appid"], "250900")
        self.assertEqual(intent("LoL"), {"do": "files", "op": "abrir_programa", "nombre": "League of Legends"})
        self.assertEqual(intent("Valorant"), {"do": "files", "op": "abrir_programa", "nombre": "Valorant"})


if __name__ == "__main__":
    unittest.main()
