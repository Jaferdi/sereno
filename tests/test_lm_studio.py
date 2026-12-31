"""LM Studio with its server closed: known at once instead of 2 s per request, and opened again by a watcher."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno import salud, vigilantes  # noqa: E402
from sereno.asistente import llm  # noqa: E402

URL = "http://127.0.0.1:1235/v1"


class ClosedServerTest(unittest.TestCase):
    def test_a_closed_server_is_known_at_once(self):
        # Windows insists for 2 s on a port nobody listens to, and an order asks four times before Claude gets it.
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            url = "http://127.0.0.1:%d/v1" % s.getsockname()[1]
        for ask in (lambda: llm.loaded_models(url), lambda: llm._post(url + "/embeddings", {}, 2),
                    lambda: llm.llm_text(url, "m", [], 0, 10, 20)):
            started = time.time()
            with self.assertRaisesRegex(OSError, "cerrado"):
                ask()
            self.assertLess(time.time() - started, 1)

    @mock.patch.dict(llm._closed, clear=True)  # other tests leave this port marked as closed, by the real clock
    def test_an_order_finds_out_once(self):
        # Four requests in a row, each one waiting 0.2 s to hear the same.
        clock = mock.Mock(monotonic=mock.Mock(return_value=100.0))
        with mock.patch.object(llm, "server_open", return_value=False) as look, mock.patch.object(llm, "time", clock):
            for seconds, looks in ((100.0, 1), (100.5, 1), (103.0, 2)):
                clock.monotonic.return_value = seconds
                with self.assertRaisesRegex(OSError, "cerrado"):
                    llm._post("http://127.0.0.1:9/v1/embeddings", {}, 2)
                self.assertEqual(look.call_count, looks)

    def test_an_open_server_is_asked(self):
        class Studio(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"models": [{"key": "m", "loaded_instances": [{"id": "m:1"}]}]}).encode())

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Studio)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.assertEqual(llm.loaded_models("http://127.0.0.1:%d/v1" % server.server_port), {"m": ["m:1"]})


class NoReasoningTest(unittest.TestCase):
    """reasoning_effort "none" did not stop it: 674 of 676 orders came with reasoning, half of what the model wrote."""

    def body(self, model):
        with mock.patch.object(llm, "_post", return_value={"choices": [{"message": {"content": "{}"}}]}) as post:
            llm.llm_json(URL, model, [], {}, 0, 400, 20)
        return post.call_args.args[1]

    def test_the_thinking_channel_and_line_breaks_are_ruled_out(self):
        vetoed = self.body("nemotron-3.5-bolt-e4b-artemis")["logit_bias"]
        self.assertEqual([vetoed.get(token) for token in ("100", "107", "137")], [-100] * 3)

    def test_another_model_is_left_alone(self):
        # In its vocabulary the same ids are words.
        self.assertNotIn("logit_bias", self.body("ternary-bonsai-2.5-27b"))


class StartServerTest(unittest.TestCase):
    def start(self, opened, **run):
        with mock.patch.object(llm.subprocess, "run", **run) as ran, \
                mock.patch.object(llm, "server_open", return_value=opened):
            llm.start_server(URL)
        return ran.call_args

    def test_it_runs_lms_hidden_and_without_pipes(self):
        # LM Studio stays open and would inherit them: reading its output would never end.
        args, options = self.start(True, return_value=mock.Mock(returncode=0))
        self.assertEqual(args[0][1:], ["server", "start", "--port", "1235"])
        self.assertEqual([options[k] for k in ("stdin", "stdout", "stderr")], [subprocess.DEVNULL] * 3)
        self.assertEqual(options["creationflags"], subprocess.CREATE_NO_WINDOW)

    def test_a_server_that_stays_closed_is_an_error(self):
        for run in ({"return_value": mock.Mock(returncode=1)}, {"side_effect": FileNotFoundError()},
                    {"side_effect": subprocess.TimeoutExpired("lms", 90)}):
            with self.assertRaisesRegex(RuntimeError, "LM Studio no abre su servidor"):
                self.start(False, **run)


class WatchModelTest(unittest.TestCase):
    def watch(self, is_open=False, start=None, cycles=1, game=False, local_model="nemotron", config=None, ready=None):
        """Lets the watcher go round `cycles` times: (times it opened the server, seconds it waited, health)."""
        self.brain = mock.Mock(local_model=local_model, llm=URL)
        self.brain.get_ready.side_effect = ready
        health, waits = salud.Health(), []

        def sleep(seconds):
            waits.append(seconds)
            if len(waits) == cycles:
                raise StopIteration

        with mock.patch.multiple(vigilantes.app, create=True, BRAIN=self.brain,
                                 GAME=mock.Mock(on=game), VOICE=mock.Mock(), CONFIG=config or {}), \
                mock.patch.object(vigilantes.llm, "server_open", return_value=is_open), \
                mock.patch.object(vigilantes.llm, "start_server", side_effect=start) as started, \
                mock.patch.object(vigilantes.salud, "SALUD", health), \
                mock.patch.object(vigilantes.time, "sleep", side_effect=sleep), self.assertRaises(StopIteration):
            vigilantes.watch_model()
        return started.call_count, waits, health.snapshot()

    def test_a_closed_server_is_opened(self):
        started, _, failing = self.watch()
        self.assertEqual((started, failing), (1, []))

    def test_an_open_server_is_left_alone(self):
        self.assertEqual(self.watch(is_open=True)[0], 0)

    def test_it_is_not_opened_when_the_local_model_is_not_used(self):
        for state in ({"game": True}, {"local_model": ""}, {"config": {"claude": False}}):
            self.assertEqual(self.watch(**state)[0], 0, state)

    def test_a_failure_is_shown_and_not_retried_every_half_minute(self):
        started, waits, failing = self.watch(start=RuntimeError("LM Studio no abre su servidor"), cycles=2)
        self.assertEqual((started, waits), (2, [300, 300]))
        self.assertEqual([(f["name"], f["fails"]) for f in failing], [("el modelo local", 2)])

    def test_the_model_is_got_ready_without_waiting_for_an_order(self):
        for is_open in (False, True):
            self.watch(is_open=is_open, cycles=2)
            self.assertEqual(self.brain.get_ready.call_count, 2)
        self.watch(is_open=True, game=True)
        self.brain.get_ready.assert_not_called()

    def test_a_model_that_does_not_load_is_shown(self):
        _, waits, failing = self.watch(is_open=True, ready=OSError("HTTP Error 404"))
        self.assertEqual((waits, [f["name"] for f in failing]), ([300], ["el modelo local"]))

    def test_it_runs_with_the_other_watchers(self):
        self.assertIn(vigilantes.watch_model, vigilantes.WATCHERS)


if __name__ == "__main__":
    unittest.main()
