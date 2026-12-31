import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.asistente import banco, laboratorio  # noqa: E402


class FakeBrain:
    """What it "does" goes to run_intent; a handover or a failure is a log line and no result, as in cerebro."""

    def __init__(self, intents=(), line=""):
        self.intents, self.line, self.history = list(intents), line, []

    def ask(self, text, ctx, situation):
        if self.line:
            self.log(self.line)
            return None
        for intent in self.intents:
            self.run_intent(intent)
        return {"reply": "Vale.", "ok": True}


def one(brain, caso, frase="frase", quick=lambda text, ctx: None, **entry):
    return banco.evaluate([dict(entry, caso=caso, frase=frase)], brain, quick)[0]


class BancoTest(unittest.TestCase):
    def test_bank_file_is_well_formed_and_apart_from_the_examples(self):
        entries = banco.read(banco.BANK)
        phrases = [laboratorio.norm(e["frase"]) for e in entries]
        self.assertEqual(len(phrases), len(set(phrases)))
        self.assertEqual({e["caso"] for e in entries}, set(laboratorio.CASE))
        with open(os.path.join(os.path.dirname(banco.BANK), "ejemplos.json"), encoding="utf-8") as f:
            self.assertFalse(set(phrases) & {laboratorio.norm(e["frase"]) for e in json.load(f)})

    def test_rules_answer_first_and_the_model_is_asked_otherwise(self):
        row = one(FakeBrain(), "navegar_bajar", quick=lambda text, ctx: {"do": "nav", "say": "Bajo."})
        self.assertEqual((row["camino"], row["ok"]), ("reglas", True))
        row = one(FakeBrain([{"do": "weather"}]), "tiempo")
        self.assertEqual((row["camino"], row["ok"]), ("local", True))
        self.assertFalse(one(FakeBrain([{"do": "media"}]), "charla")["ok"])

    def test_handover_only_counts_when_an_answer_was_wanted(self):
        brain = FakeBrain(line="local: necesita internet, paso a Claude")
        self.assertTrue(one(brain, "en_pantalla")["ok"])
        row = one(brain, "pausa_musica")
        self.assertEqual((row["camino"], row["ok"]), ("claude", False))

    def test_a_failing_model_is_an_error_not_a_handover(self):
        row = one(FakeBrain(line="local: timed out, paso a Claude"), "en_pantalla")
        self.assertEqual((row["camino"], row["ok"]), ("error", False))

    def test_entry_can_widen_what_counts(self):
        brain = FakeBrain([{"do": "search", "q": "cine"}])
        self.assertFalse(one(brain, "pausa_musica")["ok"])
        self.assertTrue(one(brain, "pausa_musica", do=["search"])["ok"])

    def test_report_ends_with_hits_median_and_p95(self):
        rows = [{"caso": "charla", "frase": "f", "camino": "local", "ok": s > 1, "motivo": "", "segundos": s}
                for s in range(1, 21)]
        self.assertEqual(banco.report(rows).splitlines()[-1], "Total: 19/20 (95 %), mediana 10.50 s, p95 19.00 s")

    def test_collect_takes_decision_failures_and_failed_orders_once(self):
        data = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, data)
        os.mkdir(os.path.join(data, "lab"))

        def write(name, rows):
            with open(os.path.join(data, name), "w", encoding="utf-8") as f:
                f.write("".join(json.dumps(r) + "\n" for r in rows))

        heard = {"caso": "charla", "ok": False, "frase": "Hola tú", "oido": "hola, tú"}
        write("lab/resultados.jsonl", [heard, heard, dict(heard, frase="Mal oída", oido="otra cosa"),
                                       dict(heard, frase="Bien", oido="Bien", ok=True)])
        write("ordenes.jsonl", [{"text": "haz eso", "source": "voice", "events": [{"kind": "error"}]},
                                {"text": "aviso", "source": "notice", "ok": False},
                                {"text": "todo bien", "source": "voice", "ok": True}])
        self.assertEqual([(e["caso"], e["frase"]) for e in banco.collect(data, [])],
                         [("charla", "Hola tú"), (None, "haz eso")])
        self.assertEqual(banco.collect(data, [{"frase": "hola tu"}, {"frase": "haz eso"}]), [])


if __name__ == "__main__":
    unittest.main()
