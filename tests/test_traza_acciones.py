import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aislado  # noqa: E402,F401  (sets up Sereno with a temporary data folder)
from sereno import acciones, app, traza  # noqa: E402
from sereno.acciones import en_pantalla, web  # noqa: E402
from sereno.windows import archivos, objetivo, pantalla, uia  # noqa: E402


def kinds(order, kind):
    return [e for e in order["events"] if e["kind"] == kind]


class TraceActionsTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(traza, "TRACE", traza.Trace())
        self.t = patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(en_pantalla.SCREEN.update, stop=None)

    def order(self):
        return self.t.snapshot()["orders"][0]

    def test_an_action_is_traced_with_its_arguments(self):
        self.t.start("x", "panel")
        with mock.patch.dict(acciones._REGISTRY, {"prueba": (lambda i: "ok", False)}):
            acciones.run({"do": "prueba", "consulta": "kick.com/imantado", "say": "s", "history": [1]})
        event = kinds(self.order(), "action")[0]
        self.assertEqual(event["text"], "prueba consulta=kick.com/imantado")

    def test_a_failing_action_is_traced_and_raised_again(self):
        def boom(intent):
            raise RuntimeError("boom")
        self.t.start("x", "panel")
        with mock.patch.dict(acciones._REGISTRY, {"prueba": (boom, False)}):
            with self.assertRaises(RuntimeError):
                acciones.run({"do": "prueba"})
        self.assertIn("prueba: boom", kinds(self.order(), "error")[0]["text"])

    def test_without_an_order_nothing_is_traced(self):
        with mock.patch.dict(acciones._REGISTRY, {"prueba": (lambda i: "ok", False)}):
            acciones.run({"do": "prueba"})
        self.assertEqual(self.t.snapshot()["orders"], [])

    def test_a_page_that_does_not_open_is_an_error_of_its_order(self):
        said = []
        oid = self.t.start("abre youtube", "panel")
        en_pantalla.watch_opened("youtube", said.append, titles=lambda: ["Panel"], sleep=lambda s: None, tries=2,
                                 order=oid)
        self.t.finish("Abriendo youtube.", order=oid)
        self.assertEqual(said, ["No veo que se haya abierto youtube."])
        order = self.order()
        self.assertEqual(len(kinds(order, "error")), 1)
        self.assertEqual(order["state"], "failed")

    def test_a_page_that_opens_leaves_a_note(self):
        oid = self.t.start("abre youtube", "panel")
        en_pantalla.watch_opened("youtube", lambda s: None, titles=lambda: ["YouTube - Vivaldi"],
                                 sleep=lambda s: None, tries=2, order=oid)
        self.t.finish("Abriendo youtube.", order=oid)
        order = self.order()
        self.assertIn("Se ha abierto", kinds(order, "note")[0]["text"])
        self.assertEqual(order["state"], "done")

    def test_open_web_hands_the_order_to_the_watcher(self):
        oid = self.t.start("abre kick", "panel")
        thread = mock.Mock()
        with mock.patch.object(archivos, "programs", return_value={}), \
                mock.patch.object(web.os, "startfile"), mock.patch.object(web.threading, "Thread", thread):
            web.open_web({"do": "web", "site": "kick.com/imantado"})
        self.assertEqual(thread.call_args.kwargs["kwargs"], {"order": oid})

    def screen(self, run):
        from contextlib import ExitStack
        stack = ExitStack()
        stack.enter_context(mock.patch.object(objetivo, "find_window", mock.Mock(return_value=42)))
        stack.enter_context(mock.patch.object(pantalla, "run", run))
        stack.enter_context(mock.patch.object(uia, "UIABackend", mock.Mock()))
        return stack

    def test_a_short_screen_task_leaves_its_steps_and_its_end(self):
        def run(goal, decide, backend, **kw):
            kw["report"]("step", "pulsar botón «A»", site="k.com")
            kw["report"]("end", "Listo.", why="done")
            return {"say": "Listo."}
        oid = self.t.start("haz algo", "panel")
        with self.screen(run):
            out = acciones.run({"do": "screen", "goal": "algo", "name": "navegador"})
        self.t.finish(out["reply"], order=oid)
        order = self.order()
        self.assertEqual([(e["kind"], e["data"].get("step")) for e in order["events"] if e["kind"] != "action"],
                         [("screen", "start"), ("screen", "step"), ("end", None)])
        self.assertEqual(order["tasks"], 0)
        self.assertEqual(order["state"], "done")

    def test_a_task_that_never_reports_its_end_is_closed_by_screen_task(self):
        oid = self.t.start("haz algo", "panel")
        with self.screen(mock.Mock(return_value={"say": "Listo."})):
            out = acciones.run({"do": "screen", "goal": "algo", "name": "navegador"})
        self.t.finish(out["reply"], order=oid)
        order = self.order()
        self.assertEqual(kinds(order, "end")[0]["data"]["why"], "done")
        self.assertEqual(order["state"], "done")

    def test_a_crashing_task_ends_as_an_error(self):
        oid = self.t.start("haz algo", "panel")
        with self.screen(mock.Mock(side_effect=RuntimeError("se rompió"))), \
                mock.patch.object(app, "VOICE", mock.Mock()):
            out = acciones.run({"do": "screen", "goal": "algo", "name": "navegador"})
        self.t.finish(out["reply"], order=oid)
        order = self.order()
        self.assertIn("se rompió", kinds(order, "error")[0]["text"])
        self.assertEqual(kinds(order, "end")[0]["data"]["why"], "error")
        self.assertEqual(order["state"], "failed")

    def test_a_long_task_keeps_the_order_running_and_the_announcement_is_unchanged(self):
        def run(goal, decide, backend, **kw):
            time.sleep(0.3)
            return {"say": "Listo, cuatro entradas."}
        voice = mock.Mock()
        oid = self.t.start("reserva", "voice")
        with self.screen(run), mock.patch.object(en_pantalla, "SCREEN_WAIT", 0.05), \
                mock.patch.object(app, "VOICE", voice):
            out = acciones.run({"do": "screen", "goal": "reserva", "name": "navegador"})
            self.t.finish(out["reply"], order=oid)
            self.assertEqual(self.order()["state"], "running")
            for _ in range(60):
                if voice.announce.called:
                    break
                time.sleep(0.05)
            time.sleep(0.05)
        voice.announce.assert_called_once_with("Listo, cuatro entradas.", confirm=None)
        order = self.order()
        self.assertEqual(order["state"], "done")
        self.assertEqual(kinds(order, "end")[0]["data"]["why"], "done")

    def test_a_missing_window_is_an_error_of_the_order(self):
        self.t.start("haz algo", "panel")
        with mock.patch.object(objetivo, "find_window", return_value=None), \
                mock.patch.object(archivos, "programs", return_value={}), mock.patch.object(en_pantalla.time, "sleep"):
            out = acciones.run({"do": "screen", "goal": "algo", "name": "foo"})
            self.assertIn("foo", out["reply"])
            acciones.run({"do": "screen", "goal": "algo", "name": None})
        texts = [e["text"] for e in kinds(self.order(), "error")]
        self.assertEqual(texts, ["No veo ninguna ventana de foo abierta.", "Dime en qué programa lo hago."])


if __name__ == "__main__":
    unittest.main()
