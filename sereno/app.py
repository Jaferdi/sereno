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
SPOTIFY = None  # servicios.musica.Spotify
VOICE = None  # voz.puente.Voice
BRAIN = None  # asistente.cerebro.Brain
# Started by main() only: they read the PC all the time.
MEDIA = None  # windows.multimedia.MediaWatcher
STATS = None  # windows.monitor.Stats


def setup(data_dir=None, config=None):
    """Builds the shared state. data_dir/config point data/ and panel-config.json elsewhere (the tests)."""
    global CONFIG, GAME, SESSIONS, MAIL, CALENDAR, GOOGLE_CALENDAR, REMINDERS, SPOTIFY, VOICE, BRAIN
    from sereno import config as configuracion
    from sereno import acciones
    from sereno.acciones import confirmar
    from sereno.asistente import cerebro, ejemplos, llm, memoria
    from sereno.servicios import calendario, calendario_google, correo, musica, partida, recordatorios, uso
    from sereno.voz import puente

    rutas.use(data_dir, config)
    # data/ is git-ignored: a fresh clone run without instalar.bat does not have it, and every store writes there.
    os.makedirs(rutas.DATA, exist_ok=True)
    CONFIG = configuracion.load_config()
    uso.load()
    GAME = partida.GameMode()
    SESSIONS = partida.Sessions(rutas.data("partidas.json"))
    MAIL = correo.Mailbox(rutas.DATA)
    CALENDAR = calendario.Calendar(rutas.data("icloud.json"), rutas.data("icloud-cache.json"))
    GOOGLE_CALENDAR = calendario_google.GoogleCalendar(
        rutas.data("google.json"), "http://127.0.0.1:%d/google/callback" % CONFIG.get("port", 8800),
        calendar=CONFIG.get("google_calendario", "primary"))
    REMINDERS = recordatorios.Reminders(on_fire=puente.ring_alarm, path=rutas.data("recordatorios.json"))
    VOICE = puente.Voice()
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
    if len(argv) == 2 and argv[0] in ("--permitir", "--quitar"):
        return allow_device(argv[0], argv[1])
    from sereno import vigilantes
    from sereno.panel import servidor
    from sereno.windows import monitor, multimedia

    MEDIA = multimedia.MediaWatcher()
    STATS = monitor.Stats()
    VOICE.start()
    for watcher in (vigilantes.watch_games, vigilantes.watch_notifications, vigilantes.watch_mail):
        threading.Thread(target=watcher, daemon=True).start()
    servidor.serve(int(CONFIG["port"]))
