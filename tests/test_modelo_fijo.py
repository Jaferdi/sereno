"""The local model is loaded on purpose, so LM Studio's Auto-Evict never swaps it out for the embedding model."""
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.asistente import cerebro  # noqa: E402


class FakeStudio:
    def __init__(self, *instances):
        self.instances, self.calls = list(instances), []

    def loaded(self, url):
        return {name: [name] for name in self.instances}

    def post(self, url, body, timeout):
        what = url.rsplit("/", 1)[1]
        self.calls.append(what)
        if what == "unload":
            self.instances.remove(body["instance_id"])
            return {}
        self.instances.append(body["model"])
        return {"instance_id": body["model"]}

    def ask(self, *a, **kw):
        self.calls.append("ask")
        return "hola", {}


class PinnedModelTest(unittest.TestCase):
    def studio(self, *instances):
        studio = FakeStudio(*instances)
        for name, fake in (("loaded_models", studio.loaded), ("_post", studio.post), ("llm_text", studio.ask)):
            patch = mock.patch.object(cerebro, name, fake)
            patch.start()
            self.addCleanup(patch.stop)
        self.brain = cerebro.Brain("m", lambda i: "", lambda i: None, lambda: "", lambda *_: None, ".",
                                   local_model="local", use_local=lambda: True)
        return studio

    def order(self):
        self.brain._call_local("sistema", {"properties": {"acciones": {"items": {"anyOf": []}}}}, "hola")

    def test_an_order_loads_the_model_before_asking_it(self):
        studio = self.studio()
        self.order()
        self.assertEqual(studio.calls, ["load", "ask"])

    def test_a_copy_someone_else_loaded_is_replaced_once(self):
        studio = self.studio("local")  # may be a just-in-time copy, which the next embedding would throw out
        self.order()
        self.order()
        self.assertEqual(studio.calls, ["unload", "load", "ask", "ask"])

    def test_after_freeing_the_gpu_the_same_id_is_not_taken_for_ours(self):
        studio = self.studio()
        self.order()
        self.brain.free_gpu()
        studio.instances.append("local")
        studio.calls.clear()
        self.order()
        self.assertEqual(studio.calls, ["unload", "load", "ask"])

    def test_the_model_that_picks_the_examples_is_loaded_on_purpose_too(self):
        # Loaded just in time it left after an hour without orders, and the next one waited 1.6 s for it.
        studio = self.studio()
        self.brain.examples = mock.Mock(embed=mock.Mock(model="vectores"))
        self.order()
        self.order()
        self.assertEqual(studio.instances, ["local", "vectores"])
        self.assertEqual(studio.calls, ["load", "load", "ask", "ask"])

    def test_all_is_ready_before_the_first_order(self):
        studio = self.studio("local")  # the copy of the panel that was running before
        for _ in range(3):  # the watcher asks every half a minute
            self.brain.get_ready(lambda: {})
        self.assertEqual(studio.calls, ["unload", "load", "ask"])
        studio.calls.clear()
        self.order()
        self.assertEqual(studio.calls, ["ask"])

    def test_it_is_ready_again_after_a_game_and_after_somebody_unloads_it(self):
        studio = self.studio()
        self.brain.get_ready(lambda: {})
        for take_out in (self.brain.free_gpu, studio.instances.clear):
            take_out()
            studio.calls.clear()
            self.brain.get_ready(lambda: {})
            self.assertEqual(studio.calls, ["load", "ask"])

    def test_it_reads_its_instructions_when_the_wake_word_only_loaded_it(self):
        studio = self.studio()
        self.order()
        studio.calls.clear()
        for _ in range(2):
            self.brain.get_ready(lambda: {})
        self.assertEqual(studio.calls, ["ask"])

    def test_nothing_is_loaded_when_a_game_begins_meanwhile(self):
        studio = self.studio()
        self.brain.use_local = lambda: False
        self.brain.get_ready(lambda: {})
        self.assertEqual(studio.calls, [])

    def test_a_game_waits_for_a_load_under_way_to_take_it_out(self):
        studio = self.studio()
        freeing = threading.Thread(target=self.brain.free_gpu)
        with self.brain.load_lock:
            freeing.start()
            freeing.join(0.05)
            self.brain._pin()
        freeing.join(2)
        self.assertEqual(studio.instances, [])

    def test_a_failed_load_still_asks_the_model(self):
        studio = self.studio()
        with mock.patch.object(cerebro, "_post", side_effect=OSError("sin API de carga")):
            self.order()
        self.assertEqual(studio.calls, ["ask"])


if __name__ == "__main__":
    unittest.main()
