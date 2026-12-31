import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.asistente import cerebro  # noqa: E402
from sereno.asistente import ejemplos  # noqa: E402
from sereno.asistente import herramientas  # noqa: E402

POOL = [
    {"frase": "sube el volumen", "acciones": [{"herramienta": "volumen_general", "cambio": 10}]},
    {"frase": "baja el volumen", "acciones": [{"herramienta": "volumen_general", "cambio": -10}]},
    {"frase": "volumen al treinta", "acciones": [{"herramienta": "volumen_general", "nivel": 30}]},
    {"frase": "para la música", "acciones": [{"herramienta": "musica", "accion": "pausar"}]},
    {"frase": "cúbreme que voy", "acciones": [], "respuesta": ""},
    {"frase": "qué buena jugada", "acciones": [], "respuesta": "Ja, sí."},
]
WORDS = ["volumen", "sube", "baja", "treinta", "música", "para", "cúbreme", "jugada"]


def fake_embed(texts, query=False):
    """One dimension per word: phrases sharing words are close."""
    return [[1.0 if w in t.lower() else 0.0 for w in WORDS] + [0.01] for t in texts]


class ExamplesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "ejemplos.json")
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(POOL, f, ensure_ascii=False)

    def tearDown(self):
        self.tmp.cleanup()

    def orders(self, block):
        return [line[len("Orden: "):] for line in block.splitlines() if line.startswith("Orden: ")]

    def test_picks_the_closest_and_always_one_chat(self):
        block = ejemplos.Examples(fake_embed, self.path, k=3).block("sube un poco el volumen")
        got = self.orders(block)
        self.assertEqual(got[0], "sube el volumen")
        self.assertEqual(len(got), 4)
        self.assertTrue(set(got) & {"cúbreme que voy", "qué buena jugada"})

    def test_no_extra_chat_when_one_is_already_close(self):
        got = self.orders(ejemplos.Examples(fake_embed, self.path, k=3).block("cúbreme por la derecha"))
        self.assertEqual(got[0], "cúbreme que voy")
        self.assertEqual(len(got), 3)

    def test_output_is_written_as_the_model_has_to_write_it(self):
        block = ejemplos.Examples(fake_embed, self.path, k=1).block("volumen al treinta")
        line = block.splitlines()[block.splitlines().index("Orden: volumen al treinta") + 1]
        self.assertEqual(line, "volumen_general(nivel=30)")

    def test_no_model_means_no_block_and_no_retry_for_a_while(self):
        calls = []

        def broken(texts, query=False):
            calls.append(texts)
            raise OSError("LM Studio apagado")

        ex = ejemplos.Examples(broken, self.path)
        self.assertIsNone(ex.block("sube el volumen"))
        self.assertIsNone(ex.block("baja el volumen"))
        self.assertEqual(len(calls), 1)

    def test_the_first_order_finds_the_examples_ready(self):
        # Their vectors were asked for with the first order waiting: 1.4 s for it, 0.8 s for the ones after.
        asked = []
        examples = ejemplos.Examples(lambda texts, query=False: asked.append(len(texts)) or fake_embed(texts), self.path)
        brain = cerebro.Brain("m", lambda i: "", lambda i: None, lambda: "", lambda *_: None, ".", local_model="q",
                              examples=examples)
        brain._pin = lambda: None
        brain.warm()
        for _ in range(100):
            if examples.vectors is not None:
                break
            time.sleep(0.01)
        self.assertIsNotNone(examples.block("sube el volumen"))
        self.assertEqual(asked, [len(POOL), 1])

    def test_not_ready_skips_the_model(self):
        def embed(texts, query=False):
            raise AssertionError("no debía llamarse")
        embed.ready = lambda: False
        self.assertIsNone(ejemplos.Examples(embed, self.path).block("sube el volumen"))

    def test_shipped_pool_is_valid_for_the_local_schema(self):
        pool = ejemplos.load(ejemplos.POOL)
        fields = {t: herramientas.fields_of(t) for t in herramientas.FIXED_TOOLS + ["consultar_internet"]}
        for e in pool:
            for a in e["acciones"]:
                self.assertIn(a["herramienta"], fields, e["frase"])
                self.assertLessEqual(set(a) - {"herramienta"}, set(fields[a["herramienta"]]), e["frase"])
        self.assertTrue(any(not e["acciones"] for e in pool))


class LocalPromptTest(unittest.TestCase):
    def test_build_system_uses_given_examples_instead_of_fixed(self):
        system = herramientas.build_system({}, local=True, examples="Ejemplos: OTROS")
        self.assertIn("Ejemplos: OTROS", system)
        self.assertNotIn("jajaja qué bueno", system)
        self.assertIn("nunca elijas una herramienta por parecerse", system)

    def test_build_system_keeps_fixed_examples_by_default(self):
        self.assertIn("jajaja qué bueno", herramientas.build_system({}, local=True))
        self.assertNotIn("jajaja qué bueno", herramientas.build_system({}))

    def test_brain_sends_the_examples_for_this_order_to_the_local_model(self):
        seen = []

        class Picker:
            def block(self, text):
                seen.append(text)
                return "Ejemplos: PARA " + text

        systems = []
        b = cerebro.Brain("m", lambda i: "", lambda i: None, lambda: "", lambda *_: None, ".", local_model="x",
                          examples=Picker())
        b._call_local = lambda system, schema, prompt, *a: (
            systems.append(system) or {"structured_output": {"acciones": [], "respuesta": "vale"}})
        b.ask("qué tal", {}, "Contexto del PC: nada")
        self.assertEqual(seen, ["qué tal"])
        self.assertIn("Ejemplos: PARA qué tal", systems[0])


if __name__ == "__main__":
    unittest.main()
