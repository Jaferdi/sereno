import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aislado  # noqa: E402,F401  (sets up Sereno with a temporary data folder and config)
from sereno.asistente import cerebro  # noqa: E402
from sereno.windows import pantalla  # noqa: E402
from sereno import acciones  # noqa: E402
from sereno import app  # noqa: E402
from sereno.acciones import en_pantalla  # noqa: E402
from sereno.asistente import ordenes  # noqa: E402
from sereno.voz import puente  # noqa: E402
from sereno.windows import audio  # noqa: E402


class NothingDoneTest(unittest.TestCase):
    """Chat taken for an order got "Hecho." with no action at all (voz.log, 2026-12-07 01:13)."""

    def brain(self, out):
        brain = cerebro.Brain("m", lambda intent: "", lambda intent: None, lambda: "", lambda line: None, ".")
        brain._think = lambda ctx, prompt: ({"structured_output": out}, "claude")
        return brain.ask("y hacia atrás ves que se queda el coche", {}, "situación")

    def test_no_action_and_no_words_is_not_done(self):
        result = self.brain({"respuesta": "", "acciones": []})
        self.assertEqual(result["reply"], "")
        self.assertTrue(result["nothing"])

    def test_an_answer_without_actions_is_still_said(self):
        result = self.brain({"respuesta": "Son unos tres kilómetros.", "acciones": []})
        self.assertEqual(result["reply"], "Son unos tres kilómetros.")
        self.assertFalse(result.get("nothing"))

    def test_voice_beeps_instead_of_saying_done(self):
        voice = puente.Voice()
        voice._log = lambda line: None
        spoken, beeps = [], []
        voice.say = lambda text: spoken.append(text) or {}
        voice._beep = beeps.append
        voice.listener = type("L", (), {"listen_now": lambda s, *a, **k: None, "woke": True})()
        old = ordenes.ask
        ordenes.ask = lambda text, **kw: {"reply": "", "ok": True, "nothing": True}
        try:
            voice._command(["y hacia atrás"])
        finally:
            ordenes.ask = old
        self.assertEqual(spoken, [])
        self.assertEqual(beeps, ["miss"])


class AsksForDataTest(unittest.TestCase):
    """22:33: "abre el navegador y busca en el cine Dune 3 y dime qué horario hay" only opened the browser (the local
    model's pick), and being quiet said nothing at all."""
    ORDER = "abre el navegador y busca en el cine Dune 3 y dime qué horario hay"

    def brain(self, local_out, claude_out=None):
        calls = []
        brain = cerebro.Brain("m", lambda intent: "Abriendo navegador.", lambda intent: None, lambda: "",
                              lambda line: None, ".", local_model="qwen")
        brain._call_local = lambda system, schema, prompt: calls.append("local") or {"structured_output": local_out}
        brain._call = lambda system, schema, prompt: calls.append("claude") or {
            "structured_output": claude_out or local_out}
        return brain, calls

    def test_local_that_only_opens_hands_over_to_claude(self):
        brain, calls = self.brain({"respuesta": "", "acciones": [{"herramienta": "abrir_web", "consulta": "navegador"}]},
                                  {"respuesta": "", "acciones": [{"herramienta": "en_pantalla", "objetivo": "horarios"}]})
        brain.ask(self.ORDER, {}, "situación")
        self.assertEqual(calls, ["local", "claude"])

    def test_a_plain_open_stays_local(self):
        brain, calls = self.brain({"respuesta": "", "acciones": [{"herramienta": "abrir_web", "consulta": "youtube"}]})
        brain.ask("abre youtube", {}, "situación")
        self.assertEqual(calls, ["local"])

    def test_an_order_asking_for_data_is_never_quiet(self):
        brain, _ = self.brain({"respuesta": "", "acciones": [{"herramienta": "abrir_web", "consulta": "cine"}]})
        brain.local_model = None
        result = brain.ask(self.ORDER, {}, "situación")
        self.assertFalse(result.get("quiet"))
        self.assertTrue(result["reply"])


class ClaimedWithoutActionTest(unittest.TestCase):
    """An order with no volume word came back as volumen_general + "He subido el volumen", fix_order dropped the action
    and the reply that was left claimed something nobody did."""

    def brain(self, local_out):
        calls = []
        brain = cerebro.Brain("m", lambda intent: "", lambda intent: None, lambda: "", lambda line: None, ".",
                              local_model="qwen")
        brain._call_local = lambda system, schema, prompt: calls.append("local") or {"structured_output": local_out}
        brain._call = lambda system, schema, prompt: calls.append("claude") or {
            "structured_output": {"respuesta": "Hecho.", "acciones": []}}
        return brain, calls

    def test_action_that_fix_order_drops_leaves_a_lie_for_claude(self):
        brain, calls = self.brain({"respuesta": "He subido el volumen diez puntos.", "acciones": [
            {"herramienta": "volumen_general", "nivel": None, "cambio": 10, "silenciar": None}]})
        brain.ask("dale más caña a eso", {}, "situación")
        self.assertEqual(calls, ["local", "claude"])

    def test_the_same_claim_with_its_action_stays_local(self):
        brain, calls = self.brain({"respuesta": "He subido el volumen diez puntos.", "acciones": [
            {"herramienta": "volumen_general", "nivel": None, "cambio": 10, "silenciar": None}]})
        brain.ask("sube el volumen", {}, "situación")
        self.assertEqual(calls, ["local"])

    def test_a_question_to_search_for_is_not_asked_back(self):
        for order, query, asked in (
                ("Busca en Google cómo quitar manchas de aceite", "quitar manchas de aceite", ["local"]),
                ("¿Puedes buscar recetas de migas?", "recetas de migas", ["local"]),
                ("Busca cómo quitar manchas y dime cuál es el mejor", "quitar manchas", ["local", "claude"]),
                ("Busca el cine y dime qué horario hay", "cine", ["local", "claude"]),
                ("Busca el cine y dime cuántas salas tiene", "cine", ["local", "claude"])):
            brain, calls = self.brain({"respuesta": "", "acciones": [{"herramienta": "buscar", "consulta": query}]})
            brain.ask(order, {}, "situación")
            self.assertEqual(calls, asked, order)


class VolumeCheckTest(unittest.TestCase):
    def run_volume(self, level, after):
        stats = types.SimpleNamespace(audio={"volume": after}, refresh_audio=lambda: None)
        with mock.patch.object(audio, "set_volume"), mock.patch.object(app, "STATS", stats):
            return acciones.run({"do": "volume", "level": level, "say": "Volumen al %d%%." % level})["reply"]

    def test_says_so_when_the_volume_did_not_change(self):
        self.assertEqual(self.run_volume(20, 50), "He intentado ponerlo al 20%, pero sigue al 50%.")

    def test_confirms_when_it_did(self):
        self.assertEqual(self.run_volume(20, 20), "Volumen al 20%.")


class OpenedCheckTest(unittest.TestCase):
    def watch(self, name, titles_seq):
        said, seq = [], iter(titles_seq)
        en_pantalla.watch_opened(name, said.append, titles=lambda: next(seq, []), sleep=lambda s: None, tries=3)
        return said

    def test_quiet_when_the_window_shows_up(self):
        self.assertEqual(self.watch("youtube", [["Panel"], ["YouTube - Helium"]]), [])
        self.assertEqual(self.watch("ocine serrallo", [["OCINE Serrallo – Cine en Granada - Helium"]]), [])

    def test_tells_when_nothing_opened(self):
        self.assertEqual(self.watch("youtube", [["Panel"], ["Panel"], ["Panel"]]),
                         ["No veo que se haya abierto youtube."])


class GroundedAnswerTest(unittest.TestCase):
    """The on-screen agent's last sentence is the model's: times or prices it gives must be on the page it read."""

    def run_agent(self, frase, names):
        class Backend:
            background = False

            def read(self):
                return "Cine - Helium", [{"role": "texto", "name": n} for n in names]

            def act(self, element, step, more=False):
                pass

        decide = lambda system, schema, prompt: {"falta": "", "pasos": [], "frase": frase}  # noqa: E731
        return pantalla.run("horarios", decide, Backend())["say"]

    def test_a_time_not_on_the_page_is_flagged(self):
        say = self.run_agent("Hay sesiones a las 17:45 y a las 22:20.", ["Sesión 17:45", "Sala 2"])
        self.assertIn("17:45 y a las 22:20", say)
        self.assertIn("no he visto 22:20 en la página", say)

    def test_everything_on_the_page_is_said_as_is(self):
        frase = "Hay sesiones a las 17:45 y 21:30, entradas a 7,50 €."
        self.assertEqual(self.run_agent(frase, ["17:45", "21:30", "Precio 7,50 €"]), frase)


if __name__ == "__main__":
    unittest.main()
