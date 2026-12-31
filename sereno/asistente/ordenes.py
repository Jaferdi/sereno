"""From an order to a reply: rules first, then the brain, then the rules' best guess."""
import time

from sereno import acciones, app, traza
from sereno.acciones import confirmar, en_pantalla
from sereno.asistente import cerebro, frases, reglas
from sereno.servicios import juegos
from sereno.windows import archivos, audio, objetivo, ventanas


def assistant_context():
    with app.CONFIG_LOCK:
        actions = [{"id": a["id"], "label": a["label"]} for a in app.CONFIG["actions"]]
    ctx = {"actions": actions, "games": juegos.steam_games(), "apps": [], "devices": [], "reading": False}
    try:
        ctx["apps"] = audio.audio_apps()
        ctx["devices"] = audio.output_devices()
        ctx["reading"] = ventanas.front_is_reading()
        ctx["programs"] = archivos.programs()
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
    finally:
        acciones.forget_ahead()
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
        # What opens is seen: a chime and no words, as when the model opens it.
        return dict(result, reply="", quiet=True) if intent.get("quiet") else result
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


def _harmless(intent, text):
    """Whether it can be done before knowing that the order ends there: nothing lost and nothing slow to take back. A
    program, only by its whole name: "ábreme el editor… de vídeo", cut there, is the Registry Editor. A site, only if
    what may follow is done in it: "abre YouTube… y pon gatos" would leave two tabs. Not the window in front either:
    "minimiza la ventana… de Discord"."""
    do = intent["do"]
    if do == "files":
        return intent["op"] == "abrir_programa" and reglas.norm(intent["nombre"]) in reglas.norm(text)
    if do == "window":
        return intent["action"] == "minimizar_todo" or intent["action"] != "cerrar" and bool(intent.get("name"))
    return do in ("volume", "mute", "app", "media", "device") or \
        do == "action" and intent["id"] in ("next", "prev") or do == "web" and intent["site"] in ventanas.CHATS


def think_ahead(text, act=False):
    """What the voice has heard, while the pause that closes the order is still waited out. If the rules leave it to the
    model, the model starts now. act: the order is for Jarvis for sure; what the rules know and does no harm is done now,
    0.3 s sooner, and if there was more to say only the rest is left (acciones.run_ahead)."""
    text = text[:500]
    if frases.ONLY_YES.match(text) or frases.ONLY_NO.match(text):
        return
    ctx = assistant_context()
    intent = reglas.quick(text, ctx)
    if not intent:
        app.BRAIN.think_ahead(text, ctx, situation())
    elif act and _harmless(intent, text):
        field, now = {"volume": ("level", "volume"), "mute": ("on", "muted")}.get(intent["do"], (None, None))
        before = app.STATS.audio.get(now) if now else None
        acciones.run_ahead(intent, undo=None if before is None else {"do": intent["do"], field: before})


def is_move(text):
    return bool(reglas.nav(reglas.clean(text)))
