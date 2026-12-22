"""The local model is loaded on purpose, so LM Studio's Auto-Evict never swaps it out for the embedding model."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.asistente import cerebro  # noqa: E402


class FakeStudio:
    def __init__(self, *instances):
        self.instances, self.calls = list(instances), []

    def loaded(self, url):
        return {"local": list(self.instances)} if self.instances else {}

    def post(self, url, body, timeout):
        what = url.rsplit("/", 1)[1]
        self.calls.append(what)
        if what == "unload":
            self.instances.remove(body["instance_id"])
            return {}
        self.instances.append("local")
        return {"instance_id": "local"}

    def ask(self, *a, **kw):
        self.calls.append("ask")
        return {"acciones": [], "respuesta": "hola"}, {}


class PinnedModelTest(unittest.TestCase):
    def studio(self, *instances):
        studio = FakeStudio(*instances)
        for name, fake in (("loaded_models", studio.loaded), ("_post", studio.post), ("llm_json", studio.ask)):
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

    def test_a_failed_load_still_asks_the_model(self):
        studio = self.studio()
        with mock.patch.object(cerebro, "_post", side_effect=OSError("sin API de carga")):
            self.order()
        self.assertEqual(studio.calls, ["ask"])


if __name__ == "__main__":
    unittest.main()
