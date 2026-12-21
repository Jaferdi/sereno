"""Los ajustes del panel: qué claves de panel-config.json se ven y se cambian desde la pestaña Ajustes.

The values are validated here, not in the HTML: the form is only a convenience, and anything that reaches POST
/api/settings is checked again. Some keys take effect at once (voice, notices, cut-off, city, Claude); the model
names, the transcription model and the wake word are read when the panel starts, so the page says so."""
import ipaddress
import os
import re

from sereno import app, config, rutas
from sereno.asistente import llm
from sereno.windows import arranque

TEXTS = {"ciudad": 60, "wake_word": 24, "local_model": 100, "embedding_model": 100}
BOOLS = ("voice", "avisar_correo", "avisar_notificaciones", "pc_voice", "spotify_pc",
         "memoria_por_significado", "claude_prearranque", "claude")
STT = ("auto", "int8", "fp32")
CUT = {"no": False, "auto": "auto", "si": True}
SPEED = (0.7, 1.4)
THRESHOLD = (0.3, 0.95)
# Read once at start-up (voice.Listener, the loading Brain, llm.Embedder, the Kokoro Speaker): needs a restart.
RESTART = ("wake_word", "local_model", "embedding_model", "stt_precision", "tts_voice", "tts_speed",
           "wake_threshold")
DEFAULTS = dict({"ciudad": "", "wake_word": "jarvis", "local_model": config.LOCAL_MODEL,
                 "embedding_model": llm.EMBEDDING_MODEL, "cortar_hablando": False, "stt_precision": "auto",
                 "mic": "", "tts_voice": "em_alex", "tts_speed": 1.05, "wake_threshold": 0.7},
                **{k: True for k in BOOLS})
PIN = re.compile(r"^\d{4,12}$")
TRUTHY = ("1", "true", "si", "on", "yes")


def voices():
    """The voices installed with Kokoro (voices-v1.0.bin); the Spanish ones start with «e»."""
    path = os.path.join(rutas.ROOT, "models", "kokoro", "voices-v1.0.bin")
    try:
        import numpy as np
        with np.load(path) as f:
            found = sorted(str(k) for k in f.files)
        if found:
            return found
    except Exception:
        pass
    return ["ef_dora", "em_alex", "em_santa"]


def microphones():
    """The PC's microphones by name (for the picker); empty when Windows cannot say right now."""
    try:
        from sereno.voz import microfono
        return [name for _, name in microfono.microphones()]
    except Exception:
        return []


def _cut_value(value):
    """The config's cortar_hablando as the form shows it: "no", "auto" or "si"."""
    return "si" if value is True else ("auto" if value == "auto" else "no")


def snapshot():
    """The editable values, the allowed devices and whether the Startup shortcut exists."""
    with app.CONFIG_LOCK:
        cfg = dict(app.CONFIG)
    data = {k: cfg.get(k, DEFAULTS[k]) for k in TEXTS}
    data.update({k: bool(cfg.get(k, DEFAULTS[k])) for k in BOOLS})
    data["cortar_hablando"] = _cut_value(cfg.get("cortar_hablando", False))
    data["stt_precision"] = cfg.get("stt_precision", "auto") if cfg.get("stt_precision") in STT else "auto"
    data["mic"] = cfg.get("mic", "") or ""
    data["tts_voice"] = cfg.get("tts_voice", "em_alex") or "em_alex"
    try:
        data["tts_speed"] = float(cfg.get("tts_speed", 1.05))
    except (TypeError, ValueError):
        data["tts_speed"] = 1.05
    try:
        data["wake_threshold"] = float(cfg.get("wake_threshold", 0.7))
    except (TypeError, ValueError):
        data["wake_threshold"] = 0.7
    data["voices"] = voices()
    data["microphones"] = microphones()
    data["allowed_ips"] = sorted(cfg.get("allowed_ips", []))
    data["port"] = cfg.get("port", 8800)
    data["restart"] = list(RESTART)
    try:
        data["autostart"] = arranque.enabled()
    except OSError:
        data["autostart"] = False
    return data


def apply(form, token=None, startup=None):
    """Applies the posted fields and returns the list of keys that changed. Raises ValueError with a Spanish message
    the panel can show as is; nothing is saved when anything is wrong."""
    with app.CONFIG_LOCK:
        cfg = app.CONFIG
        updates, errors, side = {}, [], {}
        for key in BOOLS:
            if key in form:
                value = str(form[key]).strip().lower() in TRUTHY
                if bool(cfg.get(key, DEFAULTS[key])) != value:
                    updates[key] = value
        for key, limit in TEXTS.items():
            if key not in form:
                continue
            value = " ".join(str(form[key]).split())
            if key == "wake_word":
                value = value.lower()
                if not re.fullmatch(r"[a-záéíóúüñ ]{2,24}", value):
                    errors.append("La palabra de activación debe tener entre 2 y 24 letras, sin números ni signos.")
                    continue
            elif key == "ciudad":
                if len(value) > limit:
                    errors.append("La ciudad no puede pasar de %d caracteres." % limit)
                    continue
            elif not value:
                errors.append("El modelo no puede quedar vacío.")
                continue
            elif len(value) > limit:
                errors.append("El nombre del modelo no puede pasar de %d caracteres." % limit)
                continue
            if cfg.get(key, DEFAULTS[key]) != value:
                updates[key] = value
        if "stt_precision" in form:
            value = str(form["stt_precision"]).strip().lower()
            if value not in STT:
                errors.append("Precisión de transcripción no válida.")
            elif cfg.get("stt_precision", "auto") != value:
                updates["stt_precision"] = value
        if "cortar_hablando" in form:
            value = str(form["cortar_hablando"]).strip().lower()
            if value not in CUT:
                errors.append("Valor no válido para cortar al hablar.")
            elif _cut_value(cfg.get("cortar_hablando", False)) != value:
                updates["cortar_hablando"] = CUT[value]
        if "mic" in form:
            value = " ".join(str(form["mic"]).split())
            if len(value) > 80:
                errors.append("El nombre del micrófono es demasiado largo.")
            elif (cfg.get("mic", "") or "") != value:
                updates["mic"] = value
        if "tts_voice" in form:
            value = str(form["tts_voice"]).strip()
            if not re.fullmatch(r"[A-Za-z0-9_]{2,40}", value):
                errors.append("Voz no válida.")
            elif cfg.get("tts_voice", "em_alex") != value:
                updates["tts_voice"] = value
        for key, bounds, label in (("tts_speed", SPEED, "La velocidad de la voz"),
                                   ("wake_threshold", THRESHOLD, "El umbral de activación")):
            if key not in form:
                continue
            try:
                value = round(float(str(form[key]).replace(",", ".")), 2)
            except ValueError:
                errors.append("%s debe ser un número." % label)
                continue
            if not bounds[0] <= value <= bounds[1]:
                errors.append("%s debe estar entre %s y %s." % (label, bounds[0], bounds[1]))
            elif float(cfg.get(key, DEFAULTS[key])) != value:
                updates[key] = value
        # Allowed devices: the file's list wins (server.py --permitir may have edited it while the panel ran).
        ips = set(config.allowed_ips())
        add, remove = str(form.get("add_ip", "")).strip(), str(form.get("remove_ip", "")).strip()
        for ip, action in ((add, "add"), (remove, "remove")):
            if not ip:
                continue
            try:
                ip = str(ipaddress.ip_address(ip))
            except ValueError:
                errors.append("«%s» no es una dirección IP válida." % ip[:40])
                continue
            if action == "add" and ip not in ips:
                ips.add(ip)
                side["allowed_ips"] = True
            elif action == "remove" and ip in ips:
                ips.discard(ip)
                side["allowed_ips"] = True
        if side.get("allowed_ips"):
            updates["allowed_ips"] = sorted(ips)
        # PIN: asked to be typed twice with the current one; sessions on other devices end when it changes.
        new_pin = str(form.get("pin_nueva", "")).strip()
        if new_pin:
            if not config.verify_pin(str(form.get("pin_actual", "")).strip(), cfg.get("pin", "")):
                errors.append("El PIN actual no es correcto.")
            elif not PIN.fullmatch(new_pin):
                errors.append("El PIN nuevo debe tener entre 4 y 12 cifras.")
            else:
                updates["pin"] = config.hash_pin(new_pin)
                if token:
                    updates["tokens"] = [t for t in cfg.get("tokens", [])
                                         if config.same_secret(token, config.token_id(t) or "")]
        autostart = None
        if "autostart" in form:
            autostart = str(form["autostart"]).strip().lower() in TRUTHY
        if errors:
            raise ValueError(" ".join(errors))
        cfg.update(updates)
        if updates:
            config.save_config({k: v for k, v in cfg.items() if k != "private"})
    changed = sorted(updates)
    if "claude_prearranque" in updates and app.BRAIN is not None:
        app.BRAIN.prestart_always = updates["claude_prearranque"]
    if autostart is not None:
        try:
            if arranque.enabled(startup) != autostart:
                arranque.set_autostart(autostart, startup)
                changed.append("autostart")
        except OSError as exc:
            raise ValueError(str(exc))
    return changed
