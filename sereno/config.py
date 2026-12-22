"""panel-config.json: defaults, loading and saving, and who may open the panel (allowed IPs, host names)."""
import hashlib
import json
import logging
import os
import secrets
import shutil
import socket
import time

from sereno import app, rutas


CONFIG_VERSION = 5
SESSION_DAYS = 30  # a device logged into the panel stays in for this long, then asks for the PIN again
PIN_ITERATIONS = 150000
PIN_PREFIX = "pbkdf2_sha256"
LOCAL_MODEL = "nemotron-3.5-bolt-e4b-artemis"  # in LM Studio; panel-config.json "local_model" picks another

DEFAULT_ACTIONS = [
    {"id": "prev", "page": "musica", "label": "Anterior", "icon": "⏮", "type": "keys", "value": "media_prev"},
    {"id": "playpause", "page": "musica", "label": "Play / Pausa", "icon": "⏯", "type": "keys", "value": "media_play_pause"},
    {"id": "next", "page": "musica", "label": "Siguiente", "icon": "⏭", "type": "keys", "value": "media_next"},
    {"id": "mute", "page": "musica", "label": "Silenciar", "icon": "🔇", "type": "audio", "value": "mute_toggle"},
    {"id": "mic", "page": "musica", "label": "Micrófono", "icon": "🎙️", "type": "audio", "value": "mic_toggle"},

    {"id": "youtube", "page": "atajos", "label": "YouTube", "icon": "▶️", "type": "open", "value": "https://www.youtube.com"},
    {"id": "spotify", "page": "atajos", "label": "Spotify", "icon": "🎧", "type": "open", "value": "spotify:"},
    {"id": "discord", "page": "atajos", "label": "Discord", "icon": "💬", "type": "open", "value": "discord://"},
    {"id": "browser", "page": "atajos", "label": "Navegador", "icon": "🌐", "type": "open", "value": "https://www.google.com"},
    {"id": "explorer", "page": "atajos", "label": "Archivos", "icon": "📁", "type": "keys", "value": "win+e"},
    {"id": "desktop", "page": "atajos", "label": "Escritorio", "icon": "🖥️", "type": "keys", "value": "win+d"},
    {"id": "alttab", "page": "atajos", "label": "Cambiar ventana", "icon": "🔀", "type": "keys", "value": "alt+tab"},
    {"id": "whatsapp", "page": "atajos", "label": "WhatsApp", "icon": "💬", "type": "open",
     "value": r"shell:AppsFolder\5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"},
    {"id": "t3code", "page": "atajos", "label": "T3 Code", "icon": "⌨️", "type": "open",
     "value": os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\T3 Code (Beta).lnk")},
    {"id": "obs", "page": "atajos", "label": "OBS", "icon": "🎥", "type": "open",
     "value": r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs\OBS Studio.lnk"},
    {"id": "terminal", "page": "atajos", "label": "Terminal", "icon": "🖥️", "type": "open",
     "value": r"shell:AppsFolder\Microsoft.WindowsTerminal_8wekyb3d8bbwe!App"},
    {"id": "taskmgr", "page": "atajos", "label": "Tareas", "icon": "📊", "type": "keys", "value": "ctrl+shift+esc"},

    {"id": "steam", "page": "juego", "label": "Steam", "icon": "🎮", "type": "open", "value": "steam://open/main"},
    {"id": "gamebar", "page": "juego", "label": "Game Bar", "icon": "🟩", "type": "keys", "value": "win+g"},
    {"id": "clip", "page": "juego", "label": "Clip 30 s", "icon": "⏪", "type": "keys", "value": "win+alt+g"},
    {"id": "record", "page": "juego", "label": "Grabar", "icon": "🔴", "type": "keys", "value": "win+alt+r"},
    {"id": "gameshot", "page": "juego", "label": "Captura", "icon": "📸", "type": "keys", "value": "win+alt+printscreen"},
    # Discord's own global keybinds (Ajustes > Atajos de teclado); its voice API needs an approval we don't have.
    {"id": "discordmute", "page": "juego", "label": "Silenciarme en Discord", "icon": "🎙️", "type": "keys",
     "value": "ctrl+shift+m"},
    {"id": "discorddeafen", "page": "juego", "label": "Ensordecer en Discord", "icon": "🎧", "type": "keys",
     "value": "ctrl+shift+d"},

    {"id": "lock", "page": "sistema", "label": "Bloquear", "icon": "🔒", "type": "system", "value": "lock"},
    {"id": "monitoroff", "page": "sistema", "label": "Apagar pantalla", "icon": "🌑", "type": "system", "value": "monitor_off"},
    {"id": "sleep", "page": "sistema", "label": "Suspender", "icon": "🌙", "type": "system", "value": "sleep", "confirm": True},
    {"id": "restart", "page": "sistema", "label": "Reiniciar", "icon": "🔄", "type": "system", "value": "restart", "confirm": True},
    {"id": "shutdown", "page": "sistema", "label": "Apagar", "icon": "⏻", "type": "system", "value": "shutdown", "confirm": True},
    {"id": "cancelshutdown", "page": "sistema", "label": "Cancelar apagado", "icon": "✋", "type": "system", "value": "cancel_shutdown"},
    {"id": "settings", "page": "sistema", "label": "Configuración", "icon": "⚙️", "type": "open", "value": "ms-settings:"},
    {"id": "calc", "page": "sistema", "label": "Calculadora", "icon": "🧮", "type": "run", "value": ["calc.exe"]},
]


def _read_config():
    """The saved config, or {} when there is none. A broken one is kept aside, not overwritten: it has the buttons."""
    if not os.path.exists(rutas.CONFIG):
        return {}
    try:
        # utf-8-sig: Notepad and PowerShell 5.1 save JSON with a BOM.
        with open(rutas.CONFIG, encoding="utf-8-sig") as f:
            cfg = json.load(f)
        if isinstance(cfg, dict):
            return cfg
    except ValueError:
        pass
    shutil.copyfile(rutas.CONFIG, rutas.CONFIG + ".roto")
    logging.warning("%s no se puede leer: copia en %s.roto y arranco con la configuración por defecto",
                    rutas.CONFIG, rutas.CONFIG)
    return {}


def load_config():
    cfg = _read_config()
    changed = False
    defaults = {"port": 8800, "tokens": [], "actions": DEFAULT_ACTIONS}
    for key, value in defaults.items():
        if key not in cfg:
            cfg[key] = value
            changed = True
    if not str(cfg.get("pin") or ""):
        pin = "%06d" % secrets.randbelow(1000000)
        # Shown only now: the file keeps the hash.
        print("  PIN nuevo del panel: %s (apúntalo, en el fichero solo queda cifrado)" % pin)
        cfg["pin"], changed = hash_pin(pin), True
    if cfg.get("version", 1) < 3 or not isinstance(cfg["actions"], list):
        cfg["actions"] = list(DEFAULT_ACTIONS)
        changed = True
    usable = [a for a in cfg["actions"] if isinstance(a, dict) and "id" in a]
    if len(usable) != len(cfg["actions"]):
        cfg["actions"], changed = usable, True
    if cfg.get("version", 1) < 4:
        # Version 4 only adds the Discord buttons: keep the user's own buttons.
        ids = {a["id"] for a in cfg["actions"]}
        cfg["actions"] += [a for a in DEFAULT_ACTIONS
                           if a["id"] in ("discordmute", "discorddeafen") and a["id"] not in ids]
        cfg["version"] = 4
        changed = True
    if cfg.get("version", 1) < 5:
        # Version 5 hashes the PIN: the file no longer carries it in clear text.
        if not str(cfg.get("pin", "")).startswith(PIN_PREFIX + "$"):
            cfg["pin"] = hash_pin(cfg.get("pin", ""))
        cfg["version"] = CONFIG_VERSION
        changed = True
    if changed:
        save_config(cfg)
    return cfg


def save_config(cfg):
    tmp = rutas.CONFIG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, rutas.CONFIG)


def save_keys(cfg, keys):
    """Writes only `keys` of cfg over what the file has now: a hand edit made while the panel runs survives."""
    saved = _read_config()
    if not saved:
        return save_config(cfg)
    for key in keys:
        if key in cfg:
            saved[key] = cfg[key]
        else:
            saved.pop(key, None)
    save_config(saved)


def find_action(action_id):
    with app.CONFIG_LOCK:
        return next((a for a in app.CONFIG["actions"] if a["id"] == action_id), None)


ALLOWED = {"mtime": None, "ips": set()}
BLOCKED_SEEN = set()


def save_live_config():
    """Saves what the running panel changes (call with CONFIG_LOCK held). `server.py --permitir/--quitar` edits the file
    from another process; writing the in-memory list back would undo it, so the file's current list wins."""
    app.CONFIG["allowed_ips"] = sorted(allowed_ips())
    save_keys(app.CONFIG, ("tokens", "voice", "private", "private_mic_was_muted", "allowed_ips"))


def allowed_ips():
    # Re-read on change so "server.py --permitir IP" works without restarting the panel.
    try:
        mtime = os.path.getmtime(rutas.CONFIG)
    except OSError:
        return ALLOWED["ips"]
    if mtime != ALLOWED["mtime"]:
        try:
            with open(rutas.CONFIG, encoding="utf-8-sig") as f:
                ips = json.load(f).get("allowed_ips", [])
            ALLOWED["ips"], ALLOWED["mtime"] = set(ips), mtime
        except (OSError, ValueError):
            pass
    return ALLOWED["ips"]


OWN_IPS = {"ips": set(), "at": 0.0}


def own_ips():
    """This PC's own addresses: a browser here that opens the panel by its LAN address is still this PC.
    Re-read every minute because the router may hand out a new address."""
    if time.time() - OWN_IPS["at"] > 60:
        try:
            OWN_IPS["ips"] = set(socket.gethostbyname_ex(socket.gethostname())[2])
        except OSError:
            pass
        OWN_IPS["at"] = time.time()
    return OWN_IPS["ips"]


def host_allowed(host):
    """The Host header names this PC: localhost, one of its addresses, its computer name, or a name added to
    "hosts" in panel-config.json (for a router DNS name such as "pc.lan")."""
    host = (host or "").strip().lower()
    if host.startswith("["):
        host = host[1:].split("]", 1)[0]
    elif host.count(":") == 1:
        host = host.split(":", 1)[0]
    if not host:
        return True  # HTTP/1.0 clients may omit it; the IP check still applies
    name = socket.gethostname().lower()
    names = {"localhost", "127.0.0.1", "::1", name, name + ".local", name + ".lan", name + ".home"}
    names |= {h.lower() for h in app.CONFIG.get("hosts", [])}
    return host in names or host in own_ips() or host == lan_ip()


def ip_allowed(ip):
    ips = allowed_ips()
    # Closed by default: an emptied list must not open the panel (shutdown, files, Claude) to the whole network.
    return ip in ips or ip in ("127.0.0.1", "::1") or ip in own_ips()


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.168.0.1", 9))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()

def same_secret(a, b):
    """compare_digest raises on non-ASCII str or a PIN stored as a number in the JSON; compare bytes instead."""
    return secrets.compare_digest(str(a).encode("utf-8"), str(b).encode("utf-8"))


def hash_pin(pin, salt=None):
    """The PIN as «pbkdf2_sha256$iterations$salt$hash»: data/ and panel-config.json stay yours in git, but the file no
    longer shows the PIN in clear text."""
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", str(pin).encode("utf-8"), salt, PIN_ITERATIONS)
    return "%s$%d$%s$%s" % (PIN_PREFIX, PIN_ITERATIONS, salt.hex(), digest.hex())


def verify_pin(pin, stored):
    """True when pin matches stored: a pbkdf2 hash, or the plain PIN / number an older config or the tests still hold."""
    stored = str(stored)
    if stored.startswith(PIN_PREFIX + "$"):
        try:
            _, iterations, salt, expected = stored.split("$")
            digest = hashlib.pbkdf2_hmac("sha256", str(pin).encode("utf-8"), bytes.fromhex(salt), int(iterations))
        except (ValueError, TypeError):
            return False
        return secrets.compare_digest(digest.hex(), expected)
    return same_secret(pin, stored)


# ---------------------------------------------------------------- sessions
# Each login adds an entry to CONFIG["tokens"]: {"id": <cookie value>, "at": <when>, "until": <when it stops working>}.
# A bare string in the list is a session without an expiry (older configs and the tests): it still works.

def token_entry(token, now=None):
    now = time.time() if now is None else now
    return {"id": token, "at": int(now), "until": int(now + SESSION_DAYS * 86400)}


def token_id(entry):
    return entry.get("id") if isinstance(entry, dict) else entry


def valid_tokens(tokens, now=None):
    """The cookie values inside a token list that have not expired."""
    now = time.time() if now is None else now
    out = []
    for entry in tokens or []:
        if isinstance(entry, dict):
            if entry.get("id") and (not entry.get("until") or now < entry["until"]):
                out.append(entry["id"])
        elif entry:
            out.append(entry)
    return out


def token_valid(tokens, token, now=None):
    return bool(token) and any(same_secret(token, t) for t in valid_tokens(tokens, now))
