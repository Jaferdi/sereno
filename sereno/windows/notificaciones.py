"""Reads the Windows notification centre (WhatsApp, Telegram, Discord, mail...) so Jarvis can say who wrote.

Windows keeps every toast in a local SQLite database; it is opened read-only, so nothing is marked as read or removed."""
import os
import re
import sqlite3
import time
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET


DB = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Windows\Notifications\wpndatabase.db")
APPS = (("whatsapp", "WhatsApp"), ("telegram", "Telegram"), ("discord", "Discord"), ("outlook", "Outlook"),
        ("windowscommunicationsapps", "Correo"), ("instagram", "Instagram"), ("messenger", "Messenger"),
        ("signal", "Signal"), ("phoneexperiencehost", "el móvil"), ("yourphone", "el móvil"), ("teams", "Teams"),
        ("slack", "Slack"), ("chrome", "Chrome"), ("msedge", "Edge"), ("helium", "Helium"), ("steam", "Steam"))
# People writing to you, worth a spoken heads-up. The rest (updates, antivirus...) is only read when asked.
MESSAGING = {"WhatsApp", "Telegram", "Discord", "Outlook", "Correo", "Instagram", "Messenger", "Signal", "el móvil",
             "Teams", "Slack"}
NOISE = ("windows.defender", "windows.system", "microsoft.windows.", "powertoys", "gamingapp", "xbox", "windowsupdate",
         "securityhealth", "onedrive", "nvidia", "amd", "radeon", "screensketch", "snippingtool", "screenclip")
UNREAD = re.compile(r"\s*(\d+)\s+mensajes?\s+no\s+le[ií]dos?\.?\s*$", re.I)
# WhatsApp's notice before it has fetched anything (its own texts, in both languages): there may be no message at all,
# and nobody to name.
UNKNOWN = re.compile(r"(you may have new messages|es posible que tengas nuevos mensajes)\W*$", re.I)
# Matched at the start of a word: a plain substring test made "TelegramDesktop" look like an AMD driver notice.
NOISE_RE = re.compile(r"(?<![a-z])(%s)" % "|".join(re.escape(n) for n in NOISE))


def app_name(aumid):
    low = (aumid or "").lower()
    for key, name in APPS:
        if key in low:
            return name
    base = re.sub(r"_[a-z0-9]{13}$", "", low.split("!")[0])
    return base.split(".")[-1].split("\\")[-1].replace(".exe", "").capitalize() or "una app"


def parse(payload):
    """Toast XML -> (title, body), or None when it carries no text."""
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8", "replace")
    try:
        root = ET.fromstring(re.sub(r"^<\?xml[^>]*\?>", "", payload.strip()))
    except ET.ParseError:
        return None
    texts = [" ".join(t.text.split()) for t in root.iter("text") if t.text and t.text.strip()]
    if not texts:
        return None
    return texts[0], " ".join(texts[1:])


def filetime_to_unix(ft):
    return ft / 1e7 - 11644473600


def read(path=DB, since=0.0):
    """Toasts in the notification centre, newest first: [{"app", "title", "body", "at"}]. since: unix time."""
    if not os.path.exists(path):
        return []
    db = sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(path.replace("\\", "/"), safe="/:"), uri=True, timeout=2)
    try:
        rows = db.execute("SELECT h.PrimaryId, n.Payload, n.ArrivalTime FROM Notification n "
                          "JOIN NotificationHandler h ON h.RecordId = n.HandlerId "
                          "WHERE n.Type = 'toast' ORDER BY n.ArrivalTime DESC LIMIT 200").fetchall()
    finally:
        db.close()
    out = []
    for aumid, payload, arrival in rows:
        at = filetime_to_unix(arrival or 0)
        if at <= since or NOISE_RE.search((aumid or "").lower()):
            continue
        text = parse(payload)
        if text:
            item = {"app": app_name(aumid), "title": clean(text[0]), "body": clean(text[1]), "at": at, "unread": 0}
            m = UNREAD.search(item["body"])
            if m:
                # WhatsApp appends "✉ 3 mensajes no leídos" to the last message; said as a count, not read out.
                item["unread"], item["body"] = int(m.group(1)), item["body"][:m.start()].strip()
            out.append(item)
    return out


def clean(text):
    """Drops emoji and pictographs: a voice reading "envelope" or "smiling face" is noise."""
    text = "".join(c for c in text if not (unicodedata.category(c) == "So" or 0x1F000 <= ord(c) <= 0x1FAFF
                                           or c in "‍️"))
    return " ".join(text.split())


def _ago(secs):
    mins = int(secs // 60)
    if mins < 1:
        return "ahora"
    if mins < 60:
        return "hace %d minuto%s" % (mins, "" if mins == 1 else "s")
    hours = mins // 60
    return "hace %d hora%s" % (hours, "" if hours == 1 else "s")


def _is_message(item):
    return item["app"] in MESSAGING and not UNKNOWN.match(item["title"])


def spoken_summary(items, now=None, limit=4):
    """Messages read out (who, where, when, what); other apps' notices only named, in one line."""
    now = now or time.time()
    msgs = [n for n in items if _is_message(n)]
    others = [n for n in items if not _is_message(n)]
    parts = []
    if msgs:
        parts.append("Tienes un mensaje." if len(msgs) == 1 else "Tienes %d mensajes." % len(msgs))
        for n in msgs[:limit]:
            body = n["body"] if len(n["body"]) <= 140 else n["body"][:137].rsplit(" ", 1)[0] + "…"
            line = "%s por %s, %s" % (n["title"], n["app"], _ago(now - n["at"]))
            line += (": " + body) if body else ""
            parts.append(line if line[-1] in ".?!…" else line + ".")
            if n["unread"] > 1:
                parts.append("Tienes %d sin leer." % n["unread"])
        if len(msgs) > limit:
            parts.append("Y %d más." % (len(msgs) - limit))
    else:
        parts.append("No tienes mensajes.")
    if others:
        apps = []
        for n in others:
            if n["app"] not in apps:
                apps.append(n["app"])
        parts.append("También hay %s de %s." % ("un aviso" if len(others) == 1 else "%d avisos" % len(others),
                                               " y ".join([", ".join(apps[:-1]), apps[-1]] if len(apps) > 1 else apps)))
    return " ".join(parts)


def heads_up(items):
    """Short spoken alert for new messages: who wrote and where, never the text (others may be in the room)."""
    msgs = [n for n in items if _is_message(n)]
    if not msgs:
        return None
    if len(msgs) == 1:
        return "Mensaje de %s por %s." % (msgs[0]["title"], msgs[0]["app"])
    senders = []
    for n in msgs:
        who = "%s por %s" % (n["title"], n["app"])
        if who not in senders:
            senders.append(who)
    return "Tienes %d mensajes nuevos: %s." % (len(msgs), ", ".join(senders[:3]))
