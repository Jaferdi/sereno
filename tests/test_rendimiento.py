import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.asistente import cerebro, herramientas  # noqa: E402


class TokenLogTest(unittest.TestCase):
    """The log said "2 tokens entrada": the cached ~6000 were left out, so nobody could see what Jarvis spends."""

    def test_counts_cached_tokens_and_keeps_a_daily_total(self):
        brain = cerebro.Brain("m", None, None, None, lambda line: None, ".")
        usage = {"input_tokens": 2, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 6006,
                 "output_tokens": 340}
        self.assertEqual(brain.spend(usage, "2026-12-18"), "entrada 6008 (6006 de caché), salida 340; hoy 6348")
        self.assertTrue(brain.spend(usage, "2026-12-18").endswith("hoy 12696"))
        self.assertTrue(brain.spend(usage, "2026-12-19").endswith("hoy 6348"))

    def test_local_model_is_free_and_stays_out_of_the_total(self):
        brain = cerebro.Brain("m", None, None, None, lambda line: None, ".")
        self.assertEqual(brain.spend({"input_tokens": 900, "output_tokens": 50}, "2026-12-18", paid=False),
                         "entrada 900, salida 50")
        self.assertTrue(brain.spend({"input_tokens": 10, "output_tokens": 5}, "2026-12-18").endswith("hoy 15"))

    def test_reasoning_is_told_apart(self):
        # Turned off, it was still half of every answer for days: the log only had the total.
        brain = cerebro.Brain("m", None, None, None, lambda line: None, ".", local_model="local")
        usage = {"prompt_tokens": 3515, "completion_tokens": 118, "completion_tokens_details": {"reasoning_tokens": 51}}
        with mock.patch.object(cerebro, "llm_text", return_value=("Hola.", usage)), \
                mock.patch.object(brain, "_pin"):
            data = brain._call_local("sistema", {"properties": {"acciones": {"items": {"anyOf": []}}}}, "hola")
        self.assertEqual(brain.spend(data["usage"], paid=False), "entrada 3515, salida 118 (51 razonando)")


class ShortAnswerTest(unittest.TestCase):
    """Claude had to write every field of an action, some 20, nearly all null: half of its answer."""

    def test_claude_only_has_to_name_the_tool(self):
        action = herramientas.build_schema({})["properties"]["acciones"]["items"]
        self.assertEqual(action["required"], ["herramienta"])

    def test_a_field_it_leaves_out_counts_as_null(self):
        brain = cerebro.Brain("m", None, None, None, lambda line: None, ".")
        answer = {"acciones": [{"herramienta": "volumen_general", "nivel": 90}], "respuesta": ""}
        with mock.patch.object(brain, "_call", return_value={"structured_output": answer}):
            action = brain._think({}, "sube el sonido al 90")[0]["structured_output"]["acciones"][0]
        self.assertEqual((action["herramienta"], action["nivel"], action["silenciar"]), ("volumen_general", 90, None))


if __name__ == "__main__":
    unittest.main()
