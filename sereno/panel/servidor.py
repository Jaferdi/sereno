"""The panel's web server: the page, its API (PIN login, cookie) and linking Spotify."""
import html
import json
import os
import re
import secrets
import socket
import ssl
import sys
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from sereno import ajustes, app, config, diagnostico, rutas, salud, traza
from sereno.acciones import botones
from sereno.asistente import ordenes
from sereno.servicios import juegos, uso
from sereno.windows import audio, multimedia


# PIN attempts counted per device: a tablet left trying PINs must not lock the owner out of the panel for a minute.
FAILED = {}  # ip -> {"count", "until"}
LOGIN_LOCK = threading.Lock()
# One-time value the Spotify page embeds in its form: a GET from another website cannot read it, so it cannot
# swap the linked Client ID (which would unlink Spotify) by loading /spotify?client_id=... in an <img>.
SPOTIFY_FORM = {"nonce": secrets.token_urlsafe(16)}
GOOGLE_FORM = {"nonce": secrets.token_urlsafe(16)}  # the same protection for the Google Calendar link
# For the MCP server: the PIN is stored hashed, so it cannot log in with it. The panel leaves this token in data/ and
# only takes it from this PC.
LOCAL_TOKEN = secrets.token_urlsafe(32)
MIME = {".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".png": "image/png", ".json": "application/json",
        ".svg": "image/svg+xml"}


SPOTIFY_PAGE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Jarvis y Spotify</title><style>body{font:16px system-ui;max-width:640px;margin:2em auto;padding:0 16px;
background:#111;color:#eee}input{width:100%%;padding:.5em;font:inherit}button{margin-top:.6em;padding:.5em 1.2em;
font:inherit}code{background:#222;padding:2px 4px}b{color:#1db954}</style>
<h1>Jarvis y Spotify</h1><p>Estado: <b>%(status)s</b></p><p>%(msg)s</p>
<ol><li>Entra en <a href="https://developer.spotify.com/dashboard" style="color:#1db954">developer.spotify.com/dashboard</a>
y pulsa <i>Create app</i>.</li><li>Nombre: Jarvis. Redirect URI: <code>%(redirect)s</code>. Marca <i>Web API</i>.</li>
<li>Copia el <i>Client ID</i> de la app, pégalo aquí y acepta en Spotify.</li></ol>
<form><input name="client_id" placeholder="Client ID" autocomplete="off"><input type="hidden" name="n"
value="%(nonce)s"><button>Conectar</button></form>"""

GOOGLE_PAGE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Jarvis y Google Calendar</title><style>body{font:16px system-ui;max-width:640px;margin:2em auto;padding:0 16px;
background:#111;color:#eee}input{width:100%%;padding:.5em;font:inherit;margin-top:.4em}button{margin-top:.6em;
padding:.5em 1.2em;font:inherit}code{background:#222;padding:2px 4px}b{color:#8ab4f8}a{color:#8ab4f8}</style>
<h1>Jarvis y Google Calendar</h1><p>Estado: <b>%(status)s</b></p><p>%(msg)s</p>
<ol><li>En <a href="https://console.cloud.google.com/apis/library/calendar-json.googleapis.com">Google Cloud</a>
crea un proyecto y activa la API de Google Calendar.</li>
<li>En <i>Google Auth Platform &gt; Clientes</i> crea un cliente OAuth de tipo <i>App de escritorio</i>. En
<i>Público</i>, añádete como usuario de prueba.</li>
<li>Copia aquí su ID de cliente y su secreto y acepta en Google. Jarvis volverá a <code>%(redirect)s</code>.</li></ol>
<form><input name="client_id" placeholder="ID de cliente (….apps.googleusercontent.com)" autocomplete="off">
<input name="client_secret" placeholder="Secreto del cliente" autocomplete="off"><input type="hidden" name="n"
value="%(nonce)s"><button>Conectar</button></form>
<p>Solo pide permiso para crear eventos (<code>calendar.events</code>) y siempre te pregunta antes de apuntar uno.</p>"""




class Handler(BaseHTTPRequestHandler):
    server_version = "PanelEscritorio/2.0"
    # Socket timeout: a client that connects and stalls (or sends a short body) no longer pins a thread forever.
    timeout = 30

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        headers = headers or {}
        if "Cache-Control" not in headers:
            self.send_header("Cache-Control", "no-store")
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _token(self):
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        return cookie["pt"].value if "pt" in cookie else None

    def _authed(self):
        token = self._token()
        if token and self.client_address[0] in ("127.0.0.1", "::1") and config.same_secret(token, LOCAL_TOKEN):
            return True
        with app.CONFIG_LOCK:
            return config.token_valid(app.CONFIG["tokens"], token)

    def _cookie(self, token, max_age):
        """The session cookie. Secure too when the panel is served over TLS (tls_cert/tls_key in the config)."""
        secure = "; Secure" if getattr(self.server, "tls", False) else ""
        return "pt=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Strict%s" % (token, max_age, secure)

    def _form(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        # A negative length used to mean "read until the client hangs up", which never came.
        length = max(0, min(length, 65536))
        body = self.rfile.read(length).decode("utf-8", "replace") if length else ""
        return {k: v[0] for k, v in parse_qs(body).items()}

    def _blocked(self):
        ip = self.client_address[0]
        if not config.host_allowed(self.headers.get("Host", "")):
            # DNS rebinding: a page on evil.example that re-points its name at this PC would be same-origin with the
            # panel. Its requests still say "Host: evil.example", so only this PC's own names and addresses pass.
            self._send(421, "Nombre de host no reconocido.".encode("utf-8"), "text/plain; charset=utf-8")
            return True
        if config.ip_allowed(ip):
            return False
        if ip not in config.BLOCKED_SEEN:
            config.BLOCKED_SEEN.add(ip)
            print("  Bloqueado: %s intentó entrar. Para autorizarlo: python server.py --permitir %s" % (ip, ip))
            if sys.stdout:
                sys.stdout.flush()
        self._send(403, "Este dispositivo no está autorizado para usar el panel.".encode("utf-8"), "text/plain; charset=utf-8")
        return True

    def do_GET(self):
        if self._blocked():
            return
        path, _, query = self.path.partition("?")
        params = {k: v[0] for k, v in parse_qs(query).items()}
        if path == "/google" or path.startswith("/google/"):
            return self._google(path, params)
        if path == "/spotify" or path.startswith("/spotify/"):
            return self._spotify(path, params)
        if path == "/api/state":
            if not self._authed():
                return self._send(401, {"error": "login"})
            return self._send(200, dict(app.STATS.snapshot(), salud=salud.SALUD.snapshot()))
        if path == "/api/settings":
            if not self._authed():
                return self._send(401, {"error": "login"})
            return self._send(200, ajustes.snapshot())
        if path == "/api/actions":
            if not self._authed():
                return self._send(401, {"error": "login"})
            with app.CONFIG_LOCK:
                public = [{k: a.get(k) for k in ("id", "page", "label", "icon", "confirm", "type", "value")}
                          for a in app.CONFIG["actions"]]
            with uso.USAGE_LOCK:
                for a in public:
                    a["uses"] = uso.USAGE.get(a["id"], 0)
                    if a["type"] not in ("audio",):
                        a["value"] = None
            return self._send(200, public)
        if path == "/api/traza":
            if not self._authed():
                return self._send(401, {"error": "login"})
            since = params.get("since", "")
            return self._send(200, traza.TRACE.snapshot(int(since) if since.isdecimal() else 0))
        if path == "/api/diag":
            if not self._authed():
                return self._send(401, {"error": "login"})
            return self._send(200, diagnostico.build(), "application/zip",
                              headers={"Content-Disposition": 'attachment; filename="sereno-diagnostico.zip"'})
        if path == "/api/tts":
            if not self._authed():
                return self._send(401, {"error": "login"})
            cid = params.get("id", "")
            with app.VOICE.lock:
                clip = app.VOICE.clips.get(int(cid)) if cid.isdecimal() else None
            if clip is None:
                return self._send(404, {"error": "sin audio"})
            # Safari asks for media in byte ranges and won't play a file served without them.
            m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", ""))
            if m and (m.group(1) or m.group(2)):
                if not m.group(1):  # "bytes=-500": the last 500 bytes
                    start, end = max(0, len(clip) - int(m.group(2))), len(clip) - 1
                else:
                    start = int(m.group(1))
                    end = min(int(m.group(2)) if m.group(2) else len(clip) - 1, len(clip) - 1)
                if start >= len(clip) or start > end:
                    return self._send(416, b"", "audio/wav", headers={"Content-Range": "bytes */%d" % len(clip)})
                return self._send(206, clip[start:end + 1], "audio/wav", headers={
                    "Content-Range": "bytes %d-%d/%d" % (start, end, len(clip)), "Accept-Ranges": "bytes"})
            return self._send(200, clip, "audio/wav", headers={"Accept-Ranges": "bytes"})
        if path in ("/api/audio", "/api/games", "/api/steamcover") and not self._authed():
            return self._send(401, {"error": "login"})
        if path == "/api/audio":
            try:
                return self._send(200, {"devices": audio.output_devices(), "apps": audio.audio_apps()})
            except Exception as exc:
                return self._send(500, {"error": str(exc)})
        if path == "/api/games":
            installed = juegos.steam_games()
            with uso.USAGE_LOCK:
                games = [{"appid": g["appid"], "name": g["name"], "cover": bool(g["cover"]),
                          "uses": uso.USAGE.get("game:" + g["appid"], 0)} for g in installed]
            return self._send(200, games)
        if path == "/api/steamcover":
            game = next((g for g in juegos.steam_games() if g["appid"] == params.get("id")), None)
            if not game or not game["cover"]:
                return self._send(404, {"error": "sin portada"})
            try:
                with open(game["cover"], "rb") as f:
                    img = f.read()
            except OSError:
                return self._send(404, {"error": "sin portada"})
            # Covers never change for an app id, so let Safari keep them.
            return self._send(200, img, "image/jpeg", headers={"Cache-Control": "private, max-age=604800"})
        if path == "/api/cover":
            if not self._authed():
                return self._send(401, {"error": "login"})
            try:
                with open(multimedia.cover_path(), "rb") as f:
                    img = f.read()
            except OSError:
                return self._send(404, {"error": "sin portada"})
            ctype = "image/png" if img[:4] == b"\x89PNG" else "image/jpeg"
            return self._send(200, img, ctype)
        if path == "/":
            path = "/index.html"
        full = os.path.normpath(os.path.join(rutas.WEB, path.lstrip("/")))
        if not full.startswith(rutas.WEB + os.sep) or not os.path.isfile(full):
            return self._send(404, {"error": "no encontrado"})
        with open(full, "rb") as f:
            self._send(200, f.read(), MIME.get(os.path.splitext(full)[1], "application/octet-stream"))

    def _spotify(self, path, params):
        # Linking hands Jarvis your Spotify account, so only this PC's own browser may do it.
        if self.client_address[0] not in ("127.0.0.1", "::1"):
            return self._send(403, "Conecta Spotify desde el navegador del PC.".encode("utf-8"), "text/plain; charset=utf-8")
        msg = ""
        try:
            if path == "/spotify/callback":
                if params.get("error"):
                    raise ValueError("Spotify no ha dado permiso (%s)." % params["error"])
                app.SPOTIFY.finish_login(params.get("code", ""), params.get("state"))
                msg = "Listo: Spotify conectado. Ya puedes decir \"Jarvis, ponme...\". Puedes cerrar esta pestaña."
            elif params.get("client_id"):
                if not config.same_secret(params.get("n", ""), SPOTIFY_FORM["nonce"]):
                    raise ValueError("Pega el Client ID en el formulario de esta página.")
                SPOTIFY_FORM["nonce"] = secrets.token_urlsafe(16)
                return self._send(302, b"", headers={"Location": app.SPOTIFY.login_url(params["client_id"])})
        except (ValueError, OSError, KeyError, TypeError) as exc:
            msg = str(exc)
        status = "Conectado." if app.SPOTIFY.linked() else "Sin conectar."
        # msg can carry the callback's ?error=..., i.e. text from whoever built the URL: escape it.
        page = SPOTIFY_PAGE % {"status": html.escape(status), "msg": html.escape(msg),
                               "redirect": html.escape(app.SPOTIFY.redirect_uri), "nonce": SPOTIFY_FORM["nonce"]}
        return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")

    def _google(self, path, params):
        """Links Google Calendar (calendario_google.py); like Spotify, only from this PC's own browser."""
        if self.client_address[0] not in ("127.0.0.1", "::1"):
            return self._send(403, "Conecta Google Calendar desde el navegador del PC.".encode("utf-8"),
                              "text/plain; charset=utf-8")
        msg = ""
        try:
            if path == "/google/callback":
                if params.get("error"):
                    raise ValueError("Google no ha dado permiso (%s)." % params["error"])
                app.GOOGLE_CALENDAR.finish_login(params.get("code", ""), params.get("state"))
                msg = "Listo: Google Calendar conectado. Ya puedes decir \"Jarvis, apúntame...\". Puedes cerrar esta pestaña."
            elif params.get("client_id"):
                if not config.same_secret(params.get("n", ""), GOOGLE_FORM["nonce"]):
                    raise ValueError("Pega los datos en el formulario de esta página.")
                GOOGLE_FORM["nonce"] = secrets.token_urlsafe(16)
                url = app.GOOGLE_CALENDAR.login_url(params["client_id"], params.get("client_secret", ""))
                return self._send(302, b"", headers={"Location": url})
        except (ValueError, OSError, KeyError, TypeError) as exc:
            msg = str(exc)
        status = "Conectado." if app.GOOGLE_CALENDAR.linked() else "Sin conectar."
        page = GOOGLE_PAGE % {"status": html.escape(status), "msg": html.escape(msg),
                              "redirect": html.escape(app.GOOGLE_CALENDAR.redirect_uri), "nonce": GOOGLE_FORM["nonce"]}
        return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")

    def do_POST(self):
        if self._blocked():
            return
        path = self.path.split("?", 1)[0]
        # A custom header forces a CORS preflight, which this server never answers, so other websites cannot trigger actions.
        if self.headers.get("X-Panel") != "1":
            return self._send(403, {"error": "prohibido"})
        if path == "/api/login":
            # Body first, then check-and-count in one locked step: checking the lockout before a slow body arrived
            # let many parallel attempts all pass the check before any failure was counted.
            pin = self._form().get("pin", "").strip()
            ip = self.client_address[0]
            with LOGIN_LOCK:
                now = time.time()
                fail = FAILED.get(ip) or {"count": 0, "until": 0.0}
                if now < fail["until"]:
                    return self._send(429, {"error": "Demasiados intentos. Espera un minuto."})
                if not config.verify_pin(pin, app.CONFIG["pin"]):
                    fail["count"] += 1
                    if fail["count"] >= 5:
                        fail["count"], fail["until"] = 0, now + 60
                    FAILED[ip] = fail
                    if len(FAILED) > 50:  # forget old devices that are not blocked
                        for other in [k for k, v in FAILED.items() if k != ip and now >= v["until"]]:
                            FAILED.pop(other, None)
                    return self._send(401, {"error": "PIN incorrecto"})
                FAILED.pop(ip, None)
            token = secrets.token_urlsafe(32)
            with app.CONFIG_LOCK:
                # Drop sessions that already expired, then keep the last 20.
                now_t = time.time()
                alive = [t for t in app.CONFIG["tokens"] if not isinstance(t, dict) or not t.get("until") or now_t < t["until"]]
                app.CONFIG["tokens"] = (alive + [config.token_entry(token)])[-20:]
                # Keep devices authorised from the command line while the panel was running.
                config.save_live_config()
            cookie = self._cookie(token, max_age=config.SESSION_DAYS * 86400)
            return self._send(200, {"ok": True}, headers={"Set-Cookie": cookie})
        if path == "/api/logout":
            if not self._authed():
                return self._send(401, {"error": "login"})
            token = self._token()
            all_devices = self._form().get("all") == "1"
            with app.CONFIG_LOCK:
                app.CONFIG["tokens"] = [] if all_devices else \
                    [t for t in app.CONFIG["tokens"] if not config.same_secret(token or "", config.token_id(t) or "")]
                config.save_live_config()
            return self._send(200, {"ok": True}, headers={"Set-Cookie": self._cookie("", max_age=0)})
        if not self._authed():
            return self._send(401, {"error": "login"})
        if path == "/api/settings":
            try:
                changed = ajustes.apply(self._form(), token=self._token())
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})
            return self._send(200, {"ok": True, "changed": changed, "settings": ajustes.snapshot()})
        if path == "/api/action":
            action_id = self._form().get("id", "")
            with app.CONFIG_LOCK:
                action = next((a for a in app.CONFIG["actions"] if a["id"] == action_id), None)
            if not action:
                return self._send(404, {"error": "Acción no encontrada"})
            try:
                botones.run_action(action)
            except Exception as exc:
                return self._send(500, {"error": str(exc)})
            uso.count_use(action["id"])
            return self._send(200, {"ok": True})
        if path in ("/api/device", "/api/appvol", "/api/game", "/api/ask"):
            form = self._form()
            try:
                if path == "/api/device":
                    audio.set_output_device(form.get("id", ""))
                    app.STATS.refresh_audio()
                elif path == "/api/appvol":
                    level = float(form["level"]) if "level" in form else None
                    mute = form["mute"] == "1" if "mute" in form else None
                    audio.set_app_volume(form.get("app", ""), level=level, mute=mute)
                elif path == "/api/game":
                    juegos.launch_game(form.get("appid", ""))
                    uso.count_use("game:" + form.get("appid", ""))
                else:
                    result = ordenes.ask(form.get("text", ""), form.get("token", ""))
                    return self._send(200, dict(result, **app.VOICE.clip(result.get("reply", ""))))
            except Exception as exc:
                if path == "/api/ask":
                    return self._send(200, {"reply": "No he podido hacerlo: %s" % exc, "ok": False})
                return self._send(400, {"error": str(exc)})
            return self._send(200, {"ok": True})
        if path == "/api/volume":
            try:
                audio.set_volume(float(self._form().get("level", "")))
            except Exception as exc:
                return self._send(400, {"error": str(exc)})
            app.STATS.refresh_audio()
            return self._send(200, {"ok": True})
        if path == "/api/talk":
            try:
                app.VOICE.talk(self._form().get("on") == "1")
            except Exception as exc:
                return self._send(200, dict(app.VOICE.snapshot(), error=str(exc)))
            return self._send(200, app.VOICE.snapshot())
        if path == "/api/voice":
            on = self._form().get("on") == "1"  # read the body before taking the lock every request needs
            with app.CONFIG_LOCK:
                app.CONFIG["voice"] = on
                config.save_live_config()
            return self._send(200, app.VOICE.snapshot())
        if path == "/api/private":
            app.VOICE.set_private(self._form().get("on") == "1")
            return self._send(200, app.VOICE.snapshot())
        if path == "/api/say":
            text = self._form().get("text", "").strip()[:500]
            if not text:
                return self._send(400, {"error": "sin texto"})
            app.VOICE.announce(text)
            return self._send(200, {"ok": True})
        return self._send(404, {"error": "no encontrado"})


class PanelServer(ThreadingHTTPServer):
    """The panel's server. On Windows SO_EXCLUSIVEADDRUSE: a second process asking for the same port fails with
    «already in use» instead of silently sharing it (what SO_REUSEADDR does on Windows)."""
    daemon_threads = True
    tls = False
    allow_reuse_address = False  # SO_REUSEADDR and SO_EXCLUSIVEADDRUSE cannot both be set on Windows

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        super().server_bind()


def publish_local_token():
    try:
        with open(rutas.data("mcp-token"), "w", encoding="utf-8") as f:
            f.write(LOCAL_TOKEN)
    except OSError as exc:
        print("No he podido guardar el acceso para agentes (MCP): %s" % exc)


def serve(port):
    """Serves the panel until the process ends. With tls_cert/tls_key in the config (paths to a PEM certificate and
    its key) it serves HTTPS; without them, HTTP as always."""
    try:
        server = PanelServer(("0.0.0.0", port), Handler)
    except OSError as exc:
        print("No he podido abrir el panel en el puerto %d: %s" % (port, exc))
        print("  Puede que otro programa lo esté usando. Cambia \"port\" en panel-config.json o ciérralo.")
        raise SystemExit(1)
    # Only once the port is ours: a second panel must not overwrite the token of the one that is running.
    publish_local_token()
    scheme = "http"
    cert, key = app.CONFIG.get("tls_cert"), app.CONFIG.get("tls_key")
    if cert and key:
        try:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(os.path.abspath(cert), os.path.abspath(key))
            server.socket = context.wrap_socket(server.socket, server_side=True)
            server.tls = True
            scheme = "https"
        except (OSError, ssl.SSLError) as exc:
            print("No he podido activar HTTPS (%s); el panel sigue por HTTP." % exc)
    print("Panel de escritorio en marcha")
    print("  Abre en el iPhone:  %s://%s:%d" % (scheme, config.lan_ip(), port))
    print("  PIN: el de panel-config.json")
    print("  Dispositivos autorizados: %s" % (", ".join(app.CONFIG.get("allowed_ips", [])) or "ninguno (solo este PC)"))
    print("  Cierra esta ventana para pararlo.")
    # pythonw (start with Windows, no window) has no console: sys.stdout is None there.
    if sys.stdout:
        sys.stdout.flush()
    server.serve_forever()
