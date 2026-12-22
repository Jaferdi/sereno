"""What Jarvis says about mail: heads-ups, the summary, the briefing line and the applications."""
import datetime
import re

from sereno.servicios import agenda
from sereno.servicios.correo import analisis, clasificacion, comun, empresas


# ---------------------------------------------------------------- spoken texts

def _plural(n, one, many):
    return "%d %s" % (n, one if n == 1 else many)


def _join(parts):
    return parts[0] if len(parts) == 1 else "%s y %s" % (", ".join(parts[:-1]), parts[-1])


def _kind(m):
    return m.get("kind") or clasificacion.classify(m)


def _analysis(msg, analyses):
    return (analyses or {}).get(msg["id"]) or analisis.rules_analysis(msg)


def _spoken(text):
    text = re.sub(r"(?:\ba las? )?(\d{1,2}:\d{2})\s*h?\b", r"\1", re.sub(r"https?://\S+", "", text or ""))
    return agenda.speakable(text).strip(" .")


def _lower_first(text):
    return text[0].lower() + text[1:] if len(text) > 1 and text[1].islower() else text


def _lead(msg, empresa):
    person = empresas._person_name(msg)
    if person and empresa:
        return "%s, de %s," % (person, empresa)
    return person or empresa or "Alguien"


def _spoken_date(day):
    return "%d de %s" % (day.day, comun.MONTHS[day.month - 1])


def appointment_line(msg):
    org = re.search(r"\b[A-Z]{3,}\b", msg.get("subject", ""))
    what = "Cita del %s" % org.group(0) if org else "Cita"
    day, at = empresas._date_time(msg)
    if not day:
        return "%s: te ha llegado el resguardo." % what
    return "%s el %s%s." % (what, _spoken_date(day), " " + agenda.spoken_time(at) if at else "")


def security_line(msg):
    return "Alerta de seguridad de %s: comprueba que fuiste tú." % empresas._domain_name(msg.get("from", ""))


def _important_line(msg, analyses):
    kind = _kind(msg)
    if kind == "tramite":
        return appointment_line(msg)
    if kind == "seguridad":
        return security_line(msg)
    a = _analysis(msg, analyses)
    empresa = empresas.company_of(msg, a)
    resumen = _lower_first(_spoken(a["resumen"]))
    if a["tipo"] == "rechazo":
        return "%s te ha dado calabazas: %s." % (empresa or _lead(msg, None).rstrip(","), resumen)
    return "%s %s." % (_lead(msg, empresa), resumen)


def heads_up(msg, analysis=None):
    """One short line to say when something important arrives; None for the rest."""
    kind = _kind(msg)
    if kind not in comun.IMPORTANT:
        return None
    if kind == "tramite":
        return "Ha llegado un trámite. " + appointment_line(msg)
    if kind == "seguridad":
        return "Ojo, " + security_line(msg)[0].lower() + security_line(msg)[1:]
    a = analysis or analisis.rules_analysis(msg)
    empresa = empresas.company_of(msg, a)
    if a["tipo"] == "rechazo":
        return "Ha contestado %s a tu candidatura, y no es un sí." % (empresa or _lead(msg, None).rstrip(","))
    return "Te ha escrito %s: %s." % (_lead(msg, empresa).rstrip(","), _lower_first(_spoken(a["resumen"])))


def catch_up(msgs, analyses):
    """What arrived during a game, for when it ends."""
    msgs = _ranked(msgs, analyses)
    lines = [heads_up(m, _analysis(m, analyses)) for m in msgs[:3]]
    extra = " Y %d más." % (len(msgs) - 3) if len(msgs) > 3 else ""
    return "Mientras jugabas: " + " ".join(line for line in lines if line) + extra


PRIORITY = ["entrevista", "avance", "rechazo", "tramite", "seguridad"]


def _rank(msg, analyses):
    kind = _kind(msg)
    key = _analysis(msg, analyses)["tipo"] if kind in ("persona", "respuesta") else kind
    return PRIORITY.index(key) if key in PRIORITY else len(PRIORITY)


def _ranked(msgs, analyses):
    """Most important first (interview, advance, rejection, appointment, security, the rest), newest first among
    equals, and one entry per company: a rejection hides the acknowledgement of the same application."""
    out = []
    # Sorted on the datetime itself: datetime.min (no usable Date) has no .timestamp() on Windows, and that error
    # made the mail announcer fail every 15 s until a restart.
    newest = sorted(msgs, key=empresas.when, reverse=True)
    # An acknowledgement that arrives after a decision must not stand for the company in its place.
    for m in sorted(newest, key=lambda m: _rank(m, analyses) == len(PRIORITY)):
        company = empresas.company_of(m, _analysis(m, analyses)) if _kind(m) in ("persona", "respuesta") else None
        if company and any(c and empresas.same_company(c, company) for _, c in out):
            continue
        out.append((m, company))
    # Ranked after keeping the newest of each company: an old interview must not hide the rejection that followed it.
    kept = sorted((m for m, _ in out), key=empresas.when, reverse=True)
    return sorted(kept, key=lambda m: _rank(m, analyses))


def _since(items, start):
    return sorted((m for m in items if empresas.when(m) >= start), key=empresas.when, reverse=True)


def _counts(recent):
    n = {k: sum(_kind(m) == k for m in recent) for k in ("oferta", "candidatura", "ruido")}
    offers = [m for m in recent if _kind(m) == "oferta"]
    of_linkedin = offers and all("linkedin" in m.get("from", "") for m in offers)
    return n, " de LinkedIn" if of_linkedin else ""


def spoken_summary(items, analyses, now, hours=24):
    """"¿Tengo correo?": what matters first (up to three), then how much noise there is."""
    recent = _since(items, now - datetime.timedelta(hours=hours))
    important = _ranked([m for m in recent if _kind(m) in comun.IMPORTANT], analyses)
    n, source = _counts(recent)
    if not recent:
        span = "en las últimas 24 horas" if hours <= 24 else "en los últimos %d días" % (hours // 24)
        return "No ha llegado nada %s. Qué paz." % span
    count = []
    if n["oferta"]:
        count.append(_plural(n["oferta"], "oferta", "ofertas") + source)
    if n["candidatura"]:
        count.append(_plural(n["candidatura"], "confirmación de candidatura", "confirmaciones de candidatura"))
    if not important:
        if n["ruido"]:
            count.append(_plural(n["ruido"], "de relleno", "de relleno"))
        return "Nada que merezca tu atención: %s." % _join(count)
    if n["ruido"]:
        count.append(_plural(n["ruido"], "correo de ruido", "correos de ruido") + " que no te voy a leer")
    tail = "Además, %s." % _join(count) if count else ""
    shown = min(3, len(important))
    while True:
        lines = [_important_line(m, analyses) for m in important[:shown]]
        if shown < len(important):
            rest = len(important) - shown
            lines.append("Y una más importante." if rest == 1 else "Y %d más importantes." % rest)
        text = " ".join(lines + ([tail] if tail else []))
        if len(text) <= 450:
            return text
        if shown <= 1:
            return text[:450].rsplit(" ", 1)[0].rstrip(",;:.") + "."
        shown -= 1


def briefing_line(items, analyses, apps, now):
    """One short sentence for the morning briefing: what matters since yesterday 00:00 plus the open applications."""
    start = datetime.datetime.combine(now.date() - datetime.timedelta(days=1), datetime.time(0))
    important = _ranked([m for m in _since(items, start) if _kind(m) in comun.IMPORTANT], analyses)
    if not important:
        return ""
    line = _important_line(important[0], analyses)
    if len(important) > 1:
        rest = len(important) - 1
        line = "%s, y hay %s más en el correo." % (line.rstrip("."), "1 cosa" if rest == 1 else "%d cosas" % rest)
    open_apps = apps.open_count(now) if apps else 0
    extra = " Tienes %s." % _plural(open_apps, "candidatura abierta", "candidaturas abiertas") if open_apps else ""
    for text in (line + extra, line):
        if len(text) <= 170:
            return text
    return line[:170].rsplit(" ", 1)[0].rstrip(",;:") + "."


def applications_summary(apps, now):
    """"¿Cómo van mis candidaturas?"."""
    g = apps.groups(now)
    total = sum(len(v) for v in g.values())
    if not total:
        return "No tengo ninguna candidatura apuntada: o no has aplicado a nada o no me lo has contado."
    parts = []
    if g["en_marcha"]:
        names = _join([a["empresa"] for a, _ in g["en_marcha"][:3]])
        parts.append("%d en marcha (con %s)" % (len(g["en_marcha"]), names))
    if g["rechazada"]:
        parts.append(_plural(len(g["rechazada"]), "rechazada", "rechazadas"))
    if g["esperando"]:
        parts.append("%d esperando" % len(g["esperando"]))
    if g["sin_respuesta"]:
        parts.append("%d sin respuesta" % len(g["sin_respuesta"]))
    text = "Llevas %s: %s." % (_plural(total, "candidatura", "candidaturas"), _join(parts))
    waiting = g["esperando"] + g["sin_respuesta"]
    if waiting:
        a, days = max(waiting, key=lambda x: x[1])
        if days >= 3:
            text = text[:-1] + "; la que más lleva callada es %s, %d días." % (a["empresa"], days)
    return text[:400]
