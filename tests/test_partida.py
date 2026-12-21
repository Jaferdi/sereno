import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.servicios import partida  # noqa: E402

T0 = 1_800_000_000  # fixed epoch so "today" is stable


class GameNameTest(unittest.TestCase):
    def test_names_come_from_the_library_folder(self):
        self.assertEqual(partida._game_name(r"J:\SteamLibrary\steamapps\common\rocketleague\Binaries\RL.exe"),
                         "rocketleague")
        self.assertEqual(partida._game_name(r"C:\Program Files\Epic Games\Fortnite\FortniteClient.exe"), "Fortnite")

    def test_known_game_outside_the_libraries(self):
        # J:\rocketleague is outside every library folder: only fullscreen caught it, never borderless.
        self.assertEqual(partida._game_name(r"J:\rocketleague\Binaries\Win64\RocketLeague.exe"), "Rocket League")
        self.assertIsNone(partida._game_name(r"J:\rocketleague\Binaries\Win64\Launcher.exe"))

    def test_tools_and_launchers_are_not_games(self):
        for path in (r"J:\SteamLibrary\steamapps\common\wallpaper_engine\wallpaper32.exe",
                     r"C:\Program Files\Epic Games\Launcher\Portal\Binaries\EpicGamesLauncher.exe",
                     r"C:\Program Files (x86)\Epic Games\Epic Online Services\EpicOnlineServicesUserHelper.exe",
                     r"C:\Riot Games\Riot Client\RiotClientServices.exe",
                     r"C:\Windows\explorer.exe"):
            self.assertIsNone(partida._game_name(path), path)


class GameModeTest(unittest.TestCase):
    def test_alt_tab_does_not_end_game_mode(self):
        # Fullscreen detection flickers on alt-tab; each false "end" reloaded the model into VRAM mid-game.
        mode = partida.GameMode(grace=3)
        self.assertEqual(mode.update(True), "start")
        self.assertEqual([mode.update(x) for x in (False, False, True, False, True)], [None] * 5)
        self.assertTrue(mode.on)

    def test_ends_after_grace_polls_without_game(self):
        mode = partida.GameMode(grace=3)
        mode.update(True)
        self.assertEqual([mode.update(False) for _ in range(3)], [None, None, "end"])
        self.assertFalse(mode.on)
        self.assertEqual(mode.update(True), "start")


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = partida.Sessions(os.path.join(self.tmp.name, "p.json"))

    def tearDown(self):
        self.tmp.cleanup()

    def play(self, name, minutes, start, temp=70):
        events = [self.s.update(name, {"gpu": 90, "gpu_temp": temp}, now=start)]
        for t in range(10, minutes * 60 + 1, 10):
            events.append(self.s.update(name, {"gpu": 95, "gpu_temp": temp}, now=start + t))
        end = start + minutes * 60
        events.append(self.s.update(None, {}, now=end + 10))
        events.append(self.s.update(None, {}, now=end + 20))
        return [e for e in events if e]

    def test_long_session_is_summarised_once(self):
        self.s.update("Rocket League", {"gpu_temp": 60}, now=T0)
        self.s.clip()
        events = self.play("Rocket League", 72, T0, temp=71)
        self.assertEqual(events[-1][0], "end")
        self.assertIn("1 hora y 12 minutos de Rocket League", events[-1][1])
        self.assertIn("1 clip guardado", events[-1][1])
        self.assertIn("71 grados", events[-1][1])
        self.assertEqual(sum(1 for e in events if e[0] == "end"), 1)

    def test_one_missed_poll_does_not_end_the_game(self):
        self.s.update("Rocket League", {}, now=T0)
        self.assertIsNone(self.s.update(None, {}, now=T0 + 10))
        self.assertIsNone(self.s.update("Rocket League", {}, now=T0 + 20))
        self.assertIsNotNone(self.s.current)

    def test_short_sessions_stay_quiet_but_count_for_today(self):
        events = self.play("Fortnite", 5, T0)
        self.assertEqual(events[-1], ("end", None))
        self.assertGreaterEqual(self.s.played_today(T0 + 400), 5 * 60)

    def test_situation_answers_how_long_have_i_played(self):
        self.s.update("Rocket League", {}, now=T0)
        self.assertIn("jugando a Rocket League desde hace 45 minutos", self.s.situation(now=T0 + 45 * 60))


if __name__ == "__main__":
    unittest.main()
