"""Claude prestarted on every wake word, the memory's search by meaning and writing in Google Calendar."""
import datetime
import io
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.asistente import cerebro, llm, memoria  # noqa: E402
from sereno.servicios import calendario, calendario_google  # noqa: E402
import aislado  # noqa: E402,F401  (sets up Sereno with a temporary data folder)
from sereno import app  # noqa: E402
from sereno.acciones import info  # noqa: E402


class PrestartTest(unittest.TestCase):
    def brain(self, **kw):
        return cerebro.Brain("m", lambda i: "", lambda i: None, lambda: "", lambda *_: None, ".",
                             local_model="local", use_local=lambda: True, **kw)

    def test_the_wake_word_also_prepares_claude_when_the_local_model_goes_first(self):
        b = self.brain()
        with mock.patch.object(b, "_prestart") as prestart, mock.patch.object(cerebro, "loaded_models",
                                                                               return_value={"local": ["1"]}), \
                mock.patch.object(cerebro, "_post", return_value={}):
            self.assertTrue(b.warm(lambda: {}))
            for _ in range(50):
                if prestart.called:
                    break
                time.sleep(0.01)
        prestart.assert_called_once()

    def test_it_can_be_turned_off(self):
        b = self.brain(prestart_always=False)
        with mock.patch.object(b, "_prestart") as prestart, mock.patch.object(cerebro, "loaded_models",
                                                                               return_value={"local": ["1"]}), \
                mock.patch.object(cerebro, "_post", return_value={}):
            b.warm(lambda: {})
            time.sleep(0.05)
        prestart.assert_not_called()


# A tiny fake embedding: one dimension per idea, so "martes" and "semana" land close and "café" far.
IDEAS = [("martes", "lunes", "semana", "dia"), ("juega", "jugar", "partida", "juego"), ("cafe", "desayuno"),
         ("paella", "comer", "comida", "arroz"), ("perro", "mascota")]


def fake_embed(texts, query=False):
    out = []
    for text in texts:
        low = memoria._words(text)
        out.append([float(sum(1 for w in low for idea_word in idea if w.startswith(idea_word))) + 0.01
                    for idea in IDEAS])
    return out


class MeaningTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.mem = memoria.Memory(os.path.join(self.dir.name, "m.db"), embed=fake_embed, min_score=0.8)

    def tearDown(self):
        self.mem.db.close()
        self.dir.cleanup()

    def texts(self, rows):
        return [r["text"] for r in rows]

    def test_finds_by_meaning_what_shares_no_word(self):
        self.mem.save("Juega a la consola los martes", "hecho")
        self.mem.save("Le gusta el café solo", "hecho")
        self.assertEqual(self.texts(self.mem.relevant("¿qué partida tengo esta semana?")),
                         ["Juega a la consola los martes"])

    def test_memories_saved_without_the_model_get_their_vector_later(self):
        off = memoria.Memory(os.path.join(self.dir.name, "m.db"))
        off.save("Le encanta la paella", "hecho")
        off.db.close()
        self.assertEqual(self.texts(self.mem.relevant("¿qué me gusta comer?")), ["Le encanta la paella"])

    def test_without_the_model_it_searches_by_words_and_waits_before_trying_again(self):
        calls = []

        def broken(texts, query=False):
            calls.append(texts)
            raise OSError("LM Studio no está")
        mem = memoria.Memory(os.path.join(self.dir.name, "m2.db"), embed=broken)
        mem.save("Juega los martes", "hecho")
        self.assertEqual(self.texts(mem.relevant("¿qué hago los martes?")), ["Juega los martes"])
        self.assertEqual(len(calls), 1)  # after the first failure it is not asked on every order
        mem.db.close()

    def test_not_while_gaming(self):
        embed = mock.Mock(side_effect=fake_embed)
        embed.ready = lambda: False
        mem = memoria.Memory(os.path.join(self.dir.name, "m3.db"), embed=embed)
        mem.save("Juega los martes", "hecho")
        mem.relevant("¿qué hago esta semana?")
        embed.assert_not_called()
        mem.db.close()

    def test_nomic_prefixes(self):
        with mock.patch.object(llm, "_post", return_value={"data": [{"index": 0, "embedding": [1.0]}]}) as post:
            llm.Embedder(model="text-embedding-nomic-embed-text-v1.5")(["hola"], query=True)
        self.assertEqual(post.call_args[0][1]["input"], ["search_query: hola"])


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class GoogleCalendarTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.requests = []

    def tearDown(self):
        self.dir.cleanup()

    def opener(self, *replies):
        queue = list(replies)

        def open_(req, timeout=None):
            self.requests.append(req)
            answer = queue.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return Reply(json.dumps(answer).encode())
        return open_

    def calendar(self, *replies):
        return calendario_google.GoogleCalendar(os.path.join(self.dir.name, "google.json"),
                                                "http://127.0.0.1:8800/google/callback", opener=self.opener(*replies))

    def link(self, cal):
        url = cal.login_url("123.apps.googleusercontent.com", "secreto")
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        self.assertEqual(query["scope"], calendario_google.SCOPE)
        self.assertEqual(query["code_challenge_method"], "S256")
        self.assertEqual(query["access_type"], "offline")
        cal.finish_login("codigo", query["state"])

    def test_link_then_create_a_timed_event(self):
        cal = self.calendar({"access_token": "a", "refresh_token": "r", "expires_in": 3600}, {"id": "ev1"})
        self.assertFalse(cal.linked())
        self.link(cal)
        self.assertTrue(cal.linked())
        self.assertEqual(cal.create("Dentista", datetime.date(2027, 3, 2), datetime.time(17, 0)), "ev1")
        token_form = dict(urllib.parse.parse_qsl(self.requests[0].data.decode()))
        self.assertEqual(token_form["grant_type"], "authorization_code")
        self.assertIn("code_verifier", token_form)
        body = json.loads(self.requests[1].data)
        self.assertEqual(body["summary"], "Dentista")
        self.assertTrue(body["start"]["dateTime"].startswith("2027-03-02T17:00:00"))
        self.assertTrue(body["end"]["dateTime"].startswith("2027-03-02T18:00:00"))
        self.assertEqual(self.requests[1].headers["Authorization"], "Bearer a")

    def test_all_day_event_ends_the_next_day(self):
        body = calendario_google.GoogleCalendar.event_body("Viaje", datetime.date(2027, 12, 31))
        self.assertEqual(body["start"], {"date": "2027-12-31"})
        self.assertEqual(body["end"], {"date": "2028-01-01"})

    def test_a_bad_state_or_client_is_refused_and_nothing_is_saved(self):
        cal = self.calendar()
        with self.assertRaises(ValueError):
            cal.login_url("no-es-un-cliente", "x")
        cal.login_url("123.apps.googleusercontent.com", "secreto")
        with self.assertRaises(ValueError):
            cal.finish_login("codigo", "otro-state")
        self.assertFalse(cal.linked())

    def test_a_revoked_link_asks_to_link_again(self):
        cal = self.calendar({"access_token": "a", "refresh_token": "r"},
                            urllib.error.HTTPError("u", 400, "bad", {}, None))
        self.link(cal)
        cal.access = None
        with self.assertRaises(calendario.CalendarError):
            cal.create("Cena", datetime.date(2027, 3, 2), datetime.time(21, 0))
        self.assertFalse(cal.linked())

    def test_events_go_to_google_once_linked(self):
        google, icloud = mock.Mock(), mock.Mock()
        with mock.patch.object(app, "GOOGLE_CALENDAR", google), mock.patch.object(app, "CALENDAR", icloud), \
                mock.patch.dict(app.CONFIG, {}, clear=False):
            app.CONFIG.pop("calendario_destino", None)
            google.linked.return_value = False
            self.assertIs(info.target_calendar(), icloud)
            google.linked.return_value = True
            self.assertIs(info.target_calendar(), google)
            app.CONFIG["calendario_destino"] = "icloud"
            self.assertIs(info.target_calendar(), icloud)



class SpeechModelPrecisionTest(unittest.TestCase):
    """On a CPU without VNNI the int8 Parakeet wrote nonsense, so every order fell back to Vosk's small model."""

    def model(self, features, precision="auto"):
        from sereno.voz import transcripcion
        with mock.patch.object(transcripcion.threading, "Thread"), \
                mock.patch("numpy._core._multiarray_umath.__cpu_features__", features, create=True):
            return transcripcion.Parakeet("models/parakeet", precision=precision)

    def test_full_precision_without_vnni(self):
        self.assertEqual(self.model({"AVX2": True, "AVX512VNNI": False}).precision, "fp32")

    def test_int8_with_vnni(self):
        self.assertEqual(self.model({"AVX2": True, "AVX512VNNI": True}).precision, "int8")

    def test_the_config_can_force_either(self):
        self.assertEqual(self.model({"AVX512VNNI": True}, "fp32").precision, "fp32")
        self.assertEqual(self.model({"AVX512VNNI": False}, "int8").precision, "int8")

    def test_each_precision_loads_from_its_own_folder(self):
        from sereno.voz import transcripcion
        loaded = {}
        fake = mock.Mock()
        fake.load_model = lambda name, folder, quantization=None, sess_options=None: loaded.update(
            folder=folder, quantization=quantization) or "modelo"
        with mock.patch.dict(sys.modules, {"onnx_asr": fake, "onnxruntime": mock.Mock()}), \
                mock.patch.object(transcripcion.threading, "Thread"):
            p = transcripcion.Parakeet("models/parakeet", precision="fp32")
            p._load("models/parakeet", 4)
            self.assertEqual(loaded, {"folder": "models/parakeet-fp32", "quantization": None})
            p = transcripcion.Parakeet("models/parakeet", precision="int8")
            p._load("models/parakeet", 4)
            self.assertEqual(loaded, {"folder": "models/parakeet", "quantization": "int8"})


if __name__ == "__main__":
    unittest.main()
