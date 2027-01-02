"""What Sereno can do: one function per kind of intent, registered under the intent's "do".

An intent is the dict the rules (asistente/reglas.py) or the brain (asistente/herramientas.py) build from an order,
such as {"do": "remind", "seconds": 600, "text": "la pizza"}. run() runs it and returns the reply:
{"reply": "...", "ok": True, ...}.

A handler is registered with @action("do", ...) and returns:
- None: the reply is the intent's own "say" (or "Hecho.");
- a str: that is the reply;
- a dict with "reply": the whole result, as is;
- a dict without "reply": "say" is the reply and the other keys go with it (such as "confirm" or "cancel").

`confirm` says whether the intent waits for the user's yes before it runs (True, or a function of the intent). It is
the one place that decides what cannot be done without asking: acciones/confirmar.py parks those.
"""

import threading
import time

from sereno import traza

_REGISTRY = {}
_ahead, _ahead_lock = [], threading.RLock()  # what run_ahead() has done: (intent, result, until when, what undoes it)


def action(*names, confirm=False):
    """Registers the decorated function as the handler of the intents whose "do" is any of `names`."""
    def register(fn):
        for name in names:
            if name in _REGISTRY:
                raise ValueError("La acción %r ya está registrada" % name)
            _REGISTRY[name] = (fn, confirm)
        return fn
    return register


def _what(intent):
    """The intent without what is only told of it: the rules and the model word the same thing differently."""
    return {k: v for k, v in intent.items() if k not in ("say", "quiet") and v is not None}


def run_ahead(intent, undo=None):
    """Runs the intent in the pause that should end the order. When run() gets it, alone or with whatever was said after
    the pause, it is already done. undo: the intent that puts things back if the order was for something else after all
    ("baja el volumen… de Spotify")."""
    with _ahead_lock:
        _ahead[:] = [d for d in _ahead if time.monotonic() < d[2]]
        if any(d[0] == _what(intent) for d in _ahead):
            return
        try:
            _ahead.append((_what(intent), run(intent), time.monotonic() + 15, undo))
        except Exception:
            pass  # it is not done: run() will try it again, and there is someone to tell


def _undo_ahead(entries):
    for entry in entries:
        _ahead.remove(entry)
        if entry[3] and time.monotonic() < entry[2]:
            run(entry[3])


def forget_ahead():
    """The order is over: the same thing asked for again is another one."""
    with _ahead_lock:
        _undo_ahead(list(_ahead))


def run(intent):
    """Runs the intent and returns {"reply", "ok", ...}. An unknown "do" only says the intent's "say"."""
    fn, _ = _REGISTRY.get(intent.get("do"), (None, None))
    traza.TRACE.add("action", traza.args_text(intent))
    with _ahead_lock:  # it may still be at it
        done = next((d for d in _ahead if d[0] == _what(intent) and time.monotonic() < d[2]), None)
        if done:
            _ahead.remove(done)
            return done[1]
        _undo_ahead([d for d in _ahead if d[0]["do"] == intent.get("do")])
    try:
        out = fn(intent) if fn else None
    except Exception as exc:
        traza.TRACE.add("error", "%s: %s" % (intent.get("do"), exc or exc.__class__.__name__))
        raise
    if isinstance(out, dict) and "reply" in out:
        return out
    extra = dict(out) if isinstance(out, dict) else {}
    say = extra.pop("say", None) if isinstance(out, dict) else out
    if say is None:
        say = intent.get("say")
    return dict({"reply": say or "Hecho.", "ok": True}, **extra)


def needs_confirmation(intent):
    """True when the intent may only run after the user says yes (shutting down, deleting, writing in the calendar...)."""
    _, confirm = _REGISTRY.get(intent.get("do"), (None, False))
    return bool(confirm(intent) if callable(confirm) else confirm)


def registered():
    return set(_REGISTRY)


@action("held", confirm=True)
def held(intent):
    """What Claude asked for after reading the web: all of it waits for one yes (asistente/cerebro.py)."""
    from sereno import app  # late: app imports this package
    return app.BRAIN.run_held()


# The handlers register themselves when imported. Last, so @action exists when they import this package.
from sereno.acciones import en_pantalla, info, multimedia, sistema, sonido, web  # noqa: E402,F401
