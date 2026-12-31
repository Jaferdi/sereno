"""Speaking the reply while the model writes it (asistente/flujo.py and its use in the brain and the voice)."""
import io
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.asistente import cerebro, flujo, llm  # noqa: E402
from sereno.voz import puente  # noqa: E402


def pieces(text, size):
    return [text[i:i + size] for i in range(0, len(text), size)]


class ReplyStreamTest(unittest.TestCase):
    def run_stream(self, answer, size=3, **kw):
        said = []
        stream = flujo.ReplyStream(said.append, **kw)
        for piece in pieces(json.dumps(answer, ensure_ascii=False), size):
            stream.feed(piece)
        stream.finish()
        return said, stream

    def test_sentences_come_out_one_by_one_before_the_end(self):
        said = []
        stream = flujo.ReplyStream(said.append)
        text = json.dumps({"acciones": [], "respuesta": "Un eclipse tapa el sol. Dura minutos. Es bonito."})
        stream.feed(text[:text.index("Dura") + 5])
        self.assertEqual(said, ["Un eclipse tapa el sol."])
        stream.feed(text[text.index("Dura") + 5:])
        stream.finish()
        self.assertEqual(said, ["Un eclipse tapa el sol.", "Dura minutos.", "Es bonito."])

    def test_a_reply_with_actions_is_never_spoken_early(self):
        said, _ = self.run_stream({"acciones": [{"herramienta": "apagar_en"}], "respuesta": "Apago el PC. Vale."})
        self.assertEqual(said, [])

    def test_escapes_cut_in_two_and_unicode(self):
        said, _ = self.run_stream({"acciones": [], "respuesta": "Dijo \"hola\" en León.\nY se fue."}, size=1)
        self.assertEqual(said, ['Dijo "hola" en León.', "Y se fue."])

    def test_reply_before_actions_waits_until_they_are_known(self):
        text = '{"respuesta": "Hola. Qué tal.", "acciones": []}'
        said = []
        stream = flujo.ReplyStream(said.append)
        stream.feed(text[:25])
        self.assertEqual(said, [])
        stream.feed(text[25:])
        stream.finish()
        self.assertEqual(said, ["Hola.", "Qué tal."])

    def test_links_are_not_read_aloud(self):
        said, _ = self.run_stream({"acciones": [], "respuesta": "Míralo en [la web](https://x.es). Ya está."})
        self.assertEqual(said, ["Míralo en la web.", "Ya está."])

    def test_a_refused_sentence_stops_the_stream(self):
        said, stream = self.run_stream({"acciones": [], "respuesta": "Vale. Tendría que buscarlo en internet. Lo siento."},
                                       keep=lambda s: "internet" not in s)
        self.assertEqual(said, ["Vale."])
        self.assertTrue(stream.stopped)


class LocalStreamTest(unittest.TestCase):
    def test_lm_studio_events_feed_the_text(self):
        answer = "Hola. ¿Qué tal?"
        events = ["data: %s\n" % json.dumps({"choices": [{"delta": {"content": p}}]}) for p in pieces(answer, 4)]
        events += ["data: %s\n" % json.dumps({"choices": [], "usage": {"prompt_tokens": 5}}), "data: [DONE]\n"]
        got = []
        with mock.patch.object(llm, "server_open", return_value=True), \
                mock.patch.object(llm.urllib.request, "urlopen",
                                  return_value=io.BytesIO("".join(events).encode())) as urlopen:
            text, usage = llm.llm_text("http://x/v1", "m", [], 0, 10, 5, on_text=got.append)
        body = json.loads(urlopen.call_args[0][0].data)
        self.assertTrue(body["stream"])
        self.assertEqual("".join(got), answer)
        self.assertEqual(text, answer)
        self.assertEqual(usage, {"prompt_tokens": 5})


class ClaudeStreamTest(unittest.TestCase):
    def test_the_answer_does_not_wait_for_claude_to_close(self):
        # Claude Code takes half a second to close after its last line, and every order it answered waited for that.
        code = "import sys, time; sys.stdin.read(); print('{\"type\": \"result\"}', flush=True); time.sleep(60)"
        proc = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        self.addCleanup(proc.__exit__, None, None, None)
        self.addCleanup(proc.kill)
        brain = cerebro.Brain("m", None, None, None, lambda line: None, ".", timeout=3)
        self.assertEqual(list(brain._exchange(proc, "{}\n")), [{"type": "result"}])

    def test_structured_output_deltas_are_spoken_and_retries_are_not(self):
        said = []
        stream = flujo.ReplyStream(said.append)
        answer = json.dumps({"acciones": [], "respuesta": "Primera frase. Segunda."})
        block = None
        events = [{"type": "content_block_start", "index": 1,
                   "content_block": {"type": "tool_use", "name": "StructuredOutput"}}]
        events += [{"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta",
                                                                         "partial_json": p}}
                   for p in pieces(answer, 5)]
        events += [{"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "x. y. "}}]
        for event in events:
            block = cerebro.Brain._partial(event, block, stream)
        stream.finish()
        self.assertEqual(said, ["Primera frase.", "Segunda."])
        cerebro.Brain._partial({"type": "content_block_start", "index": 3,
                                "content_block": {"type": "tool_use", "name": "StructuredOutput"}}, block, stream)
        self.assertTrue(stream.stopped)

    def test_the_brain_reports_what_was_already_said(self):
        brain = cerebro.Brain("m", lambda intent: "", lambda intent: None, lambda: "", lambda line: None, ".")

        def call(system, schema, prompt, stream):
            stream.feed(json.dumps({"acciones": [], "respuesta": "Es de noche. Duerme."}))
            stream.finish()
            return {"structured_output": {"acciones": [], "respuesta": "Es de noche. Duerme."}}
        brain._call = call
        said = []
        result = brain.ask("qué hora es", {}, "situación", on_sentence=said.append)
        self.assertEqual(said, ["Es de noche.", "Duerme."])
        self.assertEqual(result["spoken"], "Es de noche. Duerme.")
        self.assertEqual(puente.remainder(result["reply"], result["spoken"]), "")


class VoiceStreamTest(unittest.TestCase):
    def test_remainder(self):
        self.assertEqual(puente.remainder("Hola. Son las tres.", "Hola."), "Son las tres.")
        self.assertEqual(puente.remainder("Otra cosa.", "Hola."), "")

    def test_spoken_stream_plays_in_order_and_stops_on_a_cut(self):
        played = []
        voice = puente.Voice.__new__(puente.Voice)
        voice.lock = puente.threading.Lock()
        voice.reply_turn, voice.hush, voice.speak_until, voice.headset = 0, 0, 0.0, False
        voice._speak = lambda text: (text.encode(), 0.05)
        voice._play = played.append
        voice._headset = lambda: False
        voice._log = lambda line: None
        live = puente.SpokenStream(voice)
        live.feed("Uno.")
        live.feed("Dos.")
        self.assertGreater(live.close(), 0)
        for _ in range(100):
            if len(played) == 2:
                break
            time.sleep(0.01)
        self.assertEqual(played, [b"Uno.", b"Dos."])
        live = puente.SpokenStream(voice)
        voice.hush += 1  # the wake word cut the reply
        live.feed("Tres.")
        live.close()
        time.sleep(0.2)
        self.assertEqual(played, [b"Uno.", b"Dos."])


if __name__ == "__main__":
    unittest.main()
