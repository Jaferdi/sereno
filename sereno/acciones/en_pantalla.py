"""Runs the on-screen agent (windows/pantalla.py) in the background, so "para" can stop it."""
import re
import subprocess
import threading
import time

from sereno import app, traza
from sereno.acciones import action, confirmar
from sereno.asistente import nombres
from sereno.windows import archivos, atajos, objetivo, pantalla, teclado, uia, ventanas


SCREEN = {"stop": None}  # threading.Event of the on-screen task running now
SCREEN_LOCK = threading.Lock()
SCREEN_WAIT = 8  # seconds an on-screen task may hold the reply; longer ones are announced when they end
# The whole sentence only: "para la música" during a task is still about the music.
STOP_SCREEN = re.compile(r"^(para|parar|paralo|parala|detente|stop|cancela|cancelalo|dejalo|quieto|basta)"
                         r"(?: ya)?(?: jarvis)?$")


def claim(stop):
    """Checked and set in one locked step: two orders at once used to start two agents on the same screen."""
    with SCREEN_LOCK:
        if SCREEN["stop"]:
            return False
        SCREEN["stop"] = stop
        return True


def release(stop):
    """Only its own event: a task that ends late must not leave a newer one deaf to "para"."""
    with SCREEN_LOCK:
        if SCREEN["stop"] is stop:
            SCREEN["stop"] = None


def reporter(order):
    """pantalla.run's report(): its steps and its end go to the order's trace; .ended says whether the end came."""
    def report(kind, text, **data):
        if kind == "end":
            report.ended = True
            traza.TRACE.end_task(order, data.get("why"), text)
        else:
            traza.TRACE.add("screen", text, order=order, step=kind, **data)
    report.ended = False
    return report


def watch_opened(name, announce, titles=None, sleep=time.sleep, tries=16, order=None):
    """Says so when no window named like `name` shows up within ~8 s: opening is done quietly now, so a page that
    never opened would otherwise go unnoticed. Runs in the background, so it adds no wait when all goes well."""
    titles = titles or (lambda: [w[1] for w in ventanas.list_windows()])
    words = [w for w in ventanas.norm(name).split() if len(w) >= 3] or [ventanas.norm(name)]
    for _ in range(tries):
        found = next((t for t in titles() if any(w in ventanas.norm(t) for w in words)), None)
        if found is not None:
            traza.TRACE.add("note", "Se ha abierto: %s" % found, order=order)
            return
        sleep(0.5)
    msg = "No veo que se haya abierto %s." % name
    traza.TRACE.add("error", msg, order=order)
    with traza.TRACE.bind(order):
        announce(msg)


def screen_task(intent):
    """Runs the on-screen agent; when it stops before a step it cannot undo, parks the rest for the user's yes.
    Returns (spoken reply, confirmation token or None)."""
    app.BRAIN.expect(pantalla.SYSTEM, pantalla.SCHEMA)
    hwnd, name = intent.get("hwnd"), intent.get("name")
    order = traza.TRACE.current()
    if not hwnd or not uia.user32.IsWindow(hwnd):
        name = name or objetivo.app_in_goal(intent["goal"])
        hwnd = objetivo.find_window(name)
        if not hwnd and name:
            # Closed with the X, WhatsApp keeps running in the tray with no window; opening the app brings it back.
            try:
                archivos.open_program(name, nombres.find)
            except (OSError, ValueError, subprocess.SubprocessError):
                site = ventanas.SITES.get(ventanas.norm(name))
                if site:
                    ventanas.open_site(site, again=False)
        # "Abre WhatsApp y escríbele a Paco": the app was launched a moment ago and its window may not be there yet.
        for _ in range(160 if name else 0):
            if hwnd:
                break
            time.sleep(0.05)
            hwnd = objetivo.find_window(name)
    if not hwnd:
        say = "No veo ninguna ventana de %s abierta." % name if name else "Dime en qué programa lo hago."
        traza.TRACE.add("error", say)
        return say, None
    stop, box = threading.Event(), {}
    if not claim(stop):
        say = "Ya estoy con otra cosa en la pantalla. Si quieres que la deje, dime «para»."
        traza.TRACE.add("note", say)
        return say, None
    report = reporter(order)
    traza.TRACE.begin_task(order, "%s: %s%s" % (name or "pantalla", intent["goal"],
                                                 " (sigue tras tu sí)" if intent.get("approved") else ""))
    failure = []

    def work():
        try:
            # While gaming the window stays behind the game: a key press that needs it in front asks first.
            box["out"] = pantalla.run(intent["goal"], app.BRAIN.decide,
                                      uia.UIABackend(hwnd, teclado.type_text, background=app.GAME.on),
                                      history=intent.get("history"), approved=intent.get("approved"), stop=stop.is_set,
                                      site=intent.get("site"), login_ok=intent.get("login_ok", False), report=report,
                                      known=None if intent.get("history") else atajos.known(intent["goal"]))
        except Exception as exc:
            failure.append(exc)
            app.VOICE._log("pantalla: %s" % exc)
            traza.TRACE.add("error", "pantalla: %s" % exc, order=order)
            box["out"] = {"say": "No he podido hacerlo en la pantalla."}
        finally:
            if not report.ended:
                traza.TRACE.end_task(order, "error" if failure else ("risk" if box["out"].get("pending") else "done"),
                                     box["out"]["say"])
            release(stop)

    # A web booking takes minutes; run on the voice thread, it left Jarvis deaf to "para" all that time.
    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    worker.join(SCREEN_WAIT)
    if not worker.is_alive():
        return confirmar.park_screen(intent, hwnd, box["out"])

    def later():
        worker.join()
        if not stop.is_set():
            say, token = confirmar.park_screen(intent, hwnd, box["out"])
            with traza.TRACE.bind(order):
                app.VOICE.announce(say, confirm=token)
    threading.Thread(target=later, daemon=True).start()
    return "Sigo con ello y te aviso cuando acabe. Si quieres que pare, dime «para».", None


@action("screen")
def screen(intent):
    say, token = screen_task(intent)
    return {"say": say, "confirm": token} if token else say
