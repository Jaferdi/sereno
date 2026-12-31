"""Health of the background services (mail, game watcher, notifications, local model): what is failing right now, for
the panel.

A watcher that starts failing records it here instead of leaving the error only as a line in voz.log: the panel
shows it, and Jarvis says it once when the failure repeats, so the user does not find out only when an order fails."""
import threading
import time

NAMES = {"mail": "el correo", "games": "la vigilancia de juegos", "notifications": "las notificaciones",
         "model": "el modelo local"}


class Health:
    def __init__(self, clock=time.time, notify=None):
        """notify(source, text): called once, on the second failure in a row, so a service that fails every few
        minutes does not talk all day."""
        self.clock, self.notify = clock, notify
        self.lock = threading.Lock()
        self.items = {}  # source -> {source, ok, error, since, at, fails}

    def ok(self, source):
        """Marks the service as answering again; clears its failure."""
        with self.lock:
            item = self.items.get(source)
            if item and not item["ok"]:
                item.update(ok=True, error="", fails=0, at=self.clock())

    def fail(self, source, error):
        """Records one more failure in a row and returns how many; never raises."""
        error = str(error or "error")[:160]
        say = None
        with self.lock:
            now = self.clock()
            item = self.items.get(source)
            if item is None:
                item = self.items[source] = {"source": source, "ok": True, "error": "", "since": now, "at": now,
                                             "fails": 0}
            if item["ok"]:
                item.update(ok=False, since=now, fails=0)
            item["fails"] += 1
            item["at"], item["error"] = now, error
            if item["fails"] == 2:
                say = "Aviso: %s está fallando: %s" % (NAMES.get(source, source), error)
            fails = item["fails"]
        if say and self.notify:
            try:
                self.notify(source, say)
            except Exception:
                pass
        return fails

    def snapshot(self):
        """The services failing now: [{source, name, error, since, at, fails, down_for}]."""
        with self.lock:
            now = self.clock()
            return [dict({k: v for k, v in item.items() if k != "ok"}, name=NAMES.get(item["source"], item["source"]),
                         down_for=int(max(0.0, now - item["since"])))
                    for item in self.items.values() if not item["ok"] and item["fails"] > 0]

    def reset(self):
        with self.lock:
            self.items.clear()


SALUD = Health()
