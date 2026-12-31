"""Composition root: the one place that builds Sereno's shared state and starts it.

Importing any module of the package has no side effects. setup() reads the config and builds the objects the
rest of the code reaches through this module (app.CONFIG, app.VOICE, app.BRAIN...); main() also starts the threads,
the microphone and the web server. The tests call setup() with a temporary data folder and never call main().
"""
import os
import sys
import threading

from sereno import rutas


# Built by setup(); None until then.
CONFIG = None
CONFIG_LOCK = threading.Lock()
GAME = None  # servicios.partida.GameMode: a game is running (the local model and the keyboard stay out of its way)
SESSIONS = None  # servicios.partida.Sessions: what happened in each game, for the summary at the end
MAIL = None  # servicios.correo.Mailbox
CALENDAR = None  # servicios.calendario.Calendar (iCloud)
GOOGLE_CALENDAR = None  # servicios.calendario_google.GoogleCalendar
REMINDERS = None  # servicios.recordatorios.Reminders
ROUTINES = None  # servicios.rutinas.Routines: orders that repeat every day (or some days) at a fixed time
SPOTIFY = None  # servicios.musica.Spotify
VOICE = None  # voz.puente.Voice
BRAIN = None  # asistente.cerebro.Brain
# Started by main() only: they read the PC all the time.
MEDIA = None  # windows.multimedia.MediaWatcher
STATS = None  # windows.monitor.Stats


def setup(data_dir=None, config=None):
    """Builds the shared state. data_dir/config point data/ and panel-config.json elsewhere (the tests)."""
    global CONFIG, GAME, SESSIONS, MAIL, CALENDAR, GOOGLE_CALENDAR, REMINDERS, ROUTINES, SPOTIFY, VOICE, BRAIN
    from sereno import config as configuracion
    from sereno import acciones, salud, secretos, traza
    from sereno.acciones import confirmar
    from sereno.asistente import cerebro, ejemplos, llm, memoria
    from sereno.servicios import calendario, calendario_google, correo, musica, partida, recordatorios, rutinas, uso
    from sereno.voz import puente

    rutas.use(data_dir, config)
    # data/ is git-ignored: a fresh clone run without instalar.bat does not have it, and every store writes there.
    os.makedirs(rutas.DATA, exist_ok=True)
    CONFIG = configuracion.load_config()
    # Credentials written by hand (or by an older version) become DPAPI-protected on first start.
    for name, fields in (("correo.json", ("clave_app",)), ("icloud.json", ("clave_app",)),
                         ("google.json", ("client_secret", "refresh_token", "access_token")),
                         ("spotify.json", ("refresh_token",))):
        secretos.migrate(rutas.data(name), fields)
    uso.load()
    GAME = partida.GameMode()
    SESSIONS = partida.Sessions(rutas.data("partidas.json"))
    MAIL = correo.Mailbox(rutas.DATA)
    CALENDAR = calendario.Calendar(rutas.data("icloud.json"), rutas.data("icloud-cache.json"))
    GOOGLE_CALENDAR = calendario_google.GoogleCalendar(
        rutas.data("google.json"), "http://127.0.0.1:%d/google/callback" % CONFIG.get("port", 8800),
        calendar=CONFIG.get("google_calendario", "primary"))
    REMINDERS = recordatorios.Reminders(on_fire=puente.ring_alarm, path=rutas.data("recordatorios.json"))
    ROUTINES = rutinas.Routines(on_fire=run_routine, path=rutas.data("rutinas.json"))
    VOICE = puente.Voice()
    traza.TRACE.configure(rutas.data("ordenes.jsonl"))
    salud.SALUD = salud.Health(notify=announce_health)
    BRAIN = cerebro.Brain(CONFIG.get("claude_model", "claude-haiku-5-5"), acciones.run,
                          confirmar.park_intent, confirmar.confirm_pending, VOICE._log, rutas.data("claude-cwd"),
                          memory=memoria.Memory(rutas.data("memoria.db"), embed=llm.Embedder(
                              model=CONFIG.get("embedding_model", llm.EMBEDDING_MODEL),
                              ready=lambda: CONFIG.get("memoria_por_significado", True) and not GAME.on)),
                          local_model=CONFIG.get("local_model", configuracion.LOCAL_MODEL),
                          use_local=lambda: not GAME.on, prestart_always=CONFIG.get("claude_prearranque", True),
                          examples=ejemplos.Examples(llm.Embedder(
                              model=CONFIG.get("embedding_model", llm.EMBEDDING_MODEL), ready=lambda: not GAME.on)))
    SPOTIFY = musica.Spotify(rutas.data("spotify.json"),
                             "http://127.0.0.1:%d/spotify/callback" % CONFIG.get("port", 8800),
                             prefer_pc=lambda: CONFIG.get("spotify_pc", True), can_open=lambda: not GAME.on)


def announce_health(source, text):
    """SALUD's hook: a repeated failure of a background service is said once, if the voice is welcome right now."""
    if VOICE and CONFIG.get("voice", True) and not CONFIG.get("private") and not GAME.on:
        VOICE.announce(text)


def run_routine(item, force=False):
    """ROUTINES' hook: runs the routine's order through the same path as a spoken one and says the reply.
    force: the user asked for it right now («haz la rutina del briefing»), so private mode or the voice being off
    does not skip it."""
    if not force and (CONFIG.get("private") or not CONFIG.get("voice", True) or GAME.on):
        return
    from sereno.asistente import ordenes
    result = ordenes.ask(item["text"], source="routine")
    if result.get("reply"):
        VOICE.announce(result["reply"], confirm=result.get("confirm"))


def allow_device(flag, ip):
    """`--permitir IP` / `--quitar IP`: edits the allowed devices in panel-config.json (also while the panel runs)."""
    from sereno import config as configuracion
    with CONFIG_LOCK:
        ips = list(CONFIG.get("allowed_ips", []))
        if flag == "--permitir" and ip not in ips:
            ips.append(ip)
        if flag == "--quitar" and ip in ips:
            ips.remove(ip)
        CONFIG["allowed_ips"] = ips
        configuracion.save_config(CONFIG)
    print("Dispositivos autorizados: %s" % (", ".join(ips) or "ninguno (solo este PC)"))


def main(argv=None):
    global MEDIA, STATS
    argv = sys.argv[1:] if argv is None else argv
    setup()
    if argv and argv[0] in ("--permitir", "--quitar"):
        if len(argv) != 2:
            print("Uso: server.py --permitir IP   |   server.py --quitar IP")
            return
        return allow_device(argv[0], argv[1])
    from sereno import instancia, vigilantes
    from sereno.panel import servidor
    from sereno.windows import archivos, monitor, multimedia

    # Two panels for the same config would fight over the microphone, data/ and the port: the second one steps back.
    if not instancia.acquire(rutas.CONFIG):
        print("Ya hay un panel de Sereno abierto con esta configuración.")
        print("  Si quieres otro a la vez, arranca con otra SERENO_CONFIG o cierra el que está en marcha.")
        return
    MEDIA = multimedia.MediaWatcher()
    STATS = monitor.Stats()
    threading.Thread(target=archivos.programs, daemon=True).start()  # 0.7 s that the first order would wait
    VOICE.start()
    ROUTINES.start()
    for watcher in vigilantes.WATCHERS:
        threading.Thread(target=vigilantes.supervised, args=(watcher,), daemon=True).start()
    servidor.serve(int(CONFIG["port"]))
