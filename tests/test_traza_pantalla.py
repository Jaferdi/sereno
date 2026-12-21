import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from test_pantalla import FakeWindow, el, plan, planner  # noqa: E402
from sereno.windows import pantalla  # noqa: E402


def rec():
    calls = []

    def report(kind, text, **data):
        calls.append((kind, text, data))
    report.calls = calls
    return report


def kinds(report):
    return [c[0] for c in report.calls]


class ReportTest(unittest.TestCase):
    def test_calculator_reports_plan_steps_and_done(self):
        win = FakeWindow([el("botón", "Siete"), el("botón", "Multiplicar por"), el("botón", "Ocho"),
                          el("botón", "Es igual a"), el("texto", "La pantalla muestra 0")],
                         on_act=lambda step, element, window: window.elements.append(el("texto", "x")))
        decide = planner(plan(("pulsar", "Siete", None), ("pulsar", "Multiplicar por", None),
                              ("pulsar", "Ocho", None), ("pulsar", "Es igual a", None)),
                         plan(frase="Da 56."))
        report = rec()
        self.assertEqual(pantalla.run("7 por 8", decide, win, report=report), {"say": "Da 56."})
        self.assertEqual(kinds(report), ["plan", "step", "step", "step", "step", "plan", "end"])
        self.assertEqual(report.calls[-1][1], "Da 56.")
        self.assertEqual(report.calls[-1][2]["why"], "done")

    def test_a_risky_step_ends_asking(self):
        report = rec()
        out = pantalla.run("borra", planner(plan(("pulsar", "Eliminar", None))),
                           FakeWindow([el("botón", "Eliminar")]), report=report)
        self.assertIn("pending", out)
        kind, text, data = report.calls[-1]
        self.assertEqual((kind, text, data["why"]), ("end", "Voy a pulsar «Eliminar». ¿Lo hago?", "risk"))

    def test_stop(self):
        report = rec()
        pantalla.run("x", planner(), FakeWindow([el("botón", "A")]), stop=lambda: True, report=report)
        self.assertEqual(len(report.calls), 1)
        self.assertEqual(report.calls[0][0], "end")
        self.assertEqual(report.calls[0][1], "Parado.")
        self.assertEqual(report.calls[0][2]["why"], "stopped")

    def test_stuck(self):
        report = rec()
        pantalla.run("ve a bluetooth", planner(*[plan(("pulsar", "Bluetooth y dispositivos", None))] * 5),
                     FakeWindow([el("elemento", "Bluetooth y dispositivos")]), report=report)
        self.assertIn("unchanged", kinds(report))
        self.assertEqual(report.calls[-1][2]["why"], "stuck")

    def test_pay(self):
        report = rec()
        pantalla.run("compra", planner(plan(("pulsar", "Pagar", None)), {"frase": "Te toca pagar."}),
                     FakeWindow([el("botón", "Pagar")]), report=report)
        self.assertEqual(report.calls[-1][2]["why"], "pay")

    def test_login(self):
        report = rec()
        pantalla.run("entra", planner(), FakeWindow([el("campo", "Contraseña", password=True)]), report=report)
        self.assertEqual(report.calls[-1][2]["why"], "login")

    def test_max_steps(self):
        report = rec()
        out = pantalla.run("x", planner(plan(("pulsar", "A", None), ("pulsar", "B", None))),
                           FakeWindow([el("botón", "A"), el("botón", "B")]), max_steps=2, report=report)
        self.assertEqual(out, {"say": "No he podido terminarlo."})
        self.assertEqual(report.calls[-1][1], "No he podido terminarlo.")
        self.assertEqual(report.calls[-1][2]["why"], "max_steps")

    def test_no_controls(self):
        report = rec()
        pantalla.run("x", planner(), FakeWindow([]), report=report)
        self.assertEqual(report.calls[-1][2]["why"], "no_controls")

    def test_site_is_reported(self):
        win = FakeWindow([el("campo", "Barra de direcciones", value="https://kick.com/imantado"),
                          el("botón", "Seguir")])
        report = rec()
        pantalla.run("sigue", planner(plan(("pulsar", "Seguir", None)), plan(frase="Hecho.")), win, report=report)
        self.assertIn(("site", "kick.com"), [(c[0], c[1]) for c in report.calls])
        step = [c for c in report.calls if c[0] == "step"][0]
        self.assertEqual(step[2]["site"], "kick.com")

    def test_refused_step(self):
        report = rec()
        pantalla.run("x", planner(plan(("escribir", "Seguir", "hola")), plan(frase="No puedo.")),
                     FakeWindow([el("botón", "Seguir")]), report=report)
        refused = [c for c in report.calls if c[0] == "refused"]
        self.assertEqual(len(refused), 1)
        self.assertIn("solo se escribe en un campo", refused[0][1])

    def test_approved_step_gone(self):
        report = rec()
        pantalla.run("x", planner(), FakeWindow([el("botón", "Otra cosa")]),
                     approved={"accion": "pulsar", "control": "Eliminar", "texto": None}, report=report)
        self.assertEqual(report.calls[-1][2]["why"], "gone")


if __name__ == "__main__":
    unittest.main()
