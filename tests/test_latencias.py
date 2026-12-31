import contextlib
import io
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno import rutas, traza  # noqa: E402
from sereno.asistente import latencias  # noqa: E402


def at(moment):
    return time.mktime(time.strptime(moment, "%Y-%m-%d %H:%M"))


class P95Test(unittest.TestCase):
    def test_it_is_a_measured_time_that_95_in_100_do_not_exceed(self):
        self.assertEqual(latencias.p95(range(100, 0, -1)), 95)
        self.assertEqual(latencias.p95(range(1, 21)), 19)
        self.assertEqual(latencias.p95(range(1, 22)), 20)

    def test_with_few_samples_it_is_the_longest(self):
        self.assertEqual(latencias.p95([0.2, 0.9, 0.1]), 0.9)
        self.assertEqual(latencias.p95([0.3]), 0.3)


class LatenciasTest(unittest.TestCase):
    """Written with the trace itself, so a change in what it saves shows up here."""

    def setUp(self):
        self.data = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.data)
        self.now = at("2026-12-22 12:00")
        self.trace = traza.Trace(clock=lambda: self.now, path=os.path.join(self.data, "ordenes.jsonl"))

    def order(self, who, brain, action, **voice):
        self.trace.start("una orden", "voice" if voice else "panel")
        if who:
            self.trace.add("decision", who, who=who, seconds=brain)
        self.trace.finish("Vale.", times=dict(voice, cerebro_y_accion=brain + action))

    def table(self, *argv):
        out = io.StringIO()
        with mock.patch.object(rutas, "DATA", self.data), contextlib.redirect_stdout(out):
            self.assertEqual(latencias.main(list(argv)), 0)
        head, *rows = out.getvalue().splitlines()
        return head, {" ".join(r.split()[:-5]): " ".join(r.split()[-5:]) for r in rows[1:]}

    def test_each_stage_and_the_brain_by_who_decided(self):
        self.order("reglas", 0.0, 0.1, transcripcion=0.2, voz=0.5)
        self.order("local", 0.6, 0.1)
        self.order("claude", 2.0, 4.0, transcripcion=0.4, voz=0.0)
        head, rows = self.table()
        self.assertEqual(head, "3 órdenes con tiempos, del 2026-12-22 12:00 al 2026-12-22 12:00")
        self.assertEqual(rows, {
            "transcripción": "2 0.30 s 0.40 s", "cerebro": "3 0.60 s 2.00 s", "reglas": "1 0.00 s 0.00 s",
            "local": "1 0.60 s 0.60 s", "claude": "1 2.00 s 2.00 s", "acción": "3 0.10 s 4.00 s",
            "voz": "2 0.25 s 0.50 s"})

    def test_what_nobody_decided_is_not_lost(self):
        # A «sí» to something parked goes straight to the action, and the trace cannot split its time.
        self.order("", 0.0, 1.5)
        self.assertEqual(self.table()[1], {"cerebro y acción": "1 1.50 s 1.50 s"})

    def test_notices_and_ignored_ones_have_no_times(self):
        self.trace.add("say", "Te toca mirar el horno")
        self.trace.ignored("", "voice", (), "activado pero no entendí nada")
        self.assertEqual(self.table(), ("No hay órdenes con tiempos.", {}))

    def test_since_a_moment_leaves_out_the_older_ones(self):
        # With the hour: the panel changes code when it is restarted, not at midnight.
        for hour, brain in (("11:00", 10.0), ("12:00", 0.4), ("13:00", 0.6)):
            self.now = at("2026-12-24 " + hour)
            self.order("local", brain, 0.1)
        head, rows = self.table("--desde", "2026-12-24T12:00")
        self.assertEqual(head, "2 órdenes con tiempos, del 2026-12-24 12:00 al 2026-12-24 13:00")
        self.assertEqual(rows["cerebro"], "2 0.50 s 0.60 s")
        self.assertEqual(self.table("--desde", "2026-12-24")[1]["cerebro"], "3 0.60 s 10.00 s")
        self.assertEqual(self.table("--desde", "2026-12-25")[1], {})
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            latencias.main(["--desde", "ayer"])

    def test_reading_them_changes_nothing(self):
        self.order("local", 0.4, 0.1)
        path = os.path.join(self.data, "ordenes.jsonl")
        before = os.stat(path).st_mtime_ns
        self.table()
        self.assertEqual((os.stat(path).st_mtime_ns, os.listdir(self.data)), (before, ["ordenes.jsonl"]))


if __name__ == "__main__":
    unittest.main()
