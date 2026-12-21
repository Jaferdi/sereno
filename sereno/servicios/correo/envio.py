"""Sending a reply from Gmail over SMTP, with the same app password that reads the inbox.

Only replies: the panel always asks before sending, and nothing is ever sent without the user's yes. The message is
threaded to the original (In-Reply-To) when its Message-ID is known, so Gmail shows it as part of the conversation."""
import email.message
import email.utils
import smtplib

from sereno.servicios.correo import comun


def build(user, to, subject, body, in_reply_to=None):
    """The RFC 822 reply; user = the Gmail address (From). in_reply_to = the original's Message-ID, if known."""
    msg = email.message.EmailMessage()
    msg["From"] = user
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["Message-ID"] = email.utils.make_msgid(domain=user.split("@")[-1] or "localhost")
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    msg.set_content(body)
    return msg


def send_reply(user, password, to, subject, body, in_reply_to=None, smtp=smtplib.SMTP_SSL, host="smtp.gmail.com",
               port=465, timeout=12):
    """Sends the reply; raises comun.MailError("envio" | "auth" | "red", detail)."""
    msg = build(user, to, subject, body, in_reply_to)
    try:
        with smtp(host, port, timeout=timeout) as conn:
            try:
                conn.login(user, password)
            except smtplib.SMTPAuthenticationError as exc:
                raise comun.MailError("auth", str(exc))
            conn.send_message(msg)
    except comun.MailError:
        raise
    except smtplib.SMTPException as exc:
        raise comun.MailError("envio", str(exc))
    except OSError as exc:
        raise comun.MailError("red", str(exc))
    return msg["Message-ID"]
