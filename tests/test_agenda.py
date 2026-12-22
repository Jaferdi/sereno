import datetime
import io
import os
import re
import shutil
import sys
import tempfile
import unittest
import urllib.error
import zoneinfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.servicios import agenda  # noqa: E402
from sereno.asistente import reglas  # noqa: E402
from sereno.asistente import herramientas  # noqa: E402

DAY = datetime.date(2026, 12, 14)  # a Monday


def ics(*events):
    return "BEGIN:VCALENDAR\r\n" + "".join("BEGIN:VEVENT\r\n%s\r\nEND:VEVENT\r\n" % "\r\n".join(e)
                                           for e in events) + "END:VCALENDAR"


def local(d):
    return d.strftime("%Y%m%dT%H%M%S")


def utc(d):
    return d.astimezone(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


T = datetime.datetime.combine(DAY, datetime.time())

# The same cases as the widget's own test (run-tests.ps1), on a fixed day.
WIDGET_CASES = ics(
    ["UID:utc", "DTSTART:" + utc(T.replace(hour=10)), "DTEND:" + utc(T.replace(hour=11)),
     "SUMMARY:UTC Reuni\\, equipo\\; fold", " ed"],
    ["UID:tz", "DTSTART;TZID=Europe/Madrid:" + local(T.replace(hour=12)),
     "DTEND;TZID=Europe/Madrid:" + local(T.replace(hour=13)), "SUMMARY:TZID Comida"],
    ["UID:allday", "DTSTART;VALUE=DATE:20261214", "DTEND;VALUE=DATE:20261215", "SUMMARY:Todo el dia"],
    ["UID:weekly", "DTSTART;TZID=Europe/Madrid:" + local(T - datetime.timedelta(days=14, hours=-15)),
     "DTEND;TZID=Europe/Madrid:" + local(T - datetime.timedelta(days=14, hours=-16)), "RRULE:FREQ=WEEKLY;BYDAY=TH,MO",
     "SUMMARY:Semanal"],
    ["UID:exd", "DTSTART;TZID=Europe/Madrid:" + local(T - datetime.timedelta(days=3, hours=-16)),
     "DTEND;TZID=Europe/Madrid:" + local(T - datetime.timedelta(days=3, hours=-17)), "RRULE:FREQ=DAILY;COUNT=30",
     "EXDATE;TZID=Europe/Madrid:" + local(T.replace(hour=16)), "SUMMARY:Excluido"],
    ["UID:cnt", "DTSTART;TZID=Europe/Madrid:" + local(T - datetime.timedelta(days=14, hours=-8)),
     "DTEND;TZID=Europe/Madrid:" + local(T - datetime.timedelta(days=14, hours=-9)), "RRULE:FREQ=WEEKLY;COUNT=2",
     "SUMMARY:Agotado"],
    ["UID:ovr", "DTSTART;TZID=Europe/Madrid:" + local(T - datetime.timedelta(days=7, hours=-17)),
     "DTEND;TZID=Europe/Madrid:" + local(T - datetime.timedelta(days=7, hours=-18)), "RRULE:FREQ=WEEKLY",
     "SUMMARY:Original"],
    ["UID:ovr", "RECURRENCE-ID;TZID=Europe/Madrid:" + local(T.replace(hour=17)),
     "DTSTART;TZID=Europe/Madrid:" + local(T.replace(hour=18)), "DTEND;TZID=Europe/Madrid:" + local(T.replace(hour=19)),
     "SUMMARY:Override movido"],
    ["UID:tom", "DTSTART:" + utc(T + datetime.timedelta(days=1, hours=10)), "SUMMARY:Manana"],
)

HABITS_PS1 = """$HabitRules = @(
    @{ Name = '09:00 Carrera: CV y LinkedIn'; Days = 1..5 }
    @{ Name = 'Ingl' + [char]0xE9 + 's 30-45 min'; Days = 0..6 }
    @{ Name = '19:00 Gimnasio'; Days = 1, 2, 4, 5, 6 }
    @{ Name = '19:00 Movilidad y espalda'; Days = 3 }
    @{ Name = 'Beber 2,5 L de agua'; Days = 0..6 }
)"""


class IcsTest(unittest.TestCase):
    def test_widget_cases(self):
        got = ["%s %s" % ("todo el día" if e["all_day"] else e["start"].strftime("%H:%M"), e["title"])
               for e in agenda.day_events(WIDGET_CASES, DAY)]
        # TZID events come out in this PC's time, which is UTC on the CI runner.
        def madrid(hour):
            at = datetime.datetime.combine(DAY, datetime.time(hour), zoneinfo.ZoneInfo("Europe/Madrid"))
            return at.astimezone().strftime("%H:%M")

        self.assertEqual(got, ["todo el día Todo el dia", "10:00 UTC Reuni, equipo; folded",
                               madrid(12) + " TZID Comida", madrid(15) + " Semanal", madrid(18) + " Override movido"])

    def test_cancelled_and_other_days_are_left_out(self):
        text = ics(["UID:x", "DTSTART:20261214T090000", "STATUS:CANCELLED", "SUMMARY:No"],
                   ["UID:y", "DTSTART:20261215T090000", "SUMMARY:Mañana"])
        self.assertEqual(agenda.day_events(text, DAY), [])

    def test_a_malformed_event_is_skipped_not_fatal(self):
        text = ics(["UID:a", "DTSTART:20261314T090000", "SUMMARY:Roto"],
                   ["UID:b", "DTSTART:20261214T090000", "RRULE:FREQ=DAILY;INTERVAL=0;COUNT=5", "SUMMARY:Bien"],
                   ["UID:c", "DTSTART:20261214T110000", "RRULE:FREQ=DAILY;UNTIL=2026", "SUMMARY:Raro"])
        self.assertEqual([e["title"] for e in agenda.day_events(text, DAY)], ["Bien"])

    def test_monthly_on_the_31st_clamps_like_the_widget(self):
        text = ics(["UID:m", "DTSTART:20270131T200000", "RRULE:FREQ=MONTHLY;COUNT=3", "SUMMARY:Mes"])
        self.assertEqual([e["title"] for e in agenda.day_events(text, datetime.date(2027, 2, 28))], ["Mes"])


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class FetchTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.cache = os.path.join(self.dir, "agenda-0.ics")
        self.addCleanup(shutil.rmtree, self.dir)

    def opener(self, answers):
        calls = []

        def open_(url, timeout):
            calls.append(url)
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return Resp(a.encode())
        return open_, calls

    def test_retries_a_404_and_keeps_a_copy(self):
        good = ics(["UID:a", "DTSTART:20261214T090000", "SUMMARY:A"])
        opener, calls = self.opener([urllib.error.HTTPError("u", 404, "Not Found", {}, None), good])
        self.assertEqual(agenda.fetch("https://x", self.cache, wait=0, opener=opener), (good, True))
        self.assertEqual(len(calls), 2)
        with open(self.cache, encoding="utf-8", newline="") as f:
            self.assertEqual(f.read(), good)

    def test_falls_back_to_our_copy_then_to_the_widgets(self):
        err = urllib.error.HTTPError("u", 404, "Not Found", {}, None)
        widget = os.path.join(self.dir, "cache-0.ics")
        with open(widget, "w", encoding="utf-8") as f:
            f.write("WIDGET")
        opener, calls = self.opener([err] * 3)
        self.assertEqual(agenda.fetch("https://x", self.cache, widget, wait=0, opener=opener), ("WIDGET", False))
        self.assertEqual(len(calls), 3)
        with open(self.cache, "w", encoding="utf-8") as f:
            f.write("NUESTRA")
        opener, _ = self.opener([err] * 3)
        self.assertEqual(agenda.fetch("https://x", self.cache, widget, wait=0, opener=opener), ("NUESTRA", False))
        opener, _ = self.opener([err] * 3)
        self.assertEqual(agenda.fetch("https://x", os.path.join(self.dir, "no"), None, wait=0, opener=opener),
                         (None, False))

    def test_a_200_that_is_not_a_calendar_is_not_cached(self):
        opener, _ = self.opener(["<html>error</html>"] * 3)
        self.assertEqual(agenda.fetch("https://x", self.cache, wait=0, opener=opener), (None, False))
        self.assertFalse(os.path.exists(self.cache))

    def test_webcal_links(self):
        path = os.path.join(self.dir, "config.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("webcal://p1.icloud.com/published/2/abc\n# nota\n\nPEGA_AQUI\n")
        self.assertEqual(agenda.calendar_urls(path), ["https://p1.icloud.com/published/2/abc"])


class HabitsTest(unittest.TestCase):
    def test_rules_come_from_habits_ps1(self):
        rules = agenda.habit_rules(HABITS_PS1)
        self.assertEqual(rules[1], ("Inglés 30-45 min", set(range(7))))
        self.assertEqual(agenda.habits_for(rules, DAY), ["09:00 Carrera: CV y LinkedIn", "Inglés 30-45 min",
                                                         "19:00 Gimnasio", "Beber 2,5 L de agua"])
        wed = agenda.habits_for(rules, datetime.date(2026, 12, 16))
        self.assertIn("19:00 Movilidad y espalda", wed)
        self.assertNotIn("19:00 Gimnasio", wed)
        self.assertEqual(len(agenda.habits_for(rules, datetime.date(2026, 12, 20))), 2)  # Sunday

    def test_the_real_habits_ps1_still_parses(self):
        path = os.path.join(agenda.WIDGET, "habits.ps1")
        if not os.path.exists(path):
            self.skipTest("no está el widget")
        with open(path, encoding="utf-8-sig") as f:
            self.assertEqual(len(agenda.habits_for(agenda.habit_rules(f.read()), DAY)), 6)  # as in the widget's test

    def test_unknown_syntax_fails_loudly(self):
        with self.assertRaises(ValueError):
            agenda.habit_rules("@{ Name = $nombre; Days = 1..5 }")

    def test_marked_reads_the_widgets_csv(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        path = os.path.join(d, "habitos.csv")
        with open(path, "w", encoding="utf-8-sig") as f:  # what PowerShell 5.1's Export-Csv writes
            f.write('"fecha","habito","hecho"\n"2026-12-13","Inglés 30-45 min","1"\n'
                    '"2026-12-13","19:00 Gimnasio","0"\n"2026-12-14","Inglés 30-45 min","1"\n')
        self.assertEqual(agenda.habits_marked(path, datetime.date(2026, 12, 13)),
                         {"Inglés 30-45 min": True, "19:00 Gimnasio": False})
        self.assertEqual(agenda.habits_marked(os.path.join(d, "no.csv"), DAY), {})


LOG = """# DAILY LOG

```
## Día N — fecha
Prioridades: 1) … 2) … 3) …
Prioridades de mañana:
```

## Día 5 — domingo 13 dic 2026

Prioridades: 1) Correr. 2) Leer.
Prioridades de mañana: 1) CV v2. 2) Llamar a la DGT. 3) Movilidad 19:00 + cena

## Día 6 — lunes 14 dic 2026

**Prioridades**
1. CV v1 completo.
2. Diagnóstico de inglés.

Prioridades de mañana: —
"""


class PrioritiesTest(unittest.TestCase):
    def test_todays_entry_wins(self):
        self.assertEqual(agenda.priorities(LOG, DAY), ["CV v1 completo.", "Diagnóstico de inglés."])

    def test_without_todays_entry_yesterdays_plan_for_tomorrow(self):
        log = LOG[:LOG.index("## Día 6")]
        self.assertEqual(agenda.priorities(log, DAY), ["CV v2", "Llamar a la DGT", "Movilidad 19:00 + cena"])

    def test_stale_or_empty_priorities_are_not_said(self):
        self.assertEqual(agenda.priorities(LOG, datetime.date(2026, 12, 20)), [])
        self.assertEqual(agenda.priorities(LOG, datetime.date(2026, 12, 15)), [])  # "Prioridades de mañana: —"
        self.assertEqual(agenda.priorities("# nada", DAY), [])


class SpokenTest(unittest.TestCase):
    def test_times(self):
        t = datetime.time
        self.assertEqual(agenda.spoken_time(t(9, 0)), "a las nueve")
        self.assertEqual(agenda.spoken_time(t(11, 30)), "a las once y media")
        self.assertEqual(agenda.spoken_time(t(13, 15)), "a la una y cuarto de la tarde")
        self.assertEqual(agenda.spoken_time(t(18, 45)), "a las siete menos cuarto de la tarde")
        self.assertEqual(agenda.spoken_time(t(22, 10)), "a las diez y 10 de la noche")
        self.assertEqual(agenda.spoken_time(t(12, 0)), "a las doce")

    def test_speakable(self):
        self.assertEqual(agenda.speakable("Beber 2,5 L de agua"), "Beber 2,5 litros de agua")
        self.assertEqual(agenda.speakable("Inglés 30-45 min"), "Inglés 30 a 45 minutos")
        self.assertEqual(agenda.speakable("Movilidad 19:00 + cena."), "Movilidad a las siete de la tarde y cena")


MORNING = datetime.datetime(2026, 12, 14, 8, 0)
RULES = agenda.habit_rules(HABITS_PS1)
YESTERDAY = agenda.habits_for(RULES, DAY - datetime.timedelta(days=1))


def ev(h, m, title, mins=60):
    s = datetime.datetime.combine(DAY, datetime.time(h, m))
    return {"title": title, "all_day": False, "start": s, "end": s + datetime.timedelta(minutes=mins)}


class ComposeTest(unittest.TestCase):
    def compose(self, events=(), marked=None, prios=(), now=MORNING, done=None, note=""):
        return agenda.compose(now, list(events), agenda.habits_for(RULES, DAY), done or {}, YESTERDAY,
                              marked if marked is not None else {}, list(prios), note)

    def test_full_morning(self):
        allday = {"title": "Llamar a la DGT", "all_day": True, "start": datetime.datetime.combine(DAY, datetime.time()),
                  "end": datetime.datetime.combine(DAY, datetime.time()) + datetime.timedelta(days=1)}
        text = self.compose([allday, ev(17, 30, "Dentista")], marked={"Inglés 30-45 min": True},
                            prios=["CV v1 completo.", "Diagnóstico de inglés."])
        self.assertEqual(text, "Buenos días. Hoy es lunes 14. Sin hora: llamar a la DGT. A las nueve, Carrera, CV y "
                               "LinkedIn; a las cinco y media de la tarde, Dentista; a las siete de la tarde, "
                               "Gimnasio. Ayer esquivaste con bastante elegancia: Beber 2,5 litros de agua. Yo "
                               "empezaría por CV v1 completo, antes de que se te ocurra algo más urgente. Después, "
                               "diagnóstico de inglés.")

    def test_no_record_of_yesterday_and_empty_day(self):
        text = self.compose(now=datetime.datetime(2026, 12, 14, 19, 10))
        self.assertIn("Buenas tardes.", text)
        self.assertNotIn("Carrera", text)  # 09:00 is long gone
        self.assertIn("Gimnasio", text)
        self.assertRegex(text, r"no marcaste|no consta")

    def test_done_today_is_not_on_the_agenda(self):
        self.assertNotIn("Gimnasio", self.compose(done={"19:00 Gimnasio": True}))

    def test_everything_done_yesterday(self):
        self.assertIn("cumpliste todos", self.compose(marked={h: True for h in YESTERDAY}))

    def test_long_days_stay_under_40_seconds(self):
        events = [ev(8 + i, 0, "Reunión muy importante número %d con el equipo de producto" % i) for i in range(12)]
        text = self.compose(events, prios=["Una prioridad bastante larga para ver qué pasa con el texto"] * 3,
                            note="iCloud no contesta, así que tiro de la copia guardada.")
        self.assertLessEqual(len(text), agenda.MAX_CHARS)
        self.assertRegex(text, r"Y \d+ cosas más\.")


class RoutingTest(unittest.TestCase):
    def test_rules_without_the_brain(self):
        for said in ("Buenos días", "¿Qué tengo hoy?", "¿qué me toca?", "dime mi agenda"):
            self.assertEqual(reglas.interpret(said, {})["do"], "briefing", said)
        self.assertEqual(reglas.interpret("buenas noches", {})["do"], "goodnight")
        self.assertEqual(reglas.interpret("¿qué día es hoy?", {})["do"], "date")
        self.assertNotEqual(reglas.interpret("¿qué tengo que hacer con el coche?", {}).get("do"), "briefing")

    def test_before_the_wake_word(self):
        match = re.compile(reglas.BEFORE_WAKE, re.I).search
        for said in ("Buenos días", "¿Qué tengo hoy", "Oye, ¿qué me toca", "Buenas días"):
            self.assertTrue(match(said), said)
        for said in ("y entonces se lo dije a", "buenas noches", "qué tengo que hacer con el coche de"):
            self.assertFalse(match(said), said)

    def test_brain_tool(self):
        self.assertEqual(herramientas.to_intent("buenos_dias", {}, {}), {"do": "briefing"})
        self.assertIn("buenos_dias", herramientas.SPOKEN_TOOLS)
        self.assertIn("buenos_dias", herramientas.build_schema({})["properties"]["acciones"]["items"]["properties"]
                      ["herramienta"]["enum"])


if __name__ == "__main__":
    unittest.main()
