"""Background watchers: games, Windows notifications and mail."""
import time

from sereno import app, salud
from sereno.acciones import buzon
from sereno.servicios import correo, partida
from sereno.windows import notificaciones


def watch_games():
    while True:
        try:
            name = partida.running_game()
            change = app.GAME.update(name is not None)
            if change == "start" and app.BRAIN.local_model:
                freed = app.BRAIN.free_gpu()
                app.VOICE._log("juego abierto (%s): VRAM liberada (%s); cerebro en Claude" % (
                    name or "pantalla completa", ", ".join(freed) or "nada cargado"))
            elif change == "end":
                app.VOICE._log("juego cerrado: vuelvo al modelo local")
                app.BRAIN.warm()
            with app.STATS.lock:
                stats = dict(app.STATS.gpu or {}, **app.STATS.temps)
            change = app.SESSIONS.update(name or None, stats)
            if change and change[0] == "end" and change[1]:
                app.VOICE._log("partida: " + change[1])
                if app.CONFIG.get("voice", True):
                    app.VOICE.announce(change[1])
            salud.SALUD.ok("games")
        except Exception as exc:
            app.VOICE._log("vigilancia de juegos: %s" % exc)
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
            app.VOICE._log("notificaciones: %s" % exc)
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
            app.VOICE._log("correo: %s" % exc)
            salud.SALUD.fail("mail", correo.ERRORS.get(getattr(exc, "kind", ""), exc))
