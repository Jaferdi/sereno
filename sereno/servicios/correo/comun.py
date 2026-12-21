"""What the mail modules share: the kinds that matter, limits, error texts and text clean-up."""
import re
import unicodedata

from sereno.windows import notificaciones


IMPORTANT = ("persona", "respuesta", "tramite", "seguridad")
MAX_BODY = 1500
FULL_LIMIT = 2_000_000
PARTIAL_BYTES = 20000
SILENT_DAYS = 21
MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
          "noviembre", "diciembre"]
IMAP_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
NOT_CONFIGURED = ("El correo no está configurado: crea data/correo.json con tu usuario de Gmail y una contraseña "
                  "de aplicación de Google.")
ERRORS = {"auth": "Gmail no me deja entrar: revisa la contraseña de aplicación.",
          "red": "No consigo conectar con Gmail ahora mismo.",
          "imap": "Gmail me ha contestado algo que no entiendo.",
          "envio": "Gmail no me ha dejado enviar el correo.",
          "lento": "Gmail tarda demasiado en contestar; pregúntamelo en un minuto."}


class MailError(Exception):
    """kind: auth | red | imap."""

    def __init__(self, kind, detail=""):
        super().__init__("%s: %s" % (kind, detail) if detail else kind)
        self.kind = kind


def _n(text):
    text = unicodedata.normalize("NFD", (text or "").lower())
    return "".join(c for c in text if unicodedata.category(c) != "Mn")


def clean(text):
    """Zero-width characters (smartrecruiters puts them in subjects), emoji and extra whitespace out."""
    return notificaciones.clean(re.sub("[​-‏⁠﻿­]", "", text or ""))
