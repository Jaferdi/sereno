import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.windows import archivos  # noqa: E402
from sereno.asistente import reglas  # noqa: E402
from sereno.asistente import cerebro  # noqa: E402
from sereno.asistente import herramientas  # noqa: E402
from sereno.asistente import memoria  # noqa: E402


class MemoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mem = memoria.Memory(os.path.join(self.tmp.name, "m.db"))

    def tearDown(self):
        self.mem.db.close()
        self.tmp.cleanup()

    def test_save_and_recall_ignores_accents(self):
        self.mem.save("Su ciudad es Málaga", "identidad")
        self.mem.save("Juega a Rocket League por las tardes", "hecho")
        texts = [m["text"] for m in self.mem.relevant("qué tiempo hace en malaga")]
        self.assertIn("Su ciudad es Málaga", texts)

    def test_repeated_memory_is_not_duplicated(self):
        _, new1 = self.mem.save("Prefiere la música baja por la noche", "preferencia")
        _, new2 = self.mem.save("prefiere la musica baja por la noche", "preferencia")
        self.assertTrue(new1)
        self.assertFalse(new2)
        self.assertEqual(len(self.mem.export()), 1)

    def test_only_relevant_memories_are_sent(self):
        for i in range(40):
            self.mem.save("Dato de relleno numero %d sobre plantas" % i)
        self.mem.save("Su perro se llama Toby")
        sent = self.mem.relevant("cómo se llama mi perro")
        self.assertLessEqual(len(sent), 5 + 8)
        self.assertEqual(sent[0]["text"], "Su perro se llama Toby")

    def test_forget_is_soft(self):
        self.mem.save("Su ciudad es Málaga", "identidad")
        self.assertEqual(self.mem.forget("ciudad málaga"), "Su ciudad es Málaga")
        self.assertEqual(self.mem.relevant("málaga"), [])
        self.assertEqual(self.mem.db.execute("SELECT count(*) FROM memories").fetchone()[0], 1)


class BrainToolsTest(unittest.TestCase):
    def test_schema_offers_memory_tools(self):
        props = herramientas.build_schema({})["properties"]["acciones"]["items"]["properties"]
        self.assertIn("recordar", props["herramienta"]["enum"])
        self.assertIn("olvidar", props["herramienta"]["enum"])
        self.assertIn("tipo", props)

    def test_remember_goes_to_memory_not_to_pc(self):
        saved, ran = [], []

        class FakeMemory:
            def save(self, text, kind):
                saved.append((text, kind))

            def forget(self, text):
                return None

        brain = cerebro.Brain("m", ran.append, lambda i: None, lambda: "", lambda *_: None, ".", memory=FakeMemory())
        self.assertEqual(brain._run_tool("recordar", {"texto": "Su ciudad es Málaga", "tipo": "identidad"}, {}, {}),
                         ("", False))
        self.assertEqual(saved, [("Su ciudad es Málaga", "identidad")])
        self.assertEqual(ran, [])
        self.assertTrue(brain._run_tool("olvidar", {"texto": "nada"}, {}, {})[1])

    def test_questions_never_store_memories(self):
        saved = []
        mem = type("M", (), {"save": lambda s, t, k: saved.append(t), "forget": lambda s, t: None})()
        brain = cerebro.Brain("m", lambda i: "", lambda i: None, lambda: "", lambda *_: None, ".", memory=mem)
        for order in ("cómo se llama mi perro", "¿Te acuerdas de mi ciudad?", "qué sabes de mí"):
            brain.order = order
            brain._run_tool("recordar", {"texto": "Su perro se llama Toby"}, {}, {})
        self.assertEqual(saved, [])
        brain.order = "recuerda que mi perro se llama Toby"
        brain._run_tool("recordar", {"texto": "Su perro se llama Toby"}, {}, {})
        self.assertEqual(saved, ["Su perro se llama Toby"])

    def test_goodnight_asks_then_shuts_down_in_15_s_and_offers_cancel(self):
        self.assertEqual(herramientas.to_intent("buenas_noches", {"segundos": None}, {}),
                         {"do": "goodnight", "say": "", "shutdown": 15})
        self.assertEqual(herramientas.to_intent("buenas_noches", {"segundos": 3600}, {})["shutdown"], 3600)
        rule = reglas.interpret("buenas noches jarvis", {})
        self.assertEqual((rule["do"], rule["shutdown"]), ("goodnight", 15))
        self.assertIn("confirm", rule)

        ran, parked = [], []
        brain = cerebro.Brain("m", lambda i: ran.append(i) or "", lambda i: parked.append(i), lambda: "",
                              lambda *_: None, ".")
        pending = {}
        brain._run_tool("buenas_noches", {"segundos": None}, {}, pending)
        self.assertEqual(parked[0]["do"], "goodnight")
        self.assertEqual(ran[0]["do"], "goodnight")  # this fake park() keeps nothing, so it runs
        self.assertEqual(pending, {"cancel": "cancelshutdown"})

    def test_a_no_never_confirms_what_is_pending(self):
        confirmed = []
        brain = cerebro.Brain("m", lambda i: "", lambda i: None, lambda: confirmed.append(1) or "Apagando.",
                              lambda *_: None, ".")
        for order in ("no apagues el ordenador todavía", "no", "espera", "cancela eso"):
            brain.order = order
            brain._run_tool("confirmar_pendiente", {}, {}, {})
        self.assertEqual(confirmed, [])
        for order in ("sí", "vale, hazlo", "sí, no te preocupes", "dale"):
            brain.order = order
            brain._run_tool("confirmar_pendiente", {}, {}, {})
        self.assertEqual(len(confirmed), 4)

    def test_a_no_to_shutting_down_cancels_the_shutdown(self):
        # The local model answers "no apagues" with confirmar_pendiente and says it cancelled; blocking it alone
        # left the goodnight shutdown running.
        ran = []
        brain = cerebro.Brain("m", lambda i: ran.append(i) or "", lambda i: None, lambda: "Apagando.",
                              lambda *_: None, ".")
        for order in ("no apagues el ordenador todavía", "que no se apague", "no, espera, no lo apagues"):
            ran.clear()
            brain.order = order
            brain._run_tool("confirmar_pendiente", {}, {}, {})
            self.assertEqual(ran, [{"do": "action", "id": "cancelshutdown"}], order)
        for order in ("no", "espera", "cancela eso"):
            ran.clear()
            brain.order = order
            brain._run_tool("confirmar_pendiente", {}, {}, {})
            self.assertEqual(ran, [], order)

    def test_a_new_volume_wins_over_silenciar_false(self):
        self.assertEqual(herramientas.to_intent("volumen_general", {"nivel": 35, "silenciar": False}, {}),
                         {"do": "volume", "level": 35})
        self.assertEqual(herramientas.to_intent("volumen_general", {"cambio": -10, "silenciar": False}, {}),
                         {"do": "volume", "delta": -10})
        self.assertEqual(herramientas.to_intent("volumen_general", {"silenciar": False}, {}), {"do": "mute", "on": False})
        self.assertEqual(herramientas.to_intent("volumen_general", {"silenciar": True, "nivel": 20}, {}),
                         {"do": "mute", "on": True})
        ctx = {"apps": [{"app": "spotify.exe", "name": "Spotify"}]}
        self.assertEqual(herramientas.to_intent("volumen_app", {"app": "Spotify", "cambio": -15, "silenciar": False}, ctx),
                         {"do": "app", "app": "spotify.exe", "delta": -15})


class LocalSchemaTest(unittest.TestCase):
    def test_each_tool_gets_only_its_own_fields(self):
        ctx = {"devices": [{"id": "x", "label": "HyperX"}], "apps": [{"app": "discord.exe", "name": "Discord"}],
               "games": [{"appid": "1", "name": "Rocket League"}], "actions": [{"id": "lock", "label": "Bloquear"}]}
        variants = {v["properties"]["herramienta"]["enum"][0]: v
                    for v in herramientas.build_schema_local(ctx)["properties"]["acciones"]["items"]["anyOf"]}
        tools = herramientas.build_schema(ctx)["properties"]["acciones"]["items"]["properties"]["herramienta"]["enum"]
        self.assertEqual(set(variants), set(tools) | {"consultar_internet"})
        self.assertEqual(list(variants["recordatorio"]["properties"]), ["herramienta", "segundos", "hora", "texto"])
        self.assertEqual(variants["ventana"]["properties"]["accion"]["anyOf"][0]["enum"], herramientas.WINDOW_ACTIONS)
        self.assertEqual(variants["estado_pc"]["required"], ["herramienta"])
        self.assertEqual(set(herramientas.TOOL_FIELDS) - set(tools), set())

    def test_argument_less_actions_on_small_talk_are_dropped(self):
        noise = [{"herramienta": "salida_audio", "dispositivo": None},
                 {"herramienta": "volumen_general", "nivel": None, "cambio": None, "silenciar": None}]
        self.assertEqual(herramientas.drop_empty(noise), [])
        kept = [{"herramienta": "volumen_general", "nivel": None, "cambio": -10, "silenciar": None},
                {"herramienta": "microfono", "silenciar": None}, {"herramienta": "buenas_noches", "segundos": None},
                {"herramienta": "tiempo", "consulta": None, "que": None}, {"herramienta": "estado_pc"}]
        self.assertEqual(herramientas.drop_empty(kept), kept)

    def test_local_model_writes_only_used_fields_and_gets_the_rest_as_null(self):
        import io
        import json
        from unittest import mock
        schema = herramientas.build_schema_local({})
        reply = {"choices": [{"message": {"content": json.dumps(
            {"acciones": [{"herramienta": "volumen_general", "cambio": -10}], "respuesta": "Bajo."})}}]}
        brain = cerebro.Brain("m", lambda i: "", lambda i: None, lambda: "", lambda *_: None, ".", local_model="q")
        with mock.patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(reply).encode())), mock.patch.object(brain, "_pin"):
            action = brain._call_local("s", schema, "p")["structured_output"]["acciones"][0]
        self.assertEqual((action["cambio"], action["nivel"], action["silenciar"]), (-10, None, None))
        self.assertEqual(herramientas.to_intent(action["herramienta"], action, {}), {"do": "volume", "delta": -10})


class RoutingTest(unittest.TestCase):
    def brain(self, local, gpu_free=True):
        b = cerebro.Brain("m", lambda i: "", lambda i: None, lambda: "", lambda *_: None, ".",
                          local_model="qwen", use_local=lambda: gpu_free)
        b._call_local = local
        b._call = lambda *a: {"structured_output": {"acciones": [], "respuesta": "claude"}}
        return b

    def test_local_answers_when_it_can(self):
        b = self.brain(lambda *a: {"structured_output": {"acciones": [], "respuesta": "local"}})
        self.assertEqual(b._think({}, "hola")[1], "local")

    def test_internet_questions_escalate_to_claude(self):
        b = self.brain(lambda *a: {"structured_output": {"acciones": [{"herramienta": "consultar_internet"}]}})
        self.assertEqual(b._think({}, "qué tiempo hace")[1], "claude")

    def test_local_failure_falls_back_to_claude(self):
        def boom(*a):
            raise OSError("ollama apagado")
        self.assertEqual(self.brain(boom)._think({}, "hola")[1], "claude")

    def test_gaming_never_touches_the_gpu(self):
        called = []
        b = self.brain(lambda *a: called.append(1), gpu_free=False)
        self.assertEqual(b._think({}, "hola")[1], "claude")
        self.assertEqual(called, [])

    def test_warm_up_only_when_the_gpu_is_free(self):
        self.assertFalse(self.brain(None, gpu_free=False).warm())
        b = self.brain(None)
        b.llm = "http://127.0.0.1:9/v1"  # closed port: the load fails quietly in its thread
        self.assertTrue(b.warm())

    def test_gaming_wake_prestarts_claude_and_the_order_reuses_it(self):
        from unittest import mock
        b = cerebro.Brain("m", lambda i: "", lambda i: None, lambda: "", lambda *_: None, ".",
                          local_model="qwen", use_local=lambda: False)
        result = {"type": "result", "structured_output": {"acciones": [], "respuesta": "56"}}
        proc = mock.Mock()
        proc.poll.return_value = None
        proc.stdout = iter(['{"type":"system"}\n', json.dumps(result) + "\n"])
        proc.stderr = iter([])
        with mock.patch("subprocess.Popen", return_value=proc) as popen:
            self.assertTrue(b.warm(lambda: {}))
            for _ in range(50):
                if b.pre:
                    break
                time.sleep(0.02)
            data = b._call(herramientas.build_system({}), herramientas.build_schema({}), "siete por ocho")
        self.assertEqual(popen.call_count, 1)
        self.assertEqual(data["structured_output"]["respuesta"], "56")
        self.assertIn('"content": "siete por ocho"', proc.stdin.write.call_args[0][0])
        self.assertIsNone(b.pre)

    def test_unused_prestart_is_killed_and_never_reused(self):
        from unittest import mock
        b = cerebro.Brain("m", lambda i: "", lambda i: None, lambda: "", lambda *_: None, ".")
        old = mock.Mock()
        b.pre = ((herramientas.build_system({}), json.dumps(herramientas.build_schema({}))), old, time.time())
        b._expire(old)
        old.kill.assert_called_once()
        self.assertIsNone(b.pre)

    def test_spoken_data_replaces_model_guess(self):
        b = self.brain(None)
        b._think = lambda ctx, p: ({"structured_output": {"acciones": [{"herramienta": "estado_pc"}],
                                                          "respuesta": "CPU al 15%"}}, "local")
        b.run_intent = lambda i: "CPU al 3 por ciento."
        self.assertEqual(b.ask("cómo va el pc", {}, "lunes")["reply"], "CPU al 3 por ciento.")


    def test_other_readings_reach_the_brain(self):
        # Whisper wrote "Ozynes y Rayo" where Vosk had heard "o cine serrallo": the brain only saw Whisper's.
        b, prompts = self.brain(None), []
        b._think = lambda ctx, p: (prompts.append(p) or {"structured_output": {"acciones": [], "respuesta": "Vale."}},
                                   "local")
        b.ask("entra en la página de Ozynes y Rayo", {}, "lunes", alts=["entra en la página de o cine serrallo"])
        self.assertIn("o cine serrallo", prompts[0])
        b.ask("sube el volumen", {}, "lunes")
        self.assertNotIn("Otras lecturas", prompts[1])

class SituationTest(unittest.TestCase):
    def test_the_window_in_front_is_in_the_context(self):
        # Without it "busca a Paco y escríbele" went to a Google search with WhatsApp in front.
        line = cerebro.situation_line({}, None, [], None, front="WhatsApp")
        self.assertIn("ventana delante: WhatsApp", line)
        self.assertNotIn("ventana delante", cerebro.situation_line({}, None, [], None))


class InstalledAppTest(unittest.TestCase):
    PROGRAMS = {"WhatsApp": "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App", "Netflix": "4DF9E0F8.Netflix!App",
                "Discord": "com.squirrel.Discord.Discord"}

    def test_a_site_with_its_app_installed_opens_the_app(self):
        # "Abre WhatsApp" opened web.whatsapp.com with the desktop app installed.
        for spoken in ("WhatsApp", "whatsapp de escritorio", "la app de WhatsApp", "netflix"):
            self.assertIn(archivos.app_named(spoken, self.PROGRAMS), ("WhatsApp", "Netflix"), spoken)

    def test_addresses_and_unknown_sites_stay_in_the_browser(self):
        for spoken in ("marca.com", "https://web.whatsapp.com", "twitch", "mi correo", "whats"):
            self.assertIsNone(archivos.app_named(spoken, self.PROGRAMS), spoken)


class FileSandboxTest(unittest.TestCase):
    def test_paths_outside_user_folders_are_refused(self):
        for bad in ("C:/Windows/System32", "Escritorio/../../Windows", "AppData/Roaming", ""):
            with self.assertRaises(ValueError, msg=bad):
                archivos.resolve(bad)

    def test_executables_are_never_created(self):
        with self.assertRaises(ValueError):
            archivos.create_file("Escritorio/jarvis_test_no_debe_existir.bat", "echo hola")
        self.assertFalse(os.path.exists(os.path.join(archivos.known_folder("escritorio"),
                                                     "jarvis_test_no_debe_existir.bat")))


if __name__ == "__main__":
    unittest.main()
