"""The local model's short answers: each action as a call, volumen_general(nivel=30), and the reply as plain text.

In JSON held to a schema the same order took 0.85 s instead of 0.35 s."""
import io
import json
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.asistente import cerebro, ejemplos, flujo, herramientas, llamadas, llm  # noqa: E402

CTX = {"devices": [{"id": "a", "label": "Altavoces (Realtek)"}, {"id": "b", "label": "Auriculares (HyperX Cloud)"}],
       "apps": [{"app": "spotify.exe", "name": "Spotify"}], "actions": [{"id": "lock", "label": "Bloquear"}]}
SCHEMA = herramientas.build_schema_local(CTX)


def pieces(text, size=3):
    return [text[i:i + size] for i in range(0, len(text), size)]


def answered(text):
    """LM Studio's streamed answer with that text."""
    events = [json.dumps({"choices": [{"delta": {"content": p}}]}) for p in pieces(text)]
    events += [json.dumps({"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 2}}), "[DONE]"]
    return io.BytesIO("".join("data: %s\n\n" % e for e in events).encode())


class ReadTest(unittest.TestCase):
    def read(self, text, *actions, said=""):
        self.assertEqual(llamadas.read(text, SCHEMA), {"acciones": list(actions), "respuesta": said})

    def test_an_action(self):
        self.read("volumen_general(nivel=30)", {"herramienta": "volumen_general", "nivel": 30})
        self.read('microfono(silenciar=true)', {"herramienta": "microfono", "silenciar": True})
        self.read("estado_pc()", {"herramienta": "estado_pc"})

    def test_several_actions_and_what_it_says(self):
        pause, louder = {"herramienta": "musica", "accion": "pausar"}, {"herramienta": "volumen_general", "cambio": 10}
        self.read('musica(accion="pausar")\nvolumen_general(cambio=10)', pause, louder)
        self.read('musica(accion="pausar"), volumen_general(cambio=10)', pause, louder)
        self.read('musica(accion="pausar")\nVa un chiste: ¿qué hace una abeja en el gimnasio? Zumba.', pause,
                  said="Va un chiste: ¿qué hace una abeja en el gimnasio? Zumba.")

    def test_a_reply_with_no_actions(self):
        self.read("Canberra. Mucha gente (casi toda) dice Sídney.", said="Canberra. Mucha gente (casi toda) dice Sídney.")
        self.read("Uno.\nDos.", said="Uno. Dos.")
        self.read("")

    def test_what_it_leaves_out_when_it_writes_a_call(self):
        self.read("ventana(enfocar, Spotify)", {"herramienta": "ventana", "accion": "enfocar", "nombre": "Spotify"})
        self.read("crear_carpeta(Escritorio/Facturas)", {"herramienta": "crear_carpeta", "ruta": "Escritorio/Facturas"})
        self.read("tiempo(consulta=Las Palmas, que=mañana)",
                  {"herramienta": "tiempo", "consulta": "Las Palmas", "que": "manana"})
        self.read("cancelar_recordatorios", {"herramienta": "cancelar_recordatorios"})
        self.read('recordatorio(segundos="900", hora=null, texto="Pizza")',
                  {"herramienta": "recordatorio", "segundos": 900, "hora": None, "texto": "Pizza"})

    def test_a_text_with_everything_in_it(self):
        self.read('crear_archivo(ruta="Documentos/Lista", texto="Leche (2), \\"pan\\", a=b\nhuevos")',
                  {"herramienta": "crear_archivo", "ruta": "Documentos/Lista", "texto": 'Leche (2), "pan", a=b\nhuevos'})

    def test_one_of_the_devices_by_part_of_its_name(self):
        # It is not held to the list as with the schema: it wrote what the user said, "los altavoces".
        self.read("salida_audio(Altavoces)", {"herramienta": "salida_audio", "dispositivo": "Altavoces (Realtek)"})
        self.read('volumen_app(app="spotify", nivel=20)', {"herramienta": "volumen_app", "app": "Spotify", "nivel": 20})

    def test_what_is_not_understood_is_never_said_aloud(self):
        for text in ("volumen_general(nivel=30", "subir_volumen(10)", 'volumen_general(nivel="mucho")',
                     "microfono(silenciar=quizá)", "salida_audio(Tele)", "salida_audio(dispositivo=a)",
                     '{"acciones": [], "respuesta": "Hola."}'):
            with self.assertRaises(ValueError, msg=text):
                llamadas.read(text, SCHEMA)

    def test_every_example_is_read_back_as_it_was_written(self):
        for example in ejemplos.load(ejemplos.POOL):
            actions = [{field: v for field, v in a.items() if v is not None} for a in example["acciones"]]
            self.read(llamadas.write(actions), *actions)


class LocalPromptTest(unittest.TestCase):
    def test_it_is_told_to_write_calls_and_claude_json(self):
        local, claude = herramientas.build_system(CTX, local=True), herramientas.build_system(CTX)
        for word in ('"respuesta"', '"acciones"', '"herramienta"'):
            self.assertNotIn(word, local)
        self.assertIn('pon las acciones en "acciones"', claude)
        self.assertIn("volumen_general(cambio=-10)", local)
        self.assertNotIn("volumen_general(", claude)

    def test_each_tool_shows_its_fields(self):
        local = herramientas.build_system(CTX, local=True)
        for tool in herramientas.build_schema_local(CTX)["properties"]["acciones"]["items"]["anyOf"]:
            fields = [f for f in tool["properties"] if f != "herramienta"]
            line = "- %s(%s):" % (tool["properties"]["herramienta"]["enum"][0], ", ".join(fields))
            self.assertTrue(re.search(r"(?m)^" + re.escape(line), local), line)

    def test_it_reads_the_names_the_schema_used_to_impose(self):
        local = herramientas.build_system(CTX, local=True)
        for name in ("Altavoces (Realtek)", "Auriculares (HyperX Cloud)", "Spotify"):
            self.assertIn(name, local)


class SendTest(unittest.TestCase):
    def body(self, model):
        with mock.patch.object(llm, "server_open", return_value=True), \
                mock.patch.object(llm.urllib.request, "urlopen", return_value=answered("Hola.")) as sent:
            self.assertEqual(llm.llm_text("http://x/v1", model, [], 0, 400, 5),
                             ("Hola.", {"prompt_tokens": 5, "completion_tokens": 2}))
        return json.loads(sent.call_args[0][0].data)

    def test_no_schema_and_one_line_per_action(self):
        # LM Studio needs 0.14 s to get a schema ready, on every request.
        body = self.body("nemotron-3.5-bolt-e4b-artemis")
        self.assertNotIn("response_format", body)
        self.assertEqual([body["logit_bias"].get(token) for token in ("100", "107", "108", "137")],
                         [-100, None, -100, -100])
        self.assertNotIn("logit_bias", self.body("otro"))

    def test_an_error_is_reported_as_such(self):
        with mock.patch.object(llm, "server_open", return_value=True), \
                mock.patch.object(llm.urllib.request, "urlopen",
                                  return_value=io.BytesIO(b'data: {"error": {"message": "sin memoria"}}\n')), \
                self.assertRaisesRegex(RuntimeError, "sin memoria"):
            llm.llm_text("http://x/v1", "m", [], 0, 400, 5)


class BrainTest(unittest.TestCase):
    def ask(self, order, written, on_sentence=None):
        done = []
        brain = cerebro.Brain("m", lambda intent: done.append(intent) or "", lambda intent: None, lambda: "",
                              lambda line: None, ".", local_model="nemotron-3.5-bolt-e4b-artemis")
        brain.claude_off = True
        with mock.patch.object(llm, "server_open", return_value=True), mock.patch.object(brain, "_pin"), \
                mock.patch.object(llm.urllib.request, "urlopen", return_value=answered(written)):
            return brain.ask(order, CTX, "situación", on_sentence=on_sentence), done

    def test_the_calls_are_run(self):
        result, done = self.ask("pon el volumen al 30 y quita la música", 'volumen_general(nivel=30)\nmusica(pausar)')
        self.assertEqual(done, [{"do": "volume", "level": 30}, {"do": "media", "play": False}])
        self.assertTrue(result["ok"])

    def test_a_reply_is_said_while_it_is_written_and_a_call_never(self):
        said = []
        result, _ = self.ask("cuéntame algo", "Los pulpos tienen tres corazones. Y sangre azul.", said.append)
        self.assertEqual((said, result["spoken"]), (["Los pulpos tienen tres corazones.", "Y sangre azul."],
                                                    "Los pulpos tienen tres corazones. Y sangre azul."))
        del said[:]
        self.ask("pausa la música", 'musica(accion="pausar")\nMúsica pausada. Ya está.', said.append)
        self.ask("cómo va el pc", "estado_pc\nVa bien. Muy bien.", said.append)
        self.assertEqual(said, [])


class CallStreamTest(unittest.TestCase):
    def said(self, text, size=1):
        out = []
        stream = flujo.CallStream(out.append)
        for piece in pieces(text, size):
            stream.feed(piece)
        stream.finish()
        return out

    def test_sentences_come_out_as_they_end(self):
        out = []
        stream = flujo.CallStream(out.append)
        stream.feed("\nUn eclipse tapa el sol. Dura")
        self.assertEqual(out, ["Un eclipse tapa el sol."])
        stream.feed(" minutos.\nEs bonito")
        stream.finish()
        self.assertEqual(out, ["Un eclipse tapa el sol.", "Dura minutos.", "Es bonito"])

    def test_a_call_after_the_text_is_not_said(self):
        self.assertEqual(self.said("Vale, lo bajo.\nvolumen_general(cambio=-10)"), ["Vale, lo bajo."])

    def test_a_reply_that_starts_in_lower_case(self):
        self.assertEqual(self.said("vale, ahora te digo. Espera."), ["vale, ahora te digo.", "Espera."])


if __name__ == "__main__":
    unittest.main()
