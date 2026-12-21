"""Un ZIP con lo justo para entender un fallo: estado, salud, ajustes sin secretos, últimas órdenes y voz.log.

The panel's Ajustes page downloads it. Secrets stay out: the PIN and the session tokens are replaced, and the
credential files (correo.json, google.json, icloud.json, spotify.json) are not included at all."""
import io
import json
import platform
import sys
import zipfile

from sereno import ajustes, app, rutas, salud
from sereno.asistente import llm

MAX_BYTES = 250_000  # per log file: enough for the last days without a huge download
VERSION = "2.1"


def _tail(path, limit=MAX_BYTES):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return b""
    return data[-limit:]


def estado():
    """The JSON summary inside the zip: versions, settings and what the PC reports right now."""
    loaded = None
    try:
        url = app.BRAIN.llm if app.BRAIN else llm.LLM_URL
        loaded = sorted(llm.loaded_models(url))
    except Exception as exc:
        loaded = "LM Studio no contesta: %s" % (exc.__class__.__name__,)
    return {"version": VERSION, "python": sys.version.split()[0], "platform": platform.platform(),
            "ajustes": ajustes.snapshot(), "salud": salud.SALUD.snapshot(), "modelos_cargados": loaded}


def build():
    """The zip's bytes, ready to send."""
    with app.CONFIG_LOCK:
        cfg = {k: v for k, v in app.CONFIG.items() if k not in ("pin", "tokens", "private", "private_mic_muted_at")}
    cfg["pin"] = "(borrado)"
    cfg["tokens"] = "(borrados)"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("config.json", json.dumps(cfg, ensure_ascii=False, indent=1, default=str))
        z.writestr("estado.json", json.dumps(estado(), ensure_ascii=False, indent=1, default=str))
        for name in ("voz.log", "ordenes.jsonl"):
            data = _tail(rutas.data(name))
            if data:
                z.writestr(name, data)
    return buf.getvalue()
