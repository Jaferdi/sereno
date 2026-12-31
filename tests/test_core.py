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

    def test_the_local_model_only_remembers_what_it_was_told(self):
        # "acuérdate de que los jueves tengo gimnasio" was kept as "Su ciudad es Granada", one of its own examples.
        for order, text, claude in (("acuérdate de que los jueves tengo gimnasio", "Su ciudad es Granada", True),
                                    ("acuérdate de que los jueves tengo gimnasio", "Los jueves tiene gimnasio", False),
                                    ("me he mudado a Bilbao", "Su ciudad es Bilbao", False),
                                    ("que sepas que me llamo Ana", "Su nombre es Ana", False)):
            with self.subTest(order=order, text=text):
                saved = []
                mem = type("M", (), {"save": lambda s, t, k: saved.append(t), "relevant": lambda s, t: []})()
                brain = cerebro.Brain("m", lambda i: "", lambda i: None, lambda: "", lambda *_: None, ".", memory=mem,
                                      local_model="q")
                brain._call_local = lambda *a: {"structured_output": {
                    "acciones": [{"herramienta": "recordar", "texto": text, "tipo": "hecho"}], "respuesta": ""}}
                brain._call = lambda *a: {"structured_output": {
                    "acciones": [{"herramienta": "recordar", "texto": "de Claude", "tipo": "hecho"}], "respuesta": ""}}
                brain.ask(order, {}, "situación")
                self.assertEqual(saved, ["de Claude" if claude else text])

    def test_the_local_model_does_not_answer_what_it_only_opens(self):
        # "mira en Google cuándo juega el Madrid y dímelo" opened the search and made a date up, another one each time.
        search, notes = {"herramienta": "buscar", "consulta": "x"}, {"herramienta": "abrir_programa", "nombre": "Bloc de notas"}
        tab, tells = ({"herramienta": "en_pantalla", "texto": text, "nombre": "navegador"} for text in (
            "nueva pestaña", "busca Teruel y dime cuántos habitantes tiene"))
        for order, actions, reply, claude in (
                ("mira en Google cuándo juega el Madrid y dímelo", [search], "Juega el domingo 27.", True),
                ("abre el bloc de notas y dime qué pone", [notes], "No hay nada escrito.", True),
                ("abre una pestaña, busca Teruel y dime cuántos habitantes tiene", [tab, search], "", True),
                ("busca Teruel y dime cuántos habitantes tiene", [tells], "", False),
                ("busca cuándo juega el Madrid", [search], "", False),
                ("sube el volumen y dime la hora", [{"herramienta": "volumen_general", "cambio": 10}], "Son las dos.", False)):
            with self.subTest(order):
                who = []
                brain = cerebro.Brain("m", lambda i: "", lambda i: None, lambda: "", lambda *_: None, ".", local_model="q")
                brain._call_local = lambda *a: {"structured_output": {"acciones": actions, "respuesta": reply}}
                brain._call = lambda *a: who.append("claude") or {"structured_output": {"acciones": [], "respuesta": "x"}}
                brain.ask(order, {}, "situación")
                self.assertEqual(bool(who), claude)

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
        from unittest import mock
        schema = herramientas.build_schema_local({})
        brain = cerebro.Brain("m", lambda i: "", lambda i: None, lambda: "", lambda *_: None, ".", local_model="q")
        with mock.patch.object(cerebro, "llm_text", return_value=("volumen_general(cambio=-10)", {})), \
                mock.patch.object(brain, "_pin"):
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
        self.assertFalse(b.pre)

    def test_unused_prestart_is_killed_and_never_reused(self):
        from unittest import mock
        b = cerebro.Brain("m", lambda i: "", lambda i: None, lambda: "", lambda *_: None, ".")
        old = mock.Mock()
        b.pre["orden"] = ((herramientas.build_system({}), json.dumps(herramientas.build_schema({}))), old, time.time())
        b._expire(old)
        old.kill.assert_called_once()
        self.assertFalse(b.pre)

    def test_the_next_decision_on_screen_is_started_while_this_one_is_carried_out(self):
        from unittest import mock
        b = cerebro.Brain("m", lambda i: "", lambda i: None, lambda: "", lambda *_: None, ".")
        press = {"accion": "pulsar", "control": "Sonido", "texto": None}
        started = []

        def popen(cmd, **kw):
            steps = [press] if len(started) < 2 else []
            result = {"type": "result", "structured_output": {"falta": "", "pasos": steps, "frase": ""}}
            proc = mock.Mock(stdout=iter([json.dumps(result) + "\n"]), stderr=iter([]))
            proc.poll.return_value = None
            started.append(cmd)
            return proc

        def ready():
            for _ in range(50):
                if b.pre:
                    return True
                time.sleep(0.02)
        with mock.patch("subprocess.Popen", side_effect=popen):
            b.expect("sistema", {"type": "object"})
            self.assertTrue(ready())
            for processes in (2, 3):
                self.assertEqual(b.decide("sistema", {"type": "object"}, "Objetivo: x")["pasos"], [press])
                self.assertTrue(ready())
                self.assertEqual(len(started), processes)
            # The last one has nothing left to do, so nothing comes after it.
            self.assertEqual(b.decide("sistema", {"type": "object"}, "Objetivo: x")["pasos"], [])
            time.sleep(0.05)
        self.assertEqual((len(started), b.pre), (3, {}))
        # A window needs no web searches, and their descriptions are only more to read.
        self.assertEqual([cmd[cmd.index("--tools") + 1] for cmd in started], ["", "", ""])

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
