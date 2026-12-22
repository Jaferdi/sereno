"""Reading Gmail over IMAP, read-only (BODY.PEEK): credentials, headers, bodies and the search by days."""
import datetime
import email
import email.errors
import email.header
import email.policy
import email.utils
import html.parser
import imaplib
import json
import quopri
import re

from sereno import secretos
from sereno.servicios.correo import comun


# ---------------------------------------------------------------- credentials and IMAP

def load_credentials(path):
    """(user, app password) from data/correo.json, or None when it is missing or incomplete. The password may be
    plain (as the user wrote it) or protected with DPAPI by secretos.migrate."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = secretos.opened(json.load(f), ("clave_app",))
    except (OSError, ValueError):
        return None
    user, key = data.get("usuario"), data.get("clave_app")
    return (user.strip(), key.replace(" ", "")) if isinstance(user, str) and isinstance(key, str) and user and key \
        else None


def _decode(value):
    try:
        return comun.clean(str(email.header.make_header(email.header.decode_header(value or ""))))
    except (ValueError, LookupError, email.errors.HeaderParseError):
        # HeaderParseError is not a ValueError: one spam subject with broken base64 used to stop all mail fetching.
        return comun.clean(value)


class _Text(html.parser.HTMLParser):
    SKIP = ("script", "style", "head")
    BREAK = ("br", "p", "div", "tr", "li", "td", "h1", "h2", "h3")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in self.SKIP
        if tag in self.BREAK:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_to_text(source):
    parser = _Text()
    try:
        parser.feed(source)
        parser.close()
    except (ValueError, AssertionError):
        pass
    return comun.clean(" ".join(parser.parts))


def body_from_message(raw):
    """Readable text (text/plain, else the HTML without tags) of a whole RFC 822 message, up to MAX_BODY."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except (LookupError, ValueError, AttributeError):
        text = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
    if part.get_content_type() == "text/html":
        text = html_to_text(text)
    return comun.clean(text)[:comun.MAX_BODY]


def partial_body(raw):
    """Best effort on the first bytes of part 1 of a huge message: transfer encoding unknown, so only quoted-printable
    and HTML are undone."""
    if b"=3D" in raw or b"=\r\n" in raw:
        raw = quopri.decodestring(raw)
    text = raw.decode("utf-8", "replace")
    if re.search(r"<(html|body|div|p|table)\b", text, re.I):
        text = html_to_text(text)
    return comun.clean(text)[:comun.MAX_BODY]


def _flatten(data):
    """imaplib's FETCH answer -> (metadata text, literal bytes)."""
    meta, payload = [], b""
    for part in data or []:
        if isinstance(part, tuple):
            meta.append(part[0])
            payload += part[1]
        elif isinstance(part, bytes):
            meta.append(part)
    return b" ".join(meta).decode("latin-1"), payload


def _labels(meta):
    m = re.search(r"X-GM-LABELS \((.*?)\)(?: |$)", meta)
    if not m:
        return []
    found = re.findall(r'"((?:[^"\\]|\\.)*)"|(\S+)', m.group(1))
    return [(q or a).replace("\\\\", "").lstrip("\\").upper() for q, a in found]


def _iso(date_header):
    try:
        d = email.utils.parsedate_to_datetime(date_header)
    except (TypeError, ValueError, IndexError):
        return ""
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _search(conn, *criteria, strict=False):
    """UIDs found. Without strict a failure is an empty answer: only Gmail knows X-GM-RAW."""
    try:
        typ, data = conn.uid("SEARCH", None, *criteria)
        if typ != "OK":
            raise imaplib.IMAP4.error("SEARCH " + typ)
    except imaplib.IMAP4.error:
        if strict:
            raise
        return []
    return data[0].split() if data and data[0] else []


def _fetch_one(conn, uid, parts):
    typ, data = conn.uid("FETCH", uid, parts)
    if typ != "OK":
        raise imaplib.IMAP4.error("FETCH " + typ)
    return _flatten(data)


def fetch(user, password, days=3, imap=imaplib.IMAP4_SSL, host="imap.gmail.com", timeout=8, now=None, limit=80):
    """Inbox messages of the last days, newest first: [{id, from, name, subject, body, date, labels}].
    Read-only on purpose: EXAMINE-style select and BODY.PEEK only, so nothing is flagged as read."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    since = now - datetime.timedelta(days=days)
    conn = None
    try:
        conn = imap(host, timeout=timeout)
        try:
            conn.login(user, password)
        except imaplib.IMAP4.error as exc:
            raise comun.MailError("auth", str(exc))
        typ, _ = conn.select("INBOX", readonly=True)
        if typ != "OK":
            raise comun.MailError("imap", "SELECT " + typ)
        uids = _search(conn, "SINCE", "%02d-%s-%d" % (since.day, comun.IMAP_MONTHS[since.month - 1], since.year),
                       strict=True)
        tabs = {}
        for tab in ("social", "promotions"):
            query = '"category:%s after:%s"' % (tab, since.strftime("%Y/%m/%d"))
            for uid in _search(conn, "X-GM-RAW", query):
                tabs.setdefault(uid, []).append("CATEGORY_" + tab.upper())
        out, with_labels = [], True
        for uid in uids[-limit:]:
            fields = "BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)]"
            try:
                try:
                    meta, head = _fetch_one(conn, uid, "(RFC822.SIZE %s%s)" % (
                        "X-GM-LABELS " if with_labels else "", fields))
                except imaplib.IMAP4.error:
                    if not with_labels:
                        raise
                    meta, head = _fetch_one(conn, uid, "(RFC822.SIZE %s)" % fields)
                    with_labels = False
            except imaplib.IMAP4.error:  # one message deleted meanwhile or unreadable: the rest still count
                continue
            headers = email.message_from_bytes(head)
            name, address = email.utils.parseaddr(headers.get("From", ""))
            address = address.lower()
            if address == user.lower():
                continue
            size = re.search(r"RFC822\.SIZE (\d+)", meta)
            try:
                if size and int(size.group(1)) >= comun.FULL_LIMIT:
                    body = partial_body(_fetch_one(conn, uid, "(BODY.PEEK[1]<0.%d>)" % comun.PARTIAL_BYTES)[1])
                else:
                    body = body_from_message(_fetch_one(conn, uid, "(BODY.PEEK[])")[1])
            except (imaplib.IMAP4.error, ValueError):
                body = ""
            subject = _decode(headers.get("Subject", ""))
            date = _iso(headers.get("Date", ""))
            out.append({"id": (headers.get("Message-ID") or "").strip() or "%s|%s|%s" % (address, subject, date),
                        "from": address, "name": _decode(name), "subject": subject, "body": body, "date": date,
                        "labels": _labels(meta) + tabs.get(uid, [])})
        out.sort(key=lambda m: m["date"], reverse=True)
        return out
    except comun.MailError:
        raise
    except imaplib.IMAP4.error as exc:
        raise comun.MailError("imap", str(exc))
    except (OSError, EOFError) as exc:
        raise comun.MailError("red", str(exc))
    finally:
        if conn is not None:
            try:
                conn.logout()
            except (imaplib.IMAP4.error, OSError, EOFError):
                pass
