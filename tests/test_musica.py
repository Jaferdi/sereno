import os
import sys
import tempfile
import unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.asistente import herramientas  # noqa: E402
from sereno.servicios import musica  # noqa: E402

TRACK = {"tracks": {"items": [{"uri": "spotify:track:1", "name": "No puedo vivir sin ti",
                               "artists": [{"name": "Aitana"}]}]}}


class FakeSpotify(musica.Spotify):
    def __init__(self, path, devices, prefer_pc=False, gaming=False):
        super().__init__(path, "http://127.0.0.1:8800/spotify/callback", open_app=self._open,
                         prefer_pc=lambda: prefer_pc, can_open=lambda: not gaming)
        self.devices, self.calls, self.opened = devices, [], 0

    def _open(self):
        self.opened += 1
        self.devices = [{"id": "pc", "name": "PC", "type": "Computer", "is_active": False}]

    def _api(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path.startswith("/search"):
            return TRACK if "type=track" in path else {"artists": {"items": [None, {"uri": "spotify:artist:9",
                                                                                     "name": "Aitana"}]}}
        if path.startswith("/me/playlists"):
            return {"items": [{"uri": "spotify:playlist:gym", "name": "Gimnasio 🔥"}, None]}
        if path == "/me/player/devices":
            return {"devices": self.devices}
        return None


def track(name, artist):
    return {"uri": "spotify:track:" + name, "name": name, "artists": [{"name": artist}]}


class RankingTest(unittest.TestCase):
    def test_misheard_artist_still_finds_the_title(self):
        items = [track("ASTURIANA", "Hard GZ"), track("No Puedo Vivir Sin Ti", "Los Ronaldos"),
                 track("No puedo vivir sin ti (feat. Alaska)", "Coque Malla")]
        self.assertEqual(musica.best_track(items, "no puedo vivir sin ti diana")["artists"][0]["name"], "Los Ronaldos")

    def test_said_artist_wins_between_equal_titles(self):
        items = [track("No Puedo Vivir Sin Ti", "Los Ronaldos"), track("No Puedo Vivir Sin Ti", "El Canto Del Loco")]
        self.assertEqual(musica.best_track(items, "no puedo vivir sin ti del canto del loco")["artists"][0]["name"],
                         "El Canto Del Loco")


class SpotifyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "spotify.json")
        patch = mock.patch.object(musica.time, "sleep")
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_song_plays_on_the_active_device(self):
        sp = FakeSpotify(self.path, [{"id": "phone", "type": "Smartphone"}, {"id": "pc", "is_active": True}])
        self.assertEqual(sp.play("no puedo vivir sin ti diana"), "Pongo No puedo vivir sin ti, de Aitana.")
        self.assertEqual(sp.calls[-1], ("PUT", "/me/player/play?device_id=pc", {"uris": ["spotify:track:1"]}))

    def test_pc_wins_over_the_active_phone(self):
        sp = FakeSpotify(self.path, [{"id": "phone", "type": "Smartphone", "is_active": True},
                                     {"id": "pc2", "type": "Computer"}], prefer_pc=True)
        sp.play("no puedo vivir sin ti")
        self.assertEqual(sp.calls[-1][1], "/me/player/play?device_id=pc2")

    def test_pc_spotify_is_opened_instead_of_using_the_phone(self):
        sp = FakeSpotify(self.path, [{"id": "phone", "type": "Smartphone", "is_active": True}], prefer_pc=True)
        sp.play("no puedo vivir sin ti")
        self.assertEqual(sp.opened, 1)
        self.assertEqual(sp.calls[-1][1], "/me/player/play?device_id=pc")

    def test_while_gaming_the_phone_is_used_rather_than_popping_spotify_up(self):
        sp = FakeSpotify(self.path, [{"id": "phone", "type": "Smartphone", "is_active": True}], prefer_pc=True,
                         gaming=True)
        sp.play("no puedo vivir sin ti")
        self.assertEqual(sp.opened, 0)
        self.assertEqual(sp.calls[-1][1], "/me/player/play?device_id=phone")

    def test_while_gaming_a_closed_spotify_is_not_opened(self):
        sp = FakeSpotify(self.path, [], prefer_pc=True, gaming=True)
        self.assertIsNone(sp._device())
        self.assertEqual(sp.opened, 0)

    def test_closed_spotify_is_opened_first(self):
        sp = FakeSpotify(self.path, [])
        sp.play("aitana", "artista")
        self.assertEqual(sp.opened, 1)
        self.assertEqual(sp.calls[-1][2], {"context_uri": "spotify:artist:9"})

    def test_my_playlist_is_found_before_public_ones(self):
        sp = FakeSpotify(self.path, [{"id": "pc", "is_active": True}])
        self.assertEqual(sp.play("mi lista de gimnasio", "lista"), "Pongo tu lista Gimnasio 🔥.")

    def test_missing_own_playlist_is_not_replaced_by_a_public_one(self):
        sp = FakeSpotify(self.path, [{"id": "pc", "is_active": True}])
        self.assertEqual(sp.play("mi lista de correr", "lista"), "No encuentro ninguna lista tuya que se llame así.")

    def test_login_uses_pkce_and_rejects_a_forged_callback(self):
        sp = musica.Spotify(self.path, "http://127.0.0.1:8800/spotify/callback")
        with self.assertRaises(ValueError):
            sp.login_url("no-es-un-id")
        q = urllib.parse.parse_qs(urllib.parse.urlparse(sp.login_url("a" * 32)).query)
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertNotIn("client_secret", q)
        with self.assertRaises(ValueError):
            sp.finish_login("code", "otro-state")

    def test_not_linked_until_a_refresh_token_exists(self):
        sp = musica.Spotify(self.path, "x")
        self.assertFalse(sp.linked())
        with self.assertRaises(musica.NotLinked):
            sp._access_token()


class BrainMusicTest(unittest.TestCase):
    def test_tool_maps_to_play_intent(self):
        self.assertIn("poner_musica", herramientas.FIXED_TOOLS)
        self.assertEqual(herramientas.to_intent("poner_musica", {"consulta": "Aitana", "que": "artista"}, {}),
                         {"do": "play", "query": "Aitana", "kind": "artista"})
        self.assertEqual(herramientas.to_intent("poner_musica", {"consulta": "x", "que": None}, {})["kind"], "cancion")


    def test_latest_video_tool(self):
        self.assertEqual(herramientas.to_intent("poner_video", {"consulta": "Folagor", "que": "ultimo_video"}, {}),
                         {"do": "video", "query": "Folagor", "latest": True})


class YoutubeTest(unittest.TestCase):
    def test_latest_skips_shorts(self):
        feed = ('<title>Folagor03</title><entry><link rel="alternate" href="https://www.youtube.com/shorts/aaa"/>'
                '<title>corto</title></entry><entry><link rel="alternate" href="https://www.youtube.com/watch?v=bbb"/>'
                '<title>Pok&#233;mon Ep.3</title></entry>')
        pages = iter(['"channelId":"UC' + "x" * 22 + '"', feed])
        orig, musica._yt_get = musica._yt_get, lambda url: next(pages)
        try:
            self.assertEqual(musica.youtube_latest("último vídeo de folagor"),
                             ("https://www.youtube.com/watch?v=bbb", "Folagor03", "Pokémon Ep.3"))
        finally:
            musica._yt_get = orig


if __name__ == "__main__":
    unittest.main()
