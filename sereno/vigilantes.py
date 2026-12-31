"""Background watchers: games, Windows notifications, mail and LM Studio."""
import time
import traceback

from sereno import app, salud
from sereno.acciones import buzon
from sereno.asistente import llm, ordenes
from sereno.servicios import correo, partida
from sereno.windows import notificaciones


def _detail(exc):
    """One log line with the exception and the last frames of its traceback: str(exc) alone is often not enough."""
    frames = traceback.format_exc(limit=2).strip().splitlines()
    tail = frames[-2].strip() if len(frames) >= 2 else exc.__class__.__name__
    return "%s (%s)" % (exc or exc.__class__.__name__, tail)


def supervised(watcher, delay=5):
    """Runs a watcher in a loop: if it ever comes out (a bug outside its own try, a broken driver...), the fall is
    logged and recorded in salud and it is started again after a pause, instead of the thread dying in silence."""
    name = getattr(watcher, "__name__", "vigilante")
    while True:
        try:
            watcher()
        except Exception as exc:
            app.VOICE._log("%s ha dejado de vigilar: %s" % (name, _detail(exc)))
            salud.SALUD.fail(name.replace("watch_", ""), str(exc))
            time.sleep(delay)


def watch_games():
    pending = False
    while True:
        try:
            name = partida.running_game()
            change = app.GAME.update(name is not None)
            if change == "start":
                pending = bool(app.BRAIN.local_model)
            elif change == "end":
                pending = False
                app.VOICE._log("juego cerrado: vuelvo al modelo local")
                app.BRAIN.warm()
            if pending:
                # Retried on the next polls: "start" comes only once and the game needs that VRAM.
                try:
                    freed = app.BRAIN.free_gpu()
                    pending = False
                    app.VOICE._log("juego abierto (%s): VRAM liberada (%s); cerebro en Claude" % (
                        name or "pantalla completa", ", ".join(freed) or "nada cargado"))
                except Exception as exc:
                    app.VOICE._log("no he podido liberar la VRAM: %s" % _detail(exc))
            with app.STATS.lock:
                stats = dict(app.STATS.gpu or {}, **app.STATS.temps)
            change = app.SESSIONS.update(name or None, stats)
            if change and change[0] == "end" and change[1]:
                app.VOICE._log("partida: " + change[1])
                if app.CONFIG.get("voice", True):
                    app.VOICE.announce(change[1])
            salud.SALUD.ok("games")
        except Exception as exc:
            app.VOICE._log("vigilancia de juegos: %s" % _detail(exc))
            salud.SALUD.fail("games", exc)
        time.sleep(10)


def watch_notifications():
    """Says who wrote when a message arrives (WhatsApp, Telegram...). Quiet during a game, in private mode, with the
    voice off, or with "avisar_notificaciones": false."""
    seen = time.time()
    while True:
        time.sleep(15)
        try:
            new = notificaciones.read(since=seen)
            if new:
                seen = max(n["at"] for n in new)
            quiet = app.GAME.on or app.CONFIG.get("private") or not app.CONFIG.get("voice", True) or \
                not app.CONFIG.get("avisar_notificaciones", True)
            line = None if quiet else notificaciones.heads_up(new)
            if line:
                app.VOICE._log("notificación: " + line)
                app.VOICE.announce(line)
            salud.SALUD.ok("notifications")
        except Exception as exc:
            app.VOICE._log("notificaciones: %s" % _detail(exc))
            salud.SALUD.fail("notifications", exc)
            time.sleep(60)


def watch_mail():
    """Refreshes Gmail every 5 minutes and says who wrote when something important arrives (a reply to an
    application, a recruiter, an appointment, a security alert). During a game it waits and tells at the end; silent
    in private mode, with the voice off or with "avisar_correo": false. The first cycle only marks what is there."""
    held, next_fetch = [], 0.0
    while True:
        time.sleep(15)
        try:
            new = []
            if time.time() >= next_fetch:
                next_fetch = time.time() + 300
                new = buzon.mail_refresh() or []
                salud.SALUD.ok("mail")
            if app.CONFIG.get("private") or not app.CONFIG.get("voice", True) or not app.CONFIG.get("avisar_correo", True):
                held.clear()
                continue
            if app.GAME.on:
                held += new
                continue
            if held:
                line, held = correo.catch_up(held + new, app.MAIL.analyses_for(held + new)), []
            elif new:
                analyses = app.MAIL.analyses_for(new)
                line = " ".join(correo.heads_up(m, analyses[m["id"]]) for m in new[:3])
            else:
                continue
            app.VOICE._log("correo: " + line)
            app.VOICE.announce(line)
        except Exception as exc:
            app.VOICE._log("correo: %s" % _detail(exc))
            salud.SALUD.fail("mail", correo.ERRORS.get(getattr(exc, "kind", ""), exc))


def watch_model():
    """Keeps the local model ready to answer: with LM Studio's server closed Claude answers everything, and late (14 s
    an order against 3 s, 22-12), and with the model out of memory the order that needs it waits 7 s for it. Not during
    a game, when the local model is not used and LM Studio would only take memory."""
    while True:
        wait = 30
        try:
            if app.BRAIN.local_model and app.CONFIG.get("claude", True) and not app.GAME.on:
                if not llm.server_open(app.BRAIN.llm):
                    llm.start_server(app.BRAIN.llm)
                    app.VOICE._log("modelo local: he abierto el servidor de LM Studio")
                app.BRAIN.get_ready(ordenes.assistant_context)
                salud.SALUD.ok("model")
        except Exception as exc:
            app.VOICE._log("modelo local: %s" % _detail(exc))
            salud.SALUD.fail("model", exc)
            wait = 300
        time.sleep(wait)


WATCHERS = (watch_games, watch_notifications, watch_mail, watch_model)
