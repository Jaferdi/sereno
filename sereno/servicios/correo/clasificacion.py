"""Sorting mail by rules: noise, automated, security, appointments, recruiting, replies and rejections."""
import re

from sereno.servicios.correo import comun


# ---------------------------------------------------------------- classification

NOISE_DOMAINS = ("linkedin.com", "revolut.com", "wetransfer.com", "discord.com", "discordapp.com", "spotify.com",
                 "steampowered.com", "paypal.com", "amazon.es", "amazon.com", "twitter.com", "x.com", "facebookmail.com")
SECURITY_DOMAINS = ("google.com", "accounts.google.com", "microsoft.com", "github.com", "apple.com")
AUTOMATED = re.compile(r"(no-?reply|do-?not-?reply|notification|notificacion|newsletter|mailer|invitations?|alerts?|"
                       r"digest|bounce|marketing|billing|^info$|^news$|^updates?$|^support$|^hello$|^hola$)")
RECRUITING = re.compile(r"(talent|seleccion|rrhh|recruit|reclut|careers|empleo)")
CODE = re.compile(r"\b(your code|verification code|codigo de (verificacion|seguridad|acceso)|tu codigo|"
                  r"one-?time|otp|codigo de un solo uso)\b")
SECURITY = re.compile(r"\b(alerta de seguridad|security alert|nuevo inicio de sesion|new sign-?in|inicio de sesion "
                      r"(sospechoso|nuevo)|actividad sospechosa|contrasena (cambiada|modificada)|se ha cambiado tu "
                      r"contrasena|cambio de contrasena|acceso no autorizado)\b")
APPOINTMENT = re.compile(r"\b(cita previa|resguardo de cita|cita del \d|tu cita|confirmacion de (tu )?cita)\b")
CONFIRMATION = re.compile(r"(se ha enviado tu solicitud|tu solicitud para el puesto|thank you for applying|"
                          r"gracias por (inscribirte|aplicar|postularte)|inscripcion correcta|hemos recibido tu "
                          r"candidatura|confirmacion (de )?(tu )?candidatura|candidatura recibida|application received|"
                          r"hemos recibido tu solicitud)")
OFFER = re.compile(r"(busca personal|necesita personal|nuevos empleos|esta contratando|podrias encajar|solicita ya|"
                   r"empleo guardado|empleos guardados|empleos que te podrian|empleos similares|empleos mas)")
REPLY_SUBJECT = re.compile(r"((actualizacion|novedades|estado|update|status).{0,25}(solicitud|candidatura|application)|"
                           r"(solicitud|candidatura|application).{0,25}(actualizacion|update|status)|"
                           r"about your application|tu solicitud (no|ha sido|fue))")
HIRING_SUBJECT = re.compile(r"(candidatura|solicitud|application|proceso de seleccion|puesto|posicion)")
HIRING = re.compile(r"(candidatura|proceso de seleccion|vacante|oferta de trabajo|oferta laboral|talent|talento|"
                    r"reclut|recruit|\bcv\b|curriculum|entrevista|rrhh|recursos humanos|posicion de)")
REJECTION = ("sin embargo", "no obstante", "no disponemos", "otros candidatos", "otros perfiles",
             "no ha sido seleccionad", "no continuar", "no seguiremos", "seguir adelante con otr", "en esta ocasion",
             "residas en", "lamentamos", "lamentablemente", "no hemos podido", "no encaja")
INTERVIEW = ("entrevista", "llamada", "llamarte", "te llamo", "disponibilidad", "videollamada")
GENERIC_NAME = re.compile(r"(linkedin|alertas?|google|departamento|seleccion|talent|rrhh|recursos|equipo|team|"
                          r"notific|portal|empleo|careers)", re.I)


def _address_parts(msg):
    address = (msg.get("from") or "").lower()
    local, _, domain = address.partition("@")
    return address, local, domain


def _in_domains(domain, domains):
    return any(domain == d or domain.endswith("." + d) for d in domains)


def is_automated(msg):
    _, local, domain = _address_parts(msg)
    return bool(AUTOMATED.search(local)) or _in_domains(domain, NOISE_DOMAINS)


def classify(msg, me=None):
    """persona | respuesta | candidatura | tramite | seguridad | oferta | ruido."""
    address, local, domain = _address_parts(msg)
    if me and address == me.lower():
        return "ruido"
    subject, body = comun._n(msg.get("subject")), comun._n(msg.get("body"))
    text = subject + " " + body
    labels = msg.get("labels") or []
    automated = is_automated(msg)
    recruiting = bool(RECRUITING.search(local)) and not AUTOMATED.search(local)

    if automated and CODE.search(subject):
        return "ruido"
    if _in_domains(domain, SECURITY_DOMAINS) and SECURITY.search(subject):
        return "seguridad"
    if APPOINTMENT.search(subject) or "juntadeandalucia" in domain:
        return "tramite"
    if OFFER.search(subject) or address.startswith("jobalerts-"):
        return "oferta"
    rejected = any(p in text for p in REJECTION)
    if REPLY_SUBJECT.search(subject) or (automated and rejected and HIRING_SUBJECT.search(subject)):
        return "respuesta"
    if CONFIRMATION.search(subject) or CONFIRMATION.search(body[:400]):
        return "candidatura"
    hiring = bool(HIRING.search(text))
    if (automated or "CATEGORY_SOCIAL" in labels or "CATEGORY_PROMOTIONS" in labels) and not recruiting:
        return "ruido"
    return "respuesta" if recruiting or hiring else "persona"


def annotate(msgs, me=None):
    for m in msgs:
        m["kind"] = classify(m, me)
    return msgs
