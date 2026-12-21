"""What happened with each order, step by step, for the panel's «Órdenes» page and voz.log.

An order starts where it comes in (voz/puente.py for the voice, asistente/ordenes.py for the panel and the MCP) and the
rest of Sereno adds what it does: who decided (rules, local model or Claude) and with which tools, each action with its
arguments, each step of an on-screen task and where and why it stopped, errors, and what Jarvis said later on his own.
In memory and bounded; the lines worth reading later also go to voz.log. Reach it as traza.TRACE (never import TRACE
by name) so the tests can swap it."""
import contextlib
import threading
import time

KEEP = 15  # orders kept
EVENTS = 60  # events kept per order; the oldest go first
TEXT = 200  # characters kept of any text
SKIP = ("do", "herramienta", "say", "history", "hwnd", "approved")  # not arguments, or too long to show
ENDS = {"done": "done", "closed": "done", "pay": "waiting", "risk": "waiting", "login": "waiting", "front": "waiting",
        "other_site": "waiting", "stopped": "stopped"}
LOG = {"decision": "decisión", "action": "acción", "error": "error", "screen": "pantalla paso", "note": "nota",
       "say": "aviso"}


def short(value, limit=TEXT):
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def args_text(intent):
    """«abrir_web consulta=kick.com/imantado»: the tool (or intent) and its non-empty arguments."""
    name = intent.get("herramienta") or intent.get("do") or "?"
    return " ".join([name] + ["%s=%s" % (k, short(v, 80)) for k, v in intent.items()
                              if k not in SKIP and v not in (None, "", [], {})])


def tools_text(tools):
    return "; ".join(args_text(t) for t in tools or [])


def _voice_log(line):
    from sereno import app  # late: importing this module needs no app
    if app.VOICE:
        app.VOICE._log(line)


class Trace:
    def __init__(self, keep=KEEP, events=EVENTS, log=None, clock=time.time):
        self.keep = keep
        self.events = events
        self.log = log
        self.clock = clock
        self.lock = threading.Lock()
        self.local = threading.local()
        self.orders = []  # oldest first
        self.seq = 0
        self.next_id = 1

    def _get(self, order):
        """The order for an explicit id, else this thread's current one, else None. Call with the lock held."""
        oid = order if order is not None else getattr(self.local, "order", None)
        for o in self.orders:
            if o["id"] == oid:
                return o
        return None

    def _new(self, text, source, heard):
        o = {"id": self.next_id, "at": self.clock(), "source": source, "text": short(text),
             "heard": [short(h) for h in heard or ()], "who": "", "reply": "", "times": {}, "tasks": 0,
             "dropped": 0, "events": [], "finished": False, "ok": True, "confirm": False, "end": None,
             "fixed": None}
        self.next_id += 1
        self.orders.append(o)
        del self.orders[:max(0, len(self.orders) - self.keep)]
        self.seq += 1
        return o

    def _event(self, o, kind, text, data):
        o["events"].append({"t": round(self.clock() - o["at"], 1), "kind": kind, "text": short(text), "data": data})
        extra = len(o["events"]) - self.events
        if extra > 0:
            del o["events"][:extra]
            o["dropped"] += extra
        self.seq += 1

    def _line(self, kind, text, data):
        if kind == "end":
            return "pantalla fin (%s): %s" % (data.get("why", ""), text)
        if kind == "screen":
            if not text:  # a plan with nothing missing says nothing worth a line
                return None
            return "%s: %s%s" % (LOG[kind], text, " (%s)" % data["site"] if data.get("site") else "")
        return "%s: %s" % (LOG[kind], text) if kind in LOG else None

    def _write(self, line):
        if line and self.log:
            self.log(line)

    def start(self, text, source, heard=()):
        with self.lock:
            prev = self._get(None)
            if prev and not prev["finished"]:
                prev["finished"] = True
                prev["fixed"] = "failed"
                self._event(prev, "note", "se cortó", {})
            o = self._new(text, source, heard)
            self.local.order = o["id"]
            return o["id"]

    def current(self):
        with self.lock:
            o = self._get(None)
            return o["id"] if o else None

    @contextlib.contextmanager
    def bind(self, order):
        if order is None:
            yield
            return
        before = getattr(self.local, "order", None)
        self.local.order = order
        try:
            yield
        finally:
            self.local.order = before

    def add(self, kind, text, order=None, **data):
        line = None
        with self.lock:
            o = self._get(order)
            if o is None:
                if kind != "say":
                    return False
                o = self._new(text, "notice", ())
                o["finished"] = True
            last = o["events"][-1] if o["events"] else None
            if kind == "say" and last and last["text"] == short(text):
                last["data"]["said"] = True
                self.seq += 1
                return True
            self._event(o, kind, text, data)
            if kind == "decision" and data.get("who") and not o["who"]:
                o["who"] = data["who"]
            line = self._line(kind, short(text), data)
        self._write(line)
        return True

    def finish(self, reply, order=None, ok=True, confirm=False, times=None, state=None):
        line = None
        with self.lock:
            o = self._get(order)
            if o is None:
                return
            o["finished"] = True
            o["reply"] = short(reply)
            o["ok"] = ok
            o["confirm"] = confirm
            if state:
                o["fixed"] = state
            if times:
                t = {k: round(v, 1) for k, v in times.items()}
                seconds = next((e["data"]["seconds"] for e in o["events"]
                                if e["kind"] == "decision" and "seconds" in e["data"]), None)
                if seconds is not None and "cerebro_y_accion" in t:
                    t["cerebro"] = round(seconds, 1)
                    t["accion"] = round(max(0, times["cerebro_y_accion"] - seconds), 1)
                    del t["cerebro_y_accion"]
                o["times"] = t
            if getattr(self.local, "order", None) == o["id"]:
                self.local.order = None
            self.seq += 1
            if o["source"] != "voice":
                line = "orden (%s): %s | respuesta: %s" % (o["source"], o["text"], o["reply"])
        self._write(line)

    def begin_task(self, order, text):
        with self.lock:
            o = self._get(order)
            if o is None:
                return
            o["tasks"] += 1
            self._event(o, "screen", text, {"step": "start"})
        self._write(self._line("screen", short(text), {}))

    def end_task(self, order, why, say):
        line = None
        with self.lock:
            o = self._get(order)
            if o is None:
                return
            o["tasks"] = max(0, o["tasks"] - 1)
            o["end"] = why
            data = {"why": why}
            self._event(o, "end", say, data)
            line = self._line("end", short(say), data)
        self._write(line)

    def ignored(self, text, source, heard, why):
        with self.lock:
            o = self._new(text, source, heard)
            o["finished"] = True
            o["fixed"] = "ignored"
            self._event(o, "note", why, {})

    def _state(self, o):
        if o["fixed"]:
            return o["fixed"]
        if not o["finished"] or o["tasks"] > 0:
            return "running"
        if o["end"]:
            return ENDS.get(o["end"], "failed")
        if not o["ok"] or any(e["kind"] == "error" for e in o["events"]):
            return "failed"
        return "waiting" if o["confirm"] else "done"

    def snapshot(self, since=0):
        with self.lock:
            if since == self.seq:
                return {"seq": self.seq, "changed": False, "orders": []}
            hidden = ("finished", "ok", "confirm", "end", "fixed")
            orders = []
            for o in reversed(self.orders):
                c = {k: v for k, v in o.items() if k not in hidden}
                c["heard"] = list(o["heard"])
                c["times"] = dict(o["times"])
                c["events"] = [dict(e, data=dict(e["data"])) for e in o["events"]]
                c["state"] = self._state(o)
                orders.append(c)
            return {"seq": self.seq, "changed": True, "orders": orders}


TRACE = Trace(log=_voice_log)
