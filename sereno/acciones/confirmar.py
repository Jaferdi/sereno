"""What waits for the user's yes: one parked intent with a token that expires."""
import secrets
import threading
import time

from sereno import acciones, config
from sereno.windows import pantalla


PENDING = {"token": None, "intent": None, "until": 0.0}
PENDING_LOCK = threading.Lock()


def take_pending(token=None):
    """The parked intent, cleared in the same locked step, or None if there is none, it expired or the token is wrong.
    Checking and clearing separately let a double tap (or a tap plus a spoken "sí") run it twice."""
    with PENDING_LOCK:
        if PENDING["intent"] and time.time() >= PENDING["until"]:
            PENDING.update(token=None, intent=None)
        if not PENDING["intent"]:
            return None
        if token is not None and not (PENDING["token"] and config.same_secret(token, PENDING["token"])):
            return None
        intent = PENDING["intent"]
        PENDING.update(token=None, intent=None)
        return intent


def park_screen(intent, hwnd, out):
    """(spoken reply, token): when the agent stopped to wait for the user, parks the rest of the run for their yes."""
    if not out.get("pending"):
        return out["say"], None
    pending = out["pending"]
    rest = {"do": "screen", "goal": intent["goal"], "name": intent.get("name"), "hwnd": pending.get("hwnd") or hwnd,
            "history": pending["history"], "approved": pending["step"], "site": pending.get("site"),
            "login_ok": pending.get("login_ok", False)}
    # Signing in takes longer than saying yes.
    return out["say"], park(rest, 300 if out["say"] == pantalla.LOGIN_SAY else 60)


def park(intent, seconds=60):
    """Parks the intent until the user says yes; returns the token that confirms it."""
    token = secrets.token_urlsafe(12)
    with PENDING_LOCK:
        PENDING.update(token=token, intent=intent, until=time.time() + seconds)
    return token


def park_intent(intent):
    """The brain's hook: parks the intent if it may only run after a yes (acciones.pide_confirmacion), else None."""
    return park(intent) if acciones.needs_confirmation(intent) else None


def discard():
    """Forgets what was waiting for a yes ("Jarvis, calla")."""
    with PENDING_LOCK:
        PENDING.update(token=None, intent=None)


def confirm_pending():
    intent = take_pending()
    if not intent:
        return "No hay nada pendiente de confirmar."
    return acciones.run(intent)["reply"]
