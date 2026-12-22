"""MCP server (stdio) so Claude Code or any other agent can use Sereno. It talks to the running panel over its API.

Register it with: claude mcp add sereno -- python C:\\ruta\\PanelEscritorio\\mcp_sereno.py
"""
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

from sereno import rutas


CONFIG_PATH = rutas.CONFIG
TOKEN_PATH = rutas.data("mcp-token")
# Legacy (initialize) revisions. A 2026 client probes with server/discover and falls back to initialize on our error.
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

TOOLS = [
    {"name": "orden",
     "description": "Da una orden a Sereno, el asistente de voz del PC del usuario, en español y como la diría él: "
                    "\"pon una alarma a las 7 y media\", \"apúntame el dentista el martes a las 5\", \"pausa la música\", "
                    "\"recuérdame en 10 minutos revisar el build\". Devuelve lo que contesta Sereno. Las órdenes que "
                    "piden confirmación (apagar, reiniciar…) no se ejecutan desde aquí.",
     "inputSchema": {"type": "object", "properties": {"texto": {"type": "string", "description": "La orden"}},
                     "required": ["texto"]}},
    {"name": "estado",
     "description": "Cómo va el PC del usuario: CPU, GPU, temperaturas, RAM, volumen, qué suena y los recordatorios.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "decir",
     "description": "Sereno dice el texto en voz alta en el PC del usuario. Para avisarle de algo, por ejemplo de que "
                    "ha terminado una tarea larga. Una o dos frases.",
     "inputSchema": {"type": "object", "properties": {"texto": {"type": "string", "description": "Lo que dirá"}},
                     "required": ["texto"]}},
]

STATE_KEYS = ("cpu", "gpu", "vram_used", "vram_total", "volume", "muted", "reminders")


class PanelDown(Exception):
    pass


class PanelSlow(PanelDown):
    """The panel is up but the order is still running (a long on-screen task): not "the panel is down"."""


class Panel:
    """The panel's API, with the token the running panel leaves in data/ for this PC."""

    def __init__(self, config_path=CONFIG_PATH, token_path=TOKEN_PATH):
        self.token_path = token_path
        try:
            with open(config_path, encoding="utf-8-sig") as f:
                port = int(json.load(f).get("port", 8800))
        except (OSError, ValueError, TypeError, AttributeError):
            port = 8800
        self.url = "http://127.0.0.1:%d" % port
        self.token = self._read_token()

    def _read_token(self):
        try:
            with open(self.token_path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""

    def _request(self, path, data=None):
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        headers = {"Cookie": "pt=%s" % self.token} if self.token else {}
        if body is not None:
            headers["X-Panel"] = "1"
        req = urllib.request.Request(self.url + path, data=body, headers=headers)
        try:
            # An on-screen task can take 20 steps of a few seconds each: 60 s was not enough.
            with urllib.request.urlopen(req, timeout=180) as r:
                return r.status, json.loads(r.read()), r.headers
        except urllib.error.HTTPError as e:
            return e.code, None, e.headers
        except TimeoutError:
            raise PanelSlow("Sereno sigue con la orden y aún no ha contestado. No la repitas: puede hacerse dos veces.")
        except urllib.error.URLError as e:
            if isinstance(e.reason, TimeoutError):
                raise PanelSlow("Sereno no ha contestado a tiempo; puede que siga con la orden. No la repitas.")
            raise PanelDown("El panel de Sereno no está en marcha (%s). Arráncalo con «Iniciar panel.bat»." % self.url)
        except OSError:
            raise PanelDown("El panel de Sereno no está en marcha (%s). Arráncalo con «Iniciar panel.bat»." % self.url)

    def call(self, path, data=None):
        status, out, _ = self._request(path, data)
        if status == 401:  # the panel has restarted since this token was read
            self.token = self._read_token()
            status, out, _ = self._request(path, data)
            if status == 401:
                raise PanelDown("El panel no reconoce este acceso. Reinícialo y vuelve a probar.")
        if status != 200:
            raise PanelDown("El panel contestó HTTP %s a %s." % (status, path))
        return out


def summary(state):
    out = {k: state[k] for k in STATE_KEYS if k in state}
    out.update({k: v for k, v in state.items() if "temp" in k})
    if state.get("ram_total") and state.get("ram_used") is not None:
        out["ram_gb"] = "%.1f/%.1f" % (state["ram_used"] / 2 ** 30, state["ram_total"] / 2 ** 30)
    if state.get("playing"):
        out["playing"] = {k: state["playing"].get(k) for k in ("title", "artist", "status")}
    return out


def run_tool(panel, name, args):
    """(text, is_error)."""
    text = str(args.get("texto", "")).strip()
    if name in ("orden", "decir") and not text:
        return "Falta el texto.", True
    if name == "orden":
        r = panel.call("/api/ask", {"text": text[:500]})
        if r.get("confirm"):
            return ("No hecho: Sereno pide confirmación («%s») y desde aquí no se confirma. Que lo haga el usuario por "
                    "voz o en el panel." % r.get("reply", "")), True
        return r.get("reply", ""), r.get("ok") is False
    if name == "estado":
        return json.dumps(summary(panel.call("/api/state")), ensure_ascii=False), False
    panel.call("/api/say", {"text": text[:500]})
    return "Dicho.", False


def handle(msg, panel):
    """The JSON-RPC answer to one message, or None for a notification."""
    if "id" not in msg:
        return None
    method, params = msg.get("method"), msg.get("params") or {}

    def ok(result):
        return {"jsonrpc": "2.0", "id": msg["id"], "result": result}

    def error(code, message):
        return {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": code, "message": message}}

    if method == "initialize":
        asked = params.get("protocolVersion")
        return ok({"protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
                   "capabilities": {"tools": {}}, "serverInfo": {"name": "sereno", "version": "1.0"}})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        name = params.get("name")
        if name not in [t["name"] for t in TOOLS]:
            return error(-32602, "Herramienta desconocida: %s" % name)
        try:
            text, failed = run_tool(panel, name, params.get("arguments") or {})
        except PanelDown as exc:
            text, failed = str(exc), True
        except Exception as exc:
            return error(-32603, "La herramienta %s ha fallado: %s" % (name, exc))
        return ok({"content": [{"type": "text", "text": text}], "isError": failed})
    return error(-32601, "Método no soportado: %s" % method)


def main():
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    panel = Panel()
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "JSON inválido"}}
        else:
            # A JSON array or a bare value used to raise here and end the server.
            out = handle(msg, panel) if isinstance(msg, dict) else {
                "jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Petición no válida"}}
        if out:
            sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
