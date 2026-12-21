import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno import instancia  # noqa: E402


@unittest.skipUnless(os.name == "nt", "el mutex con nombre es de Windows")
class InstanciaTest(unittest.TestCase):
    def test_a_second_panel_for_the_same_config_steps_back(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config-a.json")
        self.assertTrue(instancia.acquire(path))
        self.assertFalse(instancia.acquire(path))

    def test_another_config_can_run_alongside(self):
        here = os.path.dirname(os.path.abspath(__file__))
        self.assertTrue(instancia.acquire(os.path.join(here, "config-b.json")))
        self.assertTrue(instancia.acquire(os.path.join(here, "config-c.json")))

    def test_the_mutex_name_depends_on_the_config_path(self):
        self.assertNotEqual(instancia.mutex_name(r"C:\uno\panel-config.json"),
                            instancia.mutex_name(r"C:\otro\panel-config.json"))
        self.assertEqual(instancia.mutex_name(r"C:\Uno\Panel-Config.json"),
                         instancia.mutex_name(r"c:\uno\panel-config.json"))


if __name__ == "__main__":
    unittest.main()
