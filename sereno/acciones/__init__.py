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

from sereno import traza

_REGISTRY = {}


def action(*names, confirm=False):
    """Registers the decorated function as the handler of the intents whose "do" is any of `names`."""
    def register(fn):
        for name in names:
            if name in _REGISTRY:
                raise ValueError("La acción %r ya está registrada" % name)
            _REGISTRY[name] = (fn, confirm)
        return fn
    return register


def run(intent):
    """Runs the intent and returns {"reply", "ok", ...}. An unknown "do" only says the intent's "say"."""
    fn, _ = _REGISTRY.get(intent.get("do"), (None, None))
    traza.TRACE.add("action", traza.args_text(intent))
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


# The handlers register themselves when imported. Last, so @action exists when they import this package.
from sereno.acciones import en_pantalla, info, multimedia, sistema, sonido, web  # noqa: E402,F401
