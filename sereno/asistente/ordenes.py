"""From an order to a reply: rules first, then the brain, then the rules' best guess."""
import time

from sereno import acciones, app, traza
from sereno.acciones import confirmar, en_pantalla
from sereno.asistente import cerebro, frases, reglas
from sereno.servicios import juegos
from sereno.windows import audio, objetivo, ventanas


def assistant_context():
    with app.CONFIG_LOCK:
        actions = [{"id": a["id"], "label": a["label"]} for a in app.CONFIG["actions"]]
    ctx = {"actions": actions, "games": juegos.steam_games(), "apps": [], "devices": [], "reading": False}
    try:
        ctx["apps"] = audio.audio_apps()
        ctx["devices"] = audio.output_devices()
        ctx["reading"] = ventanas.front_is_reading()
    except Exception:
        pass
    return ctx


def situation():
    s = app.STATS.snapshot()
    try:
        device = next((d["label"] for d in audio.output_devices() if d.get("default")), None)
    except Exception:
        device = None
    try:
        hwnd = objetivo.find_window(None)
        front = objetivo.window_title(hwnd) if hwnd else None
    except OSError:
        front = None
    line = cerebro.situation_line(s, s.get("playing"), s.get("reminders"), device, city=app.CONFIG.get("ciudad"),
                                  front=front)
    game = app.SESSIONS.situation()
    return line + "; " + game if game else line


def ask(text, token="", alts=(), on_sentence=None, source="panel"):
    """The reply to an order (typed, said or a confirmation token): {"reply", "ok", "confirm"?, ...}.
    on_sentence(text): the voice, to say a reply with no actions while the brain is still writing it; "spoken" in
    the result is what was already said that way. source: "panel" (the panel or the MCP), "routine"... for the trace."""
    own = traza.TRACE.current() is None  # the voice starts its own order; the panel and the MCP come straight here
    if own:
        traza.TRACE.start(text[:500] if not token else "(confirmación desde el %s)" % source, source)
    started = time.time()
    try:
        result = _ask(text, token, alts, on_sentence)
    except Exception as exc:
        traza.TRACE.add("error", str(exc) or exc.__class__.__name__)
        if own:
            traza.TRACE.finish("", ok=False, times={"cerebro_y_accion": time.time() - started})
        raise
    if own:
        traza.TRACE.finish(result.get("reply", ""), ok=result.get("ok") is not False,
                           confirm=bool(result.get("confirm")), times={"cerebro_y_accion": time.time() - started})
    return result


def _ask(text, token, alts, on_sentence):
    t0 = time.time()
    if token:
        intent = confirmar.take_pending(token)
        if intent:
            traza.TRACE.add("note", "Confirmación de lo pendiente")
            return acciones.run(intent)
        traza.TRACE.add("error", "La confirmación había caducado")
        return {"reply": "Esa confirmación ha caducado. Pídemelo otra vez."}
    if en_pantalla.SCREEN["stop"] and en_pantalla.STOP_SCREEN.match(reglas.clean(text)):
        traza.TRACE.add("note", "Paro la tarea en pantalla")
        en_pantalla.SCREEN["stop"].set()
        return {"reply": "Vale, lo dejo."}
    # Only the whole-answer forms take what is parked: any other order must leave it waiting.
    said_yes = frases.ONLY_YES.match(text)
    intent = confirmar.take_pending() if said_yes or frases.ONLY_NO.match(text) else None
    if intent and said_yes:
        traza.TRACE.add("note", "Confirmación de lo pendiente")
        return acciones.run(intent)
    if intent:
        traza.TRACE.add("note", "Cancelo lo pendiente")
        return {"reply": "Vale, lo dejo."}
    ctx = assistant_context()
    intent = reglas.quick(text[:500], ctx)
    if intent:
        traza.TRACE.add("decision", "reglas: %s" % traza.args_text(intent), who="reglas",
                        seconds=round(time.time() - t0, 1))
        result = acciones.run(intent)
        if app.BRAIN:
            app.BRAIN.note(text[:500], result.get("reply", ""))
        return result
    if app.BRAIN and app.CONFIG.get("claude", True):
        result = app.BRAIN.ask(text[:500], ctx, situation(), [a[:300] for a in alts[:3]], on_sentence=on_sentence)
        if result:
            return result
        traza.TRACE.add("note", "El cerebro no ha contestado; uso las reglas")
    intent = reglas.interpret(text[:500], ctx)
    traza.TRACE.add("decision", "reglas (respaldo): %s" % (traza.args_text(intent) if intent.get("do") else "no entendida"),
                    who="reglas", seconds=round(time.time() - t0, 1))
    if not intent.get("do"):
        return {"reply": intent.get("say") or "No te he entendido.", "ok": False}
    if intent.get("confirm"):
        traza.TRACE.add("note", "Espera tu sí")
        return {"reply": intent["confirm"], "confirm": confirmar.park(intent)}
    return acciones.run(intent)


def is_move(text):
    return bool(reglas.nav(reglas.clean(text)))
