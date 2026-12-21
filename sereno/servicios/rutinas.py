"""Rutinas: una orden que se repite a una hora fija («todos los días a las 8 dame el briefing»).

Saved in data/rutinas.json. A background thread (started by app.main) looks at the clock every few seconds and runs
the order through the same path as a spoken one, so the reply ends up in the panel and on the phone. A routine missed
while the PC was off is not run later: each day at its time."""
import datetime
import json
import os
import re
import threading
import time
import unicodedata

DAYS = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
WEEK = [0, 1, 2, 3, 4]
WEEKEND = [5, 6]
TIME = re.compile(r"^(\d{1,2}):(\d{2})$")


def _n(text):
    text = unicodedata.normalize("NFD", (text or "").lower())
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", text.replace(",", " , ")).strip()


def valid_time(value):
    """«HH:MM» (24 h) or ValueError."""
    m = TIME.match(str(value or "").strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ValueError("Hora no válida: %s" % value)
    return "%02d:%02d" % (int(m.group(1)), int(m.group(2)))


def parse_days(text):
    """None for every day, or the weekday numbers (0 = lunes). Raises ValueError on a day it does not know."""
    t = _n(text)
    for prefix in ("todos los ", "todas las ", "todos ", "cada ", "los ", "las ", "el ", "la "):
        if t.startswith(prefix):
            t = t[len(prefix):]
            break
    t = re.sub(r"\bde la semana\b", "", t).strip()
    if t in ("dia", "dias", "manana", "mananas", "diario", "diariamente", "todos", "todas", "todo", "cada"):
        return None
    if not t:
        return None
    if t in ("entre semana", "de lunes a viernes", "laborables", "laborable", "dias de diario"):
        return list(WEEK)
    if t in ("fin de semana", "fines de semana", "finde", "sabado y domingo", "sabados y domingos"):
        return list(WEEKEND)
    m = re.fullmatch(r"de (\w+) a (\w+)", t)
    if m and m.group(1) in DAYS and m.group(2) in DAYS:
        a, b = DAYS.index(m.group(1)), DAYS.index(m.group(2))
        if a <= b:
            return list(range(a, b + 1))
    days = []
    for part in re.split(r"\s*y\s*|\s+e\s+|\s+", t.replace(" , ", " ").replace(",", " ")):
        part = part.strip()
        if not part:
            continue
        part = re.sub(r"^(?:los|las|el|la)(?:\s+|$)", "", part)
        if not part:
            continue
        if part.endswith("s") and part[:-1] in DAYS:
            part = part[:-1]
        if part not in DAYS:
            raise ValueError("No entiendo el día «%s»." % part)
        days.append(DAYS.index(part))
    return sorted(set(days))


def describe(item):
    """«todos los días a las ocho, el resumen del día», for replies and the list of routines."""
    from sereno.servicios import agenda
    days = item.get("days")
    if days is None:
        when = "todos los días"
    elif sorted(days) == WEEK:
        when = "de lunes a viernes"
    elif sorted(days) == WEEKEND:
        when = "los fines de semana"
    else:
        shown = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
        names = [shown[d] for d in days if 0 <= d < 7]
        when = "los " + (", ".join(names[:-1]) + (" y " if len(names) > 1 else "") + names[-1] if names else "—")
    h, m = (int(x) for x in item["time"].split(":"))
    order = item["text"]
    what = "el resumen del día" if order == "buenos días" else "«%s»" % order
    return "%s %s, %s" % (when, agenda.spoken_time(datetime.time(h, m)), what)


class Routines:
    def __init__(self, on_fire=None, path=None, clock=time.time, every=15):
        self.on_fire, self.path, self.clock, self.every = on_fire, path, clock, every
        self.lock, self.save_lock = threading.Lock(), threading.Lock()
        self.items = self._load()
        self.next_id = max([r["id"] for r in self.items] + [int(time.time()) - 1]) + 1
        self.stop_event = threading.Event()
        self.thread = None

    def _load(self):
        if not self.path or not os.path.exists(self.path):
            return []
        try:
            with open(self.path, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            return []
        items = []
        for r in raw if isinstance(raw, list) else []:
            try:
                days = r.get("days")
                days = None if days is None else sorted({int(d) for d in days if 0 <= int(d) < 7})
                items.append({"id": int(r["id"]), "time": valid_time(r["time"]), "days": days,
                              "text": str(r["text"])[:300], "last": r.get("last")})
            except (KeyError, TypeError, ValueError):
                continue
        return items

    def _save(self):
        if not self.path:
            return
        with self.save_lock:
            with self.lock:
                data = [dict(r, days=None if r["days"] is None else list(r["days"])) for r in self.items]
            tmp = self.path + ".tmp"
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)

    def add(self, when, text, days=None):
        when = valid_time(when)
        text = " ".join(str(text or "").split())[:300]
        if not text:
            raise ValueError("Falta la orden de la rutina.")
        if days is not None:
            days = sorted({int(d) for d in days if 0 <= int(d) < 7}) or None
        with self.lock:
            self.next_id += 1
            item = {"id": self.next_id, "time": when, "days": days, "text": text, "last": None}
            self.items.append(item)
        self._save()
        return dict(item)

    def remove(self, routine_id=None, when=None):
        """Removes one routine (by id or by its hour); returns whether something was removed."""
        with self.lock:
            before = len(self.items)
            if routine_id is not None:
                self.items = [r for r in self.items if r["id"] != routine_id]
            elif when is not None:
                self.items = [r for r in self.items if r["time"] != valid_time(when)]
        if len(self.items) != before:
            self._save()
            return True
        return False

    def clear(self):
        with self.lock:
            n = len(self.items)
            self.items = []
        if n:
            self._save()
        return n

    def list(self):
        with self.lock:
            return [dict(r, days=None if r["days"] is None else list(r["days"])) for r in self.items]

    def due(self, now=None):
        """The routines for this moment, marked as run today so a second look in the same minute does not repeat."""
        moment = datetime.datetime.fromtimestamp(self.clock() if now is None else now)
        today, hm = moment.date().isoformat(), moment.strftime("%H:%M")
        out = []
        with self.lock:
            for r in self.items:
                if r["time"] != hm or r.get("last") == today:
                    continue
                if r["days"] is not None and moment.weekday() not in r["days"]:
                    continue
                r["last"] = today
                out.append(dict(r))
        if out:
            self._save()
        return out

    def check(self, now=None):
        """Runs what is due now; returns the routines that fired."""
        fired = self.due(now)
        for item in fired:
            if self.on_fire:
                try:
                    self.on_fire(item)
                except Exception:
                    pass
        return fired

    def start(self):
        """Starts the background thread that checks the clock (app.main)."""
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        while not self.stop_event.is_set():
            self.check()
            self.stop_event.wait(self.every)

    def stop(self):
        self.stop_event.set()
