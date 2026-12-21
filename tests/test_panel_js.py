"""El JavaScript del panel no tiene tests unitarios, pero al menos que no tenga un error de sintaxis: Node revisa el
<script> de index.html y de tablet.html. Se salta si Node no está instalado."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "hace falta Node para comprobar el JavaScript")
class PanelJsTest(unittest.TestCase):
    def check(self, name):
        path = os.path.join(ROOT, "sereno", "panel", "web", name)
        with open(path, encoding="utf-8") as f:
            html = f.read()
        blocks = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html, re.S)
        self.assertTrue(blocks, name)
        with tempfile.TemporaryDirectory() as tmp:
            js = os.path.join(tmp, "panel.js")
            with open(js, "w", encoding="utf-8") as f:
                f.write("\n;\n".join(blocks))
            done = subprocess.run([NODE, "--check", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_index_script_has_valid_syntax(self):
        self.check("index.html")

    def test_tablet_script_has_valid_syntax(self):
        self.check("tablet.html")

    def test_manifest_is_valid_json_and_points_at_real_files(self):
        import json
        web = os.path.join(ROOT, "sereno", "panel", "web")
        with open(os.path.join(web, "manifest.json"), encoding="utf-8") as f:
            manifest = json.load(f)
        self.assertEqual(manifest["display"], "standalone")
        for icon in manifest["icons"]:
            self.assertTrue(os.path.exists(os.path.join(web, icon["src"].lstrip("/"))), icon["src"])

    def test_the_manifest_is_linked_from_the_panel(self):
        with open(os.path.join(ROOT, "sereno", "panel", "web", "index.html"), encoding="utf-8") as f:
            self.assertIn('rel="manifest" href="/manifest.json"', f.read())


if __name__ == "__main__":
    unittest.main()
