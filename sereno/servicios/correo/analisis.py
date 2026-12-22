"""Reading a job reply with the local model (or rules without it): rejection, step forward, interview..."""
import json
import threading

from sereno import rutas
from sereno.servicios.correo import clasificacion, comun


# ---------------------------------------------------------------- analysis

TIPOS = ["rechazo", "avance", "entrevista", "informativo", "otro"]
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["tipo", "empresa", "puesto", "resumen"],
          "properties": {"tipo": {"type": "string", "enum": TIPOS},
                         "empresa": {"type": ["string", "null"]}, "puesto": {"type": ["string", "null"]},
                         "resumen": {"type": "string"}}}
SYSTEM = (
    "Lees correos de una persona que busca trabajo como desarrollador full stack y los resumes para decírselos en "
    "voz alta. Responde solo con el JSON pedido.\n"
    "tipo: rechazo si la empresa descarta la candidatura o no sigue adelante, aunque lo diga con educación (\"no "
    "disponemos de vacantes que se ajusten\", \"sin embargo, esta posición es híbrida y necesitamos que residas en\", \"conservaremos tu candidatura para el futuro\", "
    "\"necesitamos que residas en\", \"otros perfiles\"); avance si pasa a la siguiente fase; entrevista si propone o "
    "pide una llamada, una entrevista, un teléfono o disponibilidad; informativo si solo informa; otro si no encaja.\n"
    "empresa: la empresa que contrata o escribe (no la plataforma de empleo), null si no consta. puesto: el puesto, "
    "null si no consta.\n"
    "resumen: máximo 14 palabras, en español de España, en minúscula, sin sujeto, dirigido a \"ti\" y empezando por un "
    "verbo en tercera persona del singular: \"quiere llamarte para una entrevista\", \"te pide el "
    "teléfono para una llamada\", \"te envía la liquidación de diciembre\". Si es un rechazo, el resumen es solo el "
    "motivo, sin verbo introductorio: \"no hay vacantes para tu perfil\", \"necesitan a alguien que viva en "
    "Barcelona\". Las horas, tal como vienen (12:15). Sin saludos ni enlaces.")


def _words(text, n=14):
    return " ".join(text.split()[:n])


def _prompt(msg):
    return "De: %s <%s>\nAsunto: %s\nCuerpo: %s" % (msg.get("name", ""), msg.get("from", ""), msg.get("subject", ""),
                                                    (msg.get("body") or "")[:comun.MAX_BODY])


def rules_analysis(msg):
    text = comun._n(msg.get("subject") + " " + msg.get("body"))
    subject = (msg.get("subject") or "").strip()
    if any(p in text for p in clasificacion.REJECTION):
        tipo, resumen = "rechazo", "no siguen adelante con tu candidatura"
    elif any(p in text for p in clasificacion.INTERVIEW):
        tipo, resumen = "entrevista", "quiere hablar contigo"
    else:
        tipo, resumen = "informativo", "te escribe: " + _words(subject, 9)
    return {"tipo": tipo, "empresa": None, "puesto": None, "resumen": resumen, "fuente": "reglas"}


def analyze(msg, llm=None):
    """Type, company, position and a short spoken summary of a message. llm(system, schema, prompt) -> dict; without
    it, or when it fails, simple phrase rules answer."""
    if llm:
        try:
            data = llm(SYSTEM, SCHEMA, _prompt(msg))
            resumen = comun.clean(str(data.get("resumen") or ""))
            if data.get("tipo") in TIPOS and resumen:
                fallback = rules_analysis(msg)
                if data["tipo"] in ("informativo", "otro") and fallback["tipo"] == "rechazo":
                    # The small model sometimes reads a polite "sin embargo..." as plain information.
                    data = dict(data, tipo="rechazo")
                    resumen = fallback["resumen"]
                empresa = (data.get("empresa") or "").strip()
                return {"tipo": data["tipo"], "empresa": (empresa.title() if empresa.islower() else empresa) or None,
                        "puesto": (data.get("puesto") or "").strip() or None, "resumen": _words(resumen),
                        "fuente": "llm"}
        except Exception:
            pass
    return rules_analysis(msg)


class Analyses:
    """LLM analyses cached by message-id, so each mail costs one model call at most."""

    def __init__(self, path):
        self.path, self.data = path, {}
        self.lock = threading.Lock()  # the mail watcher and the voice thread both analyze
        try:
            with open(path, encoding="utf-8") as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            pass
        if not isinstance(self.data, dict):
            self.data = {}

    def get(self, mid):
        return self.data.get(mid)

    def analyze(self, msg, llm=None):
        cached = self.data.get(msg["id"])
        if cached:
            return cached
        result = analyze(msg, llm)
        if result["fuente"] == "llm":
            with self.lock:
                self.data[msg["id"]] = result
                _write(self.path, self.data)
        return result


def _write(path, data):
    rutas.write_json(path, data, indent=1)
