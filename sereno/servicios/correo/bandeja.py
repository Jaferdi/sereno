"""The mailbox shared by the panel: the cached mail, its analyses and the applications, refreshed in the background."""
import os
import threading
import time

from sereno.servicios.correo import analisis, candidaturas, clasificacion, comun


# ---------------------------------------------------------------- shared state

class Mailbox:
    """What the server keeps in memory: the last fetch, the analyses and the applications, behind a lock."""

    def __init__(self, data_dir):
        self.lock = threading.Lock()
        self.busy = threading.Lock()
        self.apps = candidaturas.Applications(os.path.join(data_dir, "candidaturas.json"))
        self.analyses = analisis.Analyses(os.path.join(data_dir, "correo-analisis.json"))
        self.items, self.at, self.error, self.known = [], 0.0, None, None
        self.failed_at = 0.0

    def refresh(self, fetcher, llm=None, me=None):
        """fetcher(days) -> messages. Returns the important messages not seen before; nothing on the first cycle."""
        days = 3 if self.apps.exists() else 30
        try:
            msgs = clasificacion.annotate(fetcher(days), me)
        except comun.MailError as exc:
            with self.lock:
                self.error, self.failed_at = exc.kind, time.time()
            raise
        for m in msgs:
            if m["kind"] in ("persona", "respuesta"):
                self.analyses.analyze(m, llm)
        with self.lock:
            analyses = {m["id"]: self._analysis(m) for m in msgs if m["kind"] in ("persona", "respuesta")}
            self.apps.apply_all(msgs, analyses)
            ids = {m["id"] for m in msgs}
            new = [m for m in msgs if m["id"] not in (self.known or ()) and m["kind"] in comun.IMPORTANT] \
                if self.known is not None else []
            self.known = (self.known or set()) | ids
            self.items, self.at, self.error = msgs, time.time(), None
        return new

    def _analysis(self, msg):
        return self.analyses.get(msg["id"]) or analisis.analyze(msg, None)

    def analyses_for(self, msgs):
        with self.lock:
            return {m["id"]: self._analysis(m) for m in msgs}

    def ensure(self, fetcher, llm=None, me=None, max_age=300, wait=8):
        """Refreshes in a thread when the state is older than max_age and waits up to `wait` seconds for it."""
        def stale():
            # After a failure, not again for a minute: without network every question waited for the whole timeout.
            return time.time() - self.at > max_age and time.time() - self.failed_at >= 60

        if not stale():
            return

        def run():
            with self.busy:
                if stale():
                    try:
                        self.refresh(fetcher, llm, me)
                    except comun.MailError:
                        pass

        t = threading.Thread(target=run, daemon=True)
        t.start()
        t.join(wait)
