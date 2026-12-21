"""What Sereno tells or notes down: the time and date, the weather, the morning briefing, reminders, the calendar,
Windows notifications and mail."""
import datetime
import threading
import time

from sereno import app, rutas, traza
from sereno.acciones import action, buzon
from sereno.asistente import reglas
from sereno.servicios import agenda, calendario, rutinas, tiempo
from sereno.windows import notificaciones


MONTH_NAMES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
               "noviembre", "diciembre"]


@action("time")
def say_time(intent):
    return "Son las %s." % time.strftime("%H:%M")


@action("date")
def say_date(intent):
    t = time.localtime()
    return "Hoy es %s, %d de %s." % (agenda.DAY_NAMES[t.tm_wday], t.tm_mday, MONTH_NAMES[t.tm_mon - 1])


@action("weather")
def weather(intent):
    return tiempo.forecast(intent.get("city") or app.CONFIG.get("ciudad"), intent.get("day", "hoy"))


@action("briefing")
def briefing(intent):
    return agenda.briefing(app.CONFIG.get("agenda_dir", agenda.WIDGET), app.CONFIG.get("daily_log", agenda.DAILY_LOG),
                           rutas.DATA, mail_note=buzon.mail_note())


@action("remind")
def remind(intent):
    app.REMINDERS.add(intent["seconds"], intent["text"])
    if intent["seconds"] >= 3600:
        at = time.strftime("%H:%M", time.localtime(time.time() + intent["seconds"]))
        return "Vale, te aviso a las %s: %s." % (at, intent["text"])
    return "Vale, te aviso en %s: %s." % (reglas.human_time(intent["seconds"]), intent["text"])


@action("cancel_reminders")
def cancel_reminders(intent):
    return "Recordatorios borrados." if app.REMINDERS.cancel_all() else "No tenías recordatorios."


@action("cancel_reminder")
def cancel_reminder(intent):
    text = (intent.get("text") or "").strip()
    if not text:
        return cancel_reminders(intent)
    gone = app.REMINDERS.cancel(text)
    if not gone:
        return "No tengo ningún recordatorio de %s." % text
    return "Recordatorio borrado: %s." % gone[0]["text"]


@action("snooze_reminder")
def snooze_reminder(intent):
    try:
        seconds = int(intent.get("seconds") or 0)
    except (TypeError, ValueError):
        seconds = 0
    if seconds <= 0:
        return "¿Cuánto lo aplazo? Por ejemplo: aplaza la pizza 10 minutos."
    text = (intent.get("text") or "").strip() or None
    moved = app.REMINDERS.snooze(seconds, text)
    if not moved:
        return ("No tengo ningún recordatorio de %s." % text) if text else "No tienes recordatorios pendientes."
    when = ("en %s" % reglas.human_time(seconds)) if seconds < 3600 else \
        ("a las %s" % time.strftime("%H:%M", time.localtime(moved["due"] / 1000)))
    return "Vale, te aviso de %s %s." % (moved["text"], when)


@action("reminders")
def list_reminders(intent):
    pending = app.REMINDERS.snapshot()["reminders"]
    if not pending:
        return "No tienes recordatorios pendientes."
    return " ".join("%s a las %s." % (r["text"], time.strftime("%H:%M", time.localtime(r["due"] / 1000)))
                    for r in pending)


@action("history")
def history(intent):
    """What was asked recently (trace, also saved in data/ordenes.jsonl)."""
    day = intent.get("day") if intent.get("day") in ("hoy", "ayer") else None
    orders = traza.TRACE.recent(day=day)
    if not orders:
        return "No tengo órdenes guardadas%s." % ({"hoy": " de hoy", "ayer": " de ayer"}.get(day, ""))
    states = {"done": "hecha", "waiting": "esperando tu sí", "failed": "falló", "stopped": "parada",
              "running": "en curso"}
    return "Tus últimas órdenes: %s." % "; ".join(
        "a las %s, «%s», %s" % (time.strftime("%H:%M", time.localtime(o["at"])), o["text"],
                                states.get(o["state"], o["state"]))
        for o in orders)


@action("routine_add")
def add_routine(intent):
    try:
        item = app.ROUTINES.add(intent["time"], intent["text"], intent.get("days"))
    except ValueError as exc:
        return str(exc)
    return intent.get("say") or ("Vale: %s." % rutinas.describe(item))


@action("routines")
def list_routines(intent):
    items = app.ROUTINES.list()
    if not items:
        return "No tienes rutinas programadas."
    text = "Tienes %s." % "; ".join(rutinas.describe(r) for r in items)
    if app.ROUTINES.paused:
        text += " Ahora están en pausa."
    return text


@action("routine_pause")
def pause_routines(intent):
    if app.ROUTINES.pause(intent.get("on", True)):
        return "Rutinas en pausa."
    return "Rutinas reanudadas."


@action("routine_run")
def run_routine_now(intent):
    item = app.ROUTINES.find(intent.get("text") or "")
    if not item:
        return "No encuentro esa rutina."
    threading.Thread(target=app.run_routine, args=(item,), kwargs={"force": True}, daemon=True).start()
    return "Vale, hago la rutina: %s." % rutinas.describe(item)


@action("routine_enable")
def enable_routine(intent):
    item = app.ROUTINES.find(intent.get("text") or "")
    if not item:
        return "No encuentro esa rutina."
    on = bool(intent.get("on", True))
    app.ROUTINES.set_enabled(item["id"], on)
    return ("Rutina activada: %s." if on else "Rutina desactivada: %s.") % rutinas.describe(item)


@action("cancel_routines")
def cancel_routines(intent):
    when, text = intent.get("time"), (intent.get("text") or "").strip()
    if when:
        if app.ROUTINES.remove(when=when):
            return "Rutina de las %s borrada." % when
        return "No tengo ninguna rutina a las %s." % when
    if text:
        item = app.ROUTINES.find(text)
        if not item:
            return "No encuentro esa rutina."
        app.ROUTINES.remove(routine_id=item["id"])
        return "Rutina borrada: %s." % rutinas.describe(item)
    return "Rutinas borradas." if app.ROUTINES.clear() else "No tenías rutinas programadas."


def target_calendar():
    """Where a new event goes: "calendario_destino" in the config ("google" or "icloud"); without it, Google when it
    is linked, else iCloud."""
    chosen = app.CONFIG.get("calendario_destino")
    if chosen == "google" or (chosen != "icloud" and app.GOOGLE_CALENDAR.linked()):
        return app.GOOGLE_CALENDAR
    return app.CALENDAR


@action("event", confirm=True)
def add_event(intent):
    try:
        target_calendar().create(intent["title"], datetime.date.fromisoformat(intent["date"]),
                            datetime.time.fromisoformat(intent["time"]) if intent.get("time") else None)
        return "Apuntado en tu calendario."
    except calendario.CalendarError as exc:
        return str(exc)


@action("notifications")
def notifications(intent):
    return notificaciones.spoken_summary(notificaciones.read())


@action("mail", "applications")
def mail(intent):
    return buzon.mail_say(intent["do"])
