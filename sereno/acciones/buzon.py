"""The Gmail mailbox as the assistant uses it: credentials, the local model that reads it, what to say and replying."""
import datetime
import os
import re

from sereno import app, rutas, salud
from sereno.acciones import action
from sereno.asistente import llm, reglas
from sereno.servicios import correo
from sereno.servicios.correo import envio


def mail_credentials():
    return correo.load_credentials(os.path.join(rutas.DATA, "correo.json"))


def mail_llm():
    """The local model reading mail; None during a game, which would reload it into the VRAM the game needs."""
    if app.GAME.on:
        return None

    def ask(system, schema, prompt):
        return llm.llm_json(app.BRAIN.llm, app.BRAIN.local_model,
                                [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                                schema, 0, 250, 20)[0]
    return ask


def mail_fetcher(creds):
    return lambda days: correo.fetch(creds[0], creds[1], days, limit=min(300, 25 * days))


def mail_refresh():
    """Fetches now; the important mail not seen before, or None when Gmail is not configured."""
    creds = mail_credentials()
    if not creds:
        return None
    with app.MAIL.busy:
        return app.MAIL.refresh(mail_fetcher(creds), mail_llm(), creds[0])


def mail_ready(wait=8):
    """Brings the cached mail up to date (waiting at most `wait` seconds) and says what is wrong when it cannot."""
    creds = mail_credentials()
    if not creds:
        return correo.NOT_CONFIGURED
    app.MAIL.ensure(mail_fetcher(creds), mail_llm(), creds[0], wait=wait)
    if app.MAIL.error:
        app.VOICE._log("correo: " + app.MAIL.error)
        health = correo.ERRORS.get(app.MAIL.error, correo.ERRORS["imap"])
        salud.SALUD.fail("mail", health)
        return health
    if not app.MAIL.at:
        return correo.ERRORS["lento"]
    salud.SALUD.ok("mail")
    return None


def mail_say(do):
    problem = mail_ready()
    if problem:
        return problem
    now = datetime.datetime.now()
    if do == "applications":
        return correo.applications_summary(app.MAIL.apps, now)
    with app.MAIL.lock:
        items = list(app.MAIL.items)
    return correo.spoken_summary(items, app.MAIL.analyses_for(items), now)


def mail_note():
    """One line of mail for the morning briefing; empty when there is nothing to say or Gmail does not answer."""
    if mail_ready():
        return ""
    now = datetime.datetime.now()
    with app.MAIL.lock:
        items = list(app.MAIL.items)
    return correo.briefing_line(items, app.MAIL.analyses_for(items), app.MAIL.apps, now)


def find_recent(query):
    """The newest cached mail from the person named in query (name or address), or None."""
    q = reglas.norm(query)
    if not q:
        return None
    with app.MAIL.lock:
        items = sorted(app.MAIL.items, key=lambda m: m.get("date") or "", reverse=True)
    if "@" in q:
        exact = next((m for m in items if m.get("from") == q), None)
        if exact:
            return exact
    words = [w for w in q.split() if len(w) >= 3]
    for m in items:
        name, addr = reglas.norm(m.get("name") or ""), m.get("from", "")
        if q in (addr, name) or (name and (q in name or name in q)):
            return m
        if words and name and all(w in name for w in words):
            return m
    return reglas.best_match(q, items, key=lambda m: m.get("name") or m.get("from", ""), threshold=0.72)


@action("reply_mail", confirm=True)
def reply_mail(intent):
    """Answers by mail the contact named in the order (or the address itself); asks first (confirm=True)."""
    creds = mail_credentials()
    if not creds:
        return correo.NOT_CONFIGURED
    to, text = (intent.get("destinatario") or "").strip(), (intent.get("texto") or "").strip()
    if not to or not text:
        return "Me falta a quién o qué responder."
    match = find_recent(to)
    if match:
        address, subject = match["from"], match.get("subject") or ""
        mid = (match.get("id") or "").strip()
        reply_to = mid if re.fullmatch(r"<[^<>@\s]+@[^<>@\s]+>", mid) else None
    elif re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", to):
        address, subject, reply_to = to, "Mensaje de Jarvis", None
    else:
        return "No encuentro un correo reciente de %s." % to
    if subject and not re.match(r"^(re|resp)\s*:", subject, re.I):
        subject = "Re: " + subject
    try:
        envio.send_reply(creds[0], creds[1], address, subject, text, in_reply_to=reply_to)
    except correo.MailError as exc:
        return "No he podido enviar el correo: %s" % (correo.ERRORS.get(exc.kind) or str(exc))
    return "Correo enviado a %s." % ((match.get("name") if match else "") or address)


@action("send_mail", confirm=True)
def send_mail(intent):
    """A new email (not a reply): to an address or to someone already in the mailbox; asks first (confirm=True)."""
    creds = mail_credentials()
    if not creds:
        return correo.NOT_CONFIGURED
    to = (intent.get("destinatario") or "").strip()
    subject = " ".join((intent.get("asunto") or "").split())[:150]
    text = (intent.get("texto") or "").strip()
    if not to or not text:
        return "Me falta a quién o qué escribir."
    match = find_recent(to)
    if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", to):
        address = to
    elif match:
        address = match["from"]
    else:
        return "No encuentro la dirección de %s: dime su correo o que te escriba antes." % to
    try:
        envio.send_reply(creds[0], creds[1], address, subject or "Mensaje de Jarvis", text)
    except correo.MailError as exc:
        return "No he podido enviar el correo: %s" % (correo.ERRORS.get(exc.kind) or str(exc))
    return "Correo enviado a %s." % ((match.get("name") if match else "") or address)
