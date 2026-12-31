"""Regresiones de la auditoría (asistente y voz)."""
import datetime
import contextlib
import imaplib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aislado  # noqa

from sereno.acciones import confirmar, en_pantalla
from sereno.asistente import cerebro, flujo, frases, herramientas, llm, ordenes, reglas
from sereno.voz import transcripcion
from sereno import app, config, instancia, mcp, rutas, vigilantes
from sereno.asistente import laboratorio, nombres
from sereno.panel import servidor
from sereno.servicios import agenda, partida, recordatorios, tiempo
from sereno.windows import archivos, monitor, notificaciones
from sereno.servicios.correo import bandeja, candidaturas, clasificacion, comun, empresas, imap, textos
from test_correo import FakeImap


def brain():
    return cerebro.Brain("m", lambda intent: {}, lambda *a: "t", lambda token: {}, lambda *a: None, ".")


class PanelRequestTest(unittest.TestCase):
    def page(self, name):
        with open(os.path.join(os.path.dirname(servidor.__file__), "web", name), encoding="utf-8") as f:
            return f.read()

    def test_requests_have_a_timeout(self):
        for name in ("index.html", "tablet.html"):
            self.assertIn("x.timeout = ", self.page(name), name)

    def test_an_order_in_flight_blocks_the_next_one(self):
        html = self.page("index.html")
        ask = html[html.index("function ask("):html.index("function openAI(")]
        self.assertIn("if (asking) return;", ask)
        self.assertIn("setAsking(false)", ask)


class EarlyTest(unittest.TestCase):
    def test_take_gives_up_on_a_transcription_that_never_ends(self):
        early = transcripcion.Early(lambda *a: "", -50)
        early.job = {"valid": True, "text": "hola", "done": mock.Mock(wait=mock.Mock(return_value=False)), "pcm": b""}
        self.assertIsNone(early.take())


class ScreenStopTest(unittest.TestCase):
    def tearDown(self):
        en_pantalla.SCREEN["stop"] = None

    def test_a_finished_task_does_not_clear_a_newer_stop(self):
        newer = threading.Event()
        older = threading.Event()
        en_pantalla.SCREEN["stop"] = newer
        en_pantalla.release(older)
        self.assertIs(en_pantalla.SCREEN["stop"], newer)
        en_pantalla.release(newer)
        self.assertIsNone(en_pantalla.SCREEN["stop"])


class BadEscapeTest(unittest.TestCase):
    def test_invalid_escapes_do_not_break_the_stream(self):
        said = []
        stream = flujo.ReplyStream(said.append)
        stream.feed('{"acciones": [], "respuesta": "Uno \\z dos \\uZZZZ."}')
        stream.finish()
        self.assertIn("Uno z dos", stream.said)


class ConfirmByTextTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(ordenes.traza, "TRACE")
        patch.start()
        self.addCleanup(patch.stop)
        confirmar.PENDING.update(token="abc", intent={"action": "shutdown"}, until=time.time() + 60)
        self.addCleanup(confirmar.PENDING.update, token=None, intent=None, until=0)

    def test_a_typed_yes_runs_what_is_pending(self):
        with mock.patch.object(ordenes.acciones, "run", return_value={"reply": "hecho"}) as run:
            self.assertEqual(ordenes._ask("sí", None, None, None), {"reply": "hecho"})
        run.assert_called_once_with({"action": "shutdown"})

    def test_a_typed_no_drops_it(self):
        with mock.patch.object(ordenes.acciones, "run") as run:
            self.assertEqual(ordenes._ask("no, déjalo", None, None, None), {"reply": "Vale, lo dejo."})
        run.assert_not_called()
        self.assertIsNone(confirmar.PENDING["intent"])

    def test_confirmation_needs_a_yes(self):
        self.assertFalse(frases.is_yes("qué hora es"))
        self.assertTrue(frases.is_yes("vale, hazlo"))

    def test_an_expired_action_is_forgotten(self):
        confirmar.PENDING["until"] = time.time() - 1
        self.assertIsNone(confirmar.take_pending())
        self.assertIsNone(confirmar.PENDING["intent"])


class PauseTest(unittest.TestCase):
    def test_pausing_something_else_does_not_pause_the_music(self):
        for text in ("pausa el temporizador", "pausa el vídeo"):
            intent = reglas.interpret(text, {})
            self.assertNotEqual((intent or {}).get("action"), "media", text)


class NeverShutDownTest(unittest.TestCase):
    def test_panel_buttons_are_cancelled_too(self):
        actions = [{"herramienta": "boton_panel", "id": "restart"}]
        fixed = herramientas.fix_order(actions, "no apagues el pc")
        self.assertEqual([a["id"] for a in fixed], ["cancelshutdown"])


class ToolArgumentsTest(unittest.TestCase):
    def test_missing_arguments_are_refused(self):
        cases = [("musica", {"accion": None}), ("discord", {"accion": None}), ("escribir_texto", {"texto": None}),
                 ("poner_musica", {"consulta": None}), ("ventana", {"accion": None}), ("apagar_en", {"segundos": None})]
        for name, args in cases:
            with self.subTest(name), self.assertRaises(ValueError):
                herramientas.to_intent(name, args, {})


class BrainTest(unittest.TestCase):
    def test_memory_errors_do_not_break_the_order(self):
        b = brain()
        b.memory = mock.Mock(relevant=mock.Mock(side_effect=RuntimeError("x")))
        with mock.patch.object(b, "_think", return_value=None):
            b.ask("hola", {}, "")

    def test_claude_off_means_no_claude(self):
        b = brain()
        b.claude_off = True
        with mock.patch.object(b, "_call") as call:
            self.assertIsNone(b.ask("cuéntame algo", {}, ""))
        call.assert_not_called()

    def test_claude_taking_over_does_not_speak_a_second_time(self):
        b = brain()
        b.local_model = "m"

        def local(system, schema, prompt, stream=None):
            stream.spoken.append("Una frase.")
            raise RuntimeError("se cortó")
        answer = {"structured_output": {"respuesta": "Otra.", "acciones": []}}
        with mock.patch.object(b, "use_local", return_value=True), mock.patch.object(b, "_call_local", local), \
                mock.patch.object(b, "_call", return_value=answer) as call:
            data, provider = b._think({}, "Orden: x", lambda sentence: None)
        self.assertEqual((provider, len(call.call_args.args), b.said), ("claude", 3, ""))


class FieldsTest(unittest.TestCase):
    def test_zero_change_is_not_a_default_step(self):
        self.assertEqual(herramientas.to_intent("volumen_general", {"cambio": 0}, {})["delta"], 0)

    def test_the_reason_of_an_unknown_device_is_said(self):
        out, failed = brain()._run_tool("salida_audio", {"dispositivo": "no-existe"}, {"devices": []}, {})
        self.assertEqual((out, failed), ("Ese dispositivo no está.", True))


class LlmJsonTest(unittest.TestCase):
    def test_an_error_answer_is_reported_as_such(self):
        with mock.patch.object(llm, "_post", return_value={"error": "sin memoria"}):
            with self.assertRaisesRegex(RuntimeError, "sin memoria"):
                llm.llm_json("http://u", "m", [], {}, 0, 10, 1)

    def test_a_broken_stream_line_is_skipped(self):
        lines = [b'data: {roto\n', b'data: {"choices": [{"delta": {"content": "hola"}}]}\n', b"data: [DONE]\n"]
        response = mock.MagicMock()
        response.__enter__.return_value = lines
        with mock.patch.object(llm.urllib.request, "urlopen", return_value=response), \
                mock.patch.object(llm, "server_open", return_value=True):
            self.assertEqual(llm.llm_text("http://u", "m", [], 0, 10, 1)[0], "hola")


# ---------------------------------------------------------------- servicios y correo

def tmpfile(case, name, content=None):
    folder = tempfile.TemporaryDirectory()
    case.addCleanup(folder.cleanup)
    path = os.path.join(folder.name, name)
    if content is not None:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
    return path


def mail(sender="Ana Ruiz <ana@acme.com>", subject="Hola", date="2026-12-21T10:00:00Z", **extra):
    name, _, address = sender.partition(" <")
    return dict({"id": subject + date, "from": address.rstrip(">") or sender, "name": name if address else "",
                 "subject": subject, "date": date, "body": ""}, **extra)


class GraceTest(unittest.TestCase):
    def test_game_mode_and_sessions_share_the_grace(self):
        self.assertEqual(partida.GameMode().grace, partida.GRACE)


class AtomicWriteTest(unittest.TestCase):
    def test_a_write_that_fails_keeps_the_old_file(self):
        path = tmpfile(self, "x.json", '{"a": 1}')
        with self.assertRaises(TypeError):
            rutas.write_json(path, {"a": object()})
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"a": 1})
        self.assertEqual(os.listdir(os.path.dirname(path)), ["x.json"])

    def test_history_survives_a_cut_write(self):
        sessions = partida.Sessions(tmpfile(self, "p.json", '[{"game": "A", "start": 1, "secs": 5}]'))
        sessions.update("B", {}, now=1_800_000_000)
        with mock.patch.object(partida.json, "dump", side_effect=OSError):
            try:
                sessions.update(None, {}, now=1_800_000_900)
                sessions.update(None, {}, now=1_800_000_960)
            except OSError:
                pass
        self.assertEqual(sessions._history()[0]["game"], "A")


class SessionRestartTest(unittest.TestCase):
    T0 = 1_800_000_000

    def test_the_game_in_course_survives_a_restart(self):
        path = tmpfile(self, "p.json")
        partida.Sessions(path).update("Elden Ring", {}, now=self.T0)
        first = partida.Sessions(path)
        first.update("Elden Ring", {}, now=self.T0 + 100)
        self.assertEqual(first.current["start"], self.T0)

    def test_a_session_left_long_ago_is_closed_where_it_was_last_seen(self):
        path = tmpfile(self, "p.json")
        before = partida.Sessions(path)
        before.update("Elden Ring", {}, now=self.T0)
        before.update("Elden Ring", {}, now=self.T0 + 600)
        after = partida.Sessions(path)
        after.update(None, {}, now=self.T0 + 90_000)
        self.assertEqual(after._history()[-1]["secs"], 600)

    def test_played_today_survives_a_clock_before_1970(self):
        sessions = partida.Sessions(tmpfile(self, "p.json"))
        with mock.patch.object(partida.time, "mktime", side_effect=OverflowError):
            sessions.played_today(now=self.T0)


class VramRetryTest(unittest.TestCase):
    def test_freeing_the_vram_is_retried(self):
        brain = mock.MagicMock(local_model="qwen")
        brain.free_gpu.side_effect = [OSError("ollama"), ["qwen"]]
        game = mock.MagicMock()
        game.update.side_effect = ["start", None]
        stats = mock.MagicMock(gpu={}, temps={})
        with mock.patch.object(vigilantes.partida, "running_game", return_value="Juego"), \
                mock.patch.multiple(vigilantes.app, create=True, BRAIN=brain, GAME=game, SESSIONS=mock.MagicMock(),
                                    STATS=stats, VOICE=mock.MagicMock(), CONFIG={}), \
                mock.patch.object(vigilantes.time, "sleep", side_effect=[None, StopIteration]), \
                self.assertRaises(StopIteration):
            vigilantes.watch_games()
        self.assertEqual(brain.free_gpu.call_count, 2)


class WeatherTest(unittest.TestCase):
    DAILY = {"temperature_2m_max": [20, 22], "temperature_2m_min": [10, 11],
             "precipitation_probability_max": [0, 0], "weather_code": [0]}

    def test_without_current_conditions_it_still_answers(self):
        said = tiempo.describe("Madrid", {"daily": self.DAILY})
        self.assertIn("20", said)

    def test_a_short_code_list_does_not_break_tomorrow(self):
        said = tiempo.describe("Madrid", {"daily": self.DAILY}, "manana")
        self.assertIn("22", said)

    def test_the_city_cache_is_bounded(self):
        with mock.patch.dict(tiempo._places, {}, clear=True), \
                mock.patch.object(tiempo, "_get", return_value={"results": []}):
            for i in range(500):
                tiempo.place("ciudad%d" % i)
            self.assertLess(len(tiempo._places), 250)


class ImapErrorTest(unittest.TestCase):
    def fetch(self, fake):
        return imap.fetch("yo@gmail.com", "x", imap=fake)

    def test_a_message_that_fails_does_not_lose_the_rest(self):
        class Broken(FakeImap):
            def uid(self, command, *args):
                if command == "FETCH" and int(args[0]) == 2:
                    raise imaplib.IMAP4.error("FETCH BAD")
                return super().uid(command, *args)

        raw = b"From: Ana <ana@acme.com>\r\nSubject: Hola %d\r\nDate: Mon, 21 Dec 2026 10:00:00 +0000\r\n\r\nx"
        self.assertEqual(len(self.fetch(Broken({n: raw % n for n in (1, 2, 3)}))), 2)

    def test_a_failed_search_is_an_error_not_an_empty_inbox(self):
        class NoSearch(FakeImap):
            def uid(self, command, *args):
                if command == "SEARCH":
                    return "NO", [b""]
                return super().uid(command, *args)

        with self.assertRaises(comun.MailError):
            self.fetch(NoSearch({}))


class MailboxBackoffTest(unittest.TestCase):
    def test_a_failing_server_is_not_hammered(self):
        box = bandeja.Mailbox(os.path.dirname(tmpfile(self, "x")))
        calls = []

        def failing(*_):
            calls.append(1)
            raise comun.MailError("red", "sin red")

        box.ensure(failing)
        box.ensure(failing)
        self.assertEqual(len(calls), 1)


class CodeSubjectTest(unittest.TestCase):
    def test_a_person_talking_about_a_code_is_not_noise(self):
        msg = mail(subject="El código de verificación que me pediste", body="Te lo paso mañana, un saludo")
        self.assertNotEqual(clasificacion.classify(msg), "ruido")


class CompanyTest(unittest.TestCase):
    def test_a_shared_start_of_word_is_not_the_same_company(self):
        for a, b in (("Meta", "Metadata"), ("Saga", "Sagardo"), ("Avanza", "Avanzada")):
            self.assertFalse(empresas.same_company(a, b), (a, b))

    def test_a_longer_name_of_the_same_company_still_matches(self):
        self.assertTrue(empresas.same_company("Cívica", "Cívica Soft"))
        self.assertTrue(empresas.same_company("NTT Data Spain", "NTT Data"))

    def test_a_surname_particle_is_not_the_name(self):
        self.assertNotEqual(empresas._person_name(mail("De la Fuente, Marta <m@acme.com>")).lower(), "de")


class RankedTest(unittest.TestCase):
    def test_the_newest_news_of_a_company_wins(self):
        old = mail(subject="Entrevista", date="2026-12-01T10:00:00Z", kind="respuesta")
        new = mail(subject="No seguimos", date="2026-12-20T10:00:00Z", kind="respuesta")
        analyses = {old["id"]: {"tipo": "entrevista", "empresa": "Acme"},
                    new["id"]: {"tipo": "rechazo", "empresa": "Acme"}}
        self.assertEqual(textos._ranked([old, new], analyses), [new])

    def test_a_long_summary_is_not_cut_mid_word(self):
        msgs = [mail(subject="s%d" % i, kind="respuesta") for i in range(3)]
        analyses = {m["id"]: {"tipo": "avance", "empresa": "Empresa%d %s" % (i, "palabra " * 80),
                              "resumen": "palabra " * 80, "fuente": "llm"} for i, m in enumerate(msgs)}
        said = textos.spoken_summary(msgs, analyses, datetime.datetime(2026, 12, 21, 12))
        self.assertLessEqual(len(said), 451)
        self.assertTrue(said.endswith("."), said[-20:])


class ApplicationsTest(unittest.TestCase):
    def test_an_undated_message_is_applied_last(self):
        apps = candidaturas.Applications(tmpfile(self, "c.json"))
        seen = []
        with mock.patch.object(apps, "apply", side_effect=lambda m, *_: seen.append(m["id"]) or False), \
                mock.patch.object(apps, "save"):
            apps.apply_all([mail(subject="sin", date="", kind="ruido"), mail(subject="con", kind="ruido")], {})
        self.assertEqual(seen[-1], "sin")

    def test_a_file_with_the_wrong_shape_is_ignored(self):
        for content in ("[]", '{"seen": 1}', '{"items": [1, {"x": 2}]}'):
            self.assertEqual(candidaturas.Applications(tmpfile(self, "c.json", content)).items, [], content)


class BadFilesTest(unittest.TestCase):
    def test_reminders_skip_entries_of_the_wrong_type(self):
        for content in ('5', '{"a": 1}', '[{"due": "mañana", "text": "x"}, {"due": 1, "text": null}]'):
            self.assertEqual(recordatorios.Reminders(path=tmpfile(self, "r.json", content)).pending, [], content)

    def test_a_broken_config_does_not_stop_the_panel(self):
        for content in ('{"port": 8800,', "[1]", '{"version": 3, "actions": [1, {"label": "x"}]}'):
            path = tmpfile(self, "panel-config.json", content)
            with mock.patch.object(rutas, "CONFIG", path):
                cfg = config.load_config()
            self.assertIn("actions", cfg, content)
            backups = [n for n in os.listdir(os.path.dirname(path)) if n.endswith(".roto")]
            if not content.startswith('{"version"'):
                self.assertEqual(len(backups), 1, content)


class RutasTest(unittest.TestCase):
    def test_use_with_no_arguments_goes_back_to_the_defaults(self):
        data, cfg = rutas.DATA, rutas.CONFIG
        self.addCleanup(rutas.use, data, cfg)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SERENO_DATA", None)
            os.environ.pop("SERENO_CONFIG", None)
            rutas.use()
            self.assertEqual(rutas.DATA, os.path.join(rutas.ROOT, "data"))
            self.assertEqual(rutas.CONFIG, os.path.join(rutas.ROOT, "panel-config.json"))


class ConfigWriteTest(unittest.TestCase):
    def setUp(self):
        self.path = tmpfile(self, "panel-config.json")
        self.addCleanup(rutas.use, rutas.DATA, rutas.CONFIG)
        rutas.use(rutas.DATA, self.path)

    def write(self, cfg):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)

    def saved(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def test_the_running_panel_keeps_what_was_edited_by_hand(self):
        self.write({"ciudad": "Madrid", "tokens": [], "private": True})
        with mock.patch.object(app, "CONFIG", {"ciudad": "", "tokens": ["t"], "voice": False}):
            config.save_live_config()
        saved = self.saved()
        self.assertEqual((saved["ciudad"], saved["tokens"], saved["voice"]), ("Madrid", ["t"], False))
        self.assertNotIn("private", saved)

    def test_an_empty_pin_gets_a_random_one_that_is_shown(self):
        self.write({"pin": "", "version": config.CONFIG_VERSION, "actions": []})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cfg = config.load_config()
        pin = "".join(c for c in out.getvalue() if c.isdigit())
        self.assertEqual(len(pin), 6, out.getvalue())
        self.assertTrue(config.verify_pin(pin, cfg["pin"]))

    def test_the_example_does_not_ship_a_pin(self):
        with open(os.path.join(rutas.ROOT, "panel-config.example.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["pin"], "")


class NotificationsPathTest(unittest.TestCase):
    def test_a_hash_in_the_folder_name_is_not_a_url_fragment(self):
        path = tmpfile(self, "wpn.db")
        folder = os.path.join(os.path.dirname(path), "a#b %20")
        os.mkdir(folder)
        path = os.path.join(folder, "wpn.db")
        db = sqlite3.connect(path)
        db.executescript("CREATE TABLE Notification(HandlerId, Payload, ArrivalTime, Type);"
                         "CREATE TABLE NotificationHandler(RecordId, PrimaryId);")
        db.close()
        self.assertEqual(notificaciones.read(path), [])


class PanelRoutesTest(unittest.TestCase):
    def get(self, path):
        handler = servidor.Handler.__new__(servidor.Handler)
        handler.path = path
        for name in ("_blocked", "_authed", "_send", "_google", "_spotify", "_static", "send_error"):
            setattr(handler, name, mock.Mock(return_value=None))
        handler._blocked.return_value = False
        handler._authed.return_value = True
        with mock.patch.object(app, "VOICE", mock.MagicMock(clips={})):
            handler.do_GET()
        return handler

    def test_only_google_and_spotify_paths_go_to_them(self):
        self.assertFalse(self.get("/googlexyz")._google.called)
        self.assertFalse(self.get("/spotifyxyz")._spotify.called)
        self.assertTrue(self.get("/google/callback")._google.called)
        self.assertTrue(self.get("/spotify")._spotify.called)

    def test_a_superscript_digit_is_not_a_number(self):
        with mock.patch.object(servidor.traza, "TRACE") as trace:
            self.get("/api/traza?since=%C2%B2")
        trace.snapshot.assert_called_once_with(0)
        self.assertEqual(self.get("/api/tts?id=%C2%B2")._send.call_args[0][0], 404)

    def test_the_logo_is_served_as_an_image(self):
        self.assertEqual(servidor.MIME.get(".svg"), "image/svg+xml")

    def test_the_pages_load_nothing_from_google(self):
        for page in ("index.html", "tablet.html"):
            with open(os.path.join(os.path.dirname(servidor.__file__), "web", page), encoding="utf-8") as f:
                self.assertNotIn("fonts.g", f.read(), page)


class ArgumentsTest(unittest.TestCase):
    def test_permitir_without_an_address_explains_instead_of_starting_the_panel(self):
        out = io.StringIO()
        with mock.patch.object(app, "setup"), mock.patch.object(instancia, "acquire", return_value=False) as acquire, \
                contextlib.redirect_stdout(out):
            app.main(["--permitir"])
        self.assertIn("--permitir IP", out.getvalue())
        acquire.assert_not_called()


class McpBadAnswersTest(unittest.TestCase):
    def call(self, name, answer, args=None):
        panel = mock.Mock(call=mock.Mock(side_effect=answer) if isinstance(answer, Exception)
                          else mock.Mock(return_value=answer))
        return mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": name, "arguments": args or {"texto": "hola"}}}, panel)

    def test_an_unexpected_answer_is_an_error_not_a_crash(self):
        self.assertIn("error", self.call("orden", None))
        self.assertIn("error", self.call("estado", RuntimeError("x")))

    def test_the_state_without_a_memory_reading(self):
        self.assertNotIn("ram_gb", mcp.summary({"cpu": 1, "ram_total": 8 * 2 ** 30, "ram_used": None}))

    def test_it_starts_before_there_is_a_config(self):
        missing = tmpfile(self, "no-config.json")
        self.assertEqual(mcp.Panel(missing, missing + ".token").url, "http://127.0.0.1:8800")


class SmallThingsTest(unittest.TestCase):
    def test_correcting_nothing(self):
        names = nombres.Names(tmpfile(self, "nombres.json"))
        self.assertEqual(names.correct(None), "")

    def test_the_status_without_a_memory_reading(self):
        reply = monitor.status_reply({"cpu": 5, "ram_used": None, "ram_total": None})
        self.assertIn("Procesador al 5%", reply)
        self.assertNotIn("memoria", reply)

    def test_an_impossible_date_in_the_log(self):
        self.assertIsNone(agenda._entry_date("## 31 feb 2026"))

    def test_one_corrupt_line_does_not_empty_the_lab_summary(self):
        row = {"t": "2026-01-02 10:00", "caso": "a", "ok": True}
        path = tmpfile(self, "resultados.jsonl", "\n".join(
            [json.dumps(row), '{"t": "2026-01-0', "[1]", json.dumps(dict(row, ok=False))]))
        lab = laboratorio.Lab.__new__(laboratorio.Lab)
        lab.folder = os.path.dirname(path)
        out = lab.summary("2026-01-02")
        self.assertEqual((out["pruebas"], out["bien"], len(out["fallos"])), (2, 1, 1))


class JunctionTest(unittest.TestCase):
    def test_a_junction_cannot_lead_out_of_the_users_folders(self):
        root = os.path.dirname(tmpfile(self, "x"))
        base, outside = os.path.join(root, "docs"), os.path.join(root, "outside")
        os.mkdir(base)
        os.mkdir(outside)
        link = os.path.join(base, "link")
        subprocess.run(["cmd", "/c", "mklink", "/J", link, outside], check=True, capture_output=True)
        self.addCleanup(os.rmdir, link)
        with mock.patch.object(archivos, "known_folder", return_value=base):
            with self.assertRaises(ValueError):
                archivos.resolve("Documentos/link/a.txt")
            self.assertEqual(archivos.resolve("Documentos/a.txt")[0], os.path.join(base, "a.txt"))


class McpLoginTest(unittest.TestCase):
    """The PIN is stored hashed, so the MCP server cannot log in with what panel-config.json holds."""

    def setUp(self):
        pin = app.CONFIG.get("pin")
        self.addCleanup(app.CONFIG.__setitem__, "pin", pin)
        app.CONFIG["pin"] = config.hash_pin("246810")
        ready, servers = threading.Event(), []

        class LocalServer(servidor.PanelServer):
            def __init__(self, address, handler):
                super().__init__(("127.0.0.1", 0), handler)
                servers.append(self)

            def serve_forever(self):
                ready.set()
                super().serve_forever(0.01)

        for patcher in (mock.patch.object(servidor, "PanelServer", LocalServer),
                        mock.patch.object(servidor, "print", create=True)):
            patcher.start()
            self.addCleanup(patcher.stop)
        thread = threading.Thread(target=servidor.serve, args=(0,), daemon=True)
        thread.start()
        self.assertTrue(ready.wait(5))
        self.addCleanup(servers[0].server_close)
        self.addCleanup(servers[0].shutdown)
        self.config_path = tmpfile(self, "panel-config.json", json.dumps(
            {"port": servers[0].server_address[1], "pin": app.CONFIG["pin"]}))

    def panel(self):
        return mcp.Panel(self.config_path, rutas.data("mcp-token"))

    def test_the_mcp_server_gets_in_with_a_hashed_pin(self):
        self.assertIsInstance(self.panel().call("/api/settings"), dict)

    def test_an_mcp_server_started_before_the_panel_picks_up_the_new_token(self):
        panel = self.panel()
        panel.token = "de-un-arranque-anterior"
        self.assertIsInstance(panel.call("/api/settings"), dict)

    def test_the_local_token_only_works_from_this_pc(self):
        token = self.panel().token
        for ip, allowed in (("127.0.0.1", True), ("::1", True), ("192.168.1.20", False)):
            handler = servidor.Handler.__new__(servidor.Handler)
            handler.client_address = (ip, 50000)
            handler.headers = {"Cookie": "pt=" + token}
            self.assertEqual(handler._authed(), allowed, ip)


class InstallerTest(unittest.TestCase):
    def test_the_installer_parses(self):
        script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "instalar.ps1")
        check = ("$errores = $null; [void][System.Management.Automation.Language.Parser]::ParseFile("
                 "$env:SCRIPT, [ref]$null, [ref]$errores); $errores | ForEach-Object "
                 "{ '{0}: {1}' -f $_.Extent.StartLineNumber, $_.Message }")
        out = subprocess.run(["powershell", "-NoProfile", "-Command", check], capture_output=True, text=True,
                             env=dict(os.environ, SCRIPT=script), check=True)
        self.assertEqual(out.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
