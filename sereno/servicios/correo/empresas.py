"""Which company and position a mail is about, and when it was sent."""
import datetime
import re

from sereno.servicios.correo import clasificacion, comun


# ---------------------------------------------------------------- companies and dates

GENERIC_DOMAINS = {"gmail", "googlemail", "outlook", "hotmail", "yahoo", "icloud", "live", "msn", "proton", "protonmail"}
PLATFORMS = {"viterbit", "viterbit-mail", "smartrecruiters", "linkedin", "greenhouse", "lever", "workday",
             "teamtailor", "personio", "infojobs", "recruitee", "jobtoolz"}
GENDER = re.compile(r"\s*\(\s*[mfdxw]\s*/\s*[mfdxw](?:\s*/\s*[mfdxw])?\s*\)", re.I)
NAME = r"([A-ZÁÉÍÓÚÑ][\w.&\-]*(?: (?:[A-ZÁÉÍÓÚÑ][\w.&\-]*|de|del)){0,3})"


def when(msg):
    """Message date as a naive local datetime."""
    try:
        d = datetime.datetime.fromisoformat((msg.get("date") or "").replace("Z", "+00:00"))
    except ValueError:
        return datetime.datetime.min
    try:
        return d.astimezone().replace(tzinfo=None) if d.tzinfo else d
    except (OSError, OverflowError, ValueError):
        return datetime.datetime.min  # Windows' localtime() refuses dates before 1970 (spam with "Date: 1969")


def _day(msg):
    d = when(msg)
    return "" if d == datetime.datetime.min else d.date().isoformat()


def _title(text):
    return text.strip(" .:-") if text else None


def _tidy_position(text):
    return _title(GENDER.sub("", comun.clean(text or ""))) or None


def _company_words(name):
    t = comun._n(name)
    t = re.sub(r"\b(s\.?l\.?u?\.?|s\.?a\.?|iberia|group|grupo|spain|espana)(?=\W|$)", " ", t)
    return re.findall(r"[a-z0-9]+", t) or re.findall(r"[a-z0-9]+", comun._n(name))


def company_key(name):
    return "".join(_company_words(name))


def same_company(a, b):
    """Equal keys, or the words of one start the other ("Cívica" / "Cívica Soft", but not "Meta" / "Metadata")."""
    wa, wb = _company_words(a), _company_words(b)
    short, long = sorted((wa, wb), key=len)
    return "".join(wa) == "".join(wb) or (len("".join(short)) >= 4 and long[:len(short)] == short)


def _domain_name(address):
    labels = address.partition("@")[2].lower().split(".")
    base = labels[-2] if len(labels) >= 2 else labels[0]
    if base in ("com", "co", "org", "net") and len(labels) >= 3:
        base = labels[-3]
    return base.split("-")[0].capitalize()


PARTICLES = {"de", "del", "la", "las", "los", "di", "da", "van", "der", "von"}


def _person_name(msg):
    """First name of a human sender, or None for mailboxes and robots."""
    name = (msg.get("name") or "").strip()
    if not name or clasificacion.GENERIC_NAME.search(name) or re.search(r"\d", name) or clasificacion.is_automated(msg):
        return None
    words = (name.partition(",")[2] or name).split()  # "Apellidos, Nombre"
    first = next((w for w in words if w.lower() not in PARTICLES), None)
    if not first:
        return None
    return first.capitalize() if first.isupper() or first.islower() else first


def _sender_company(msg):
    address = (msg.get("from") or "")
    local, _, domain = address.partition("@")
    base = _domain_name(address)
    name = (msg.get("name") or "").strip()
    if _person_name(msg) is None and name and not clasificacion.GENERIC_NAME.search(name) and not name.isupper():
        return name
    if base.lower() in PLATFORMS and "+" in local:
        return local.partition("+")[2].split("+")[0].capitalize()
    if base.lower() in GENERIC_DOMAINS or base.lower() in PLATFORMS:
        return None if _person_name(msg) else name or None
    return base


def _body_company(msg):
    text = msg.get("subject", "") + ". " + msg.get("body", "")
    for pattern in (r"formar parte de " + NAME, r"[Tt]alento de " + NAME, r"Desde " + NAME + r" agradecemos",
                    r"inter[eé]s en " + NAME + r"(?: y en| y | para)"):
        m = re.search(pattern, text)
        if m and m.group(1).lower() not in ("el", "la", "los", "las"):
            return m.group(1).strip()
    return None


def application_info(msg):
    """(company, position) of an application confirmation; either may be None."""
    subject, body = msg.get("subject", ""), msg.get("body", "")
    m = re.search(r"se ha enviado tu solicitud a (.+?)\.?$", subject, re.I)
    if m:
        return _title(m.group(1)), None
    m = re.search(r"tu solicitud para el puesto de (.+) en (.+?)\.?$", subject, re.I)
    if m:
        return _title(m.group(2)), _tidy_position(m.group(1))
    m = re.search(r"thank you for applying to (.+?)\.?$", subject, re.I)
    if m:
        puesto = re.search(r"en el puesto de (.+?)\.(?:\s|$)", body)
        return _title(m.group(1)), _tidy_position(puesto.group(1)) if puesto else None
    m = re.search(r"inscribirte a la posici[oó]n de (.+?) con (.+?)[!.]", body, re.I)
    if m:
        return _title(m.group(2)), _tidy_position(m.group(1))
    m = re.search(r"inscripci[oó]n correcta (?:portal web )?(.+)$", subject, re.I)
    if m:
        return _title(m.group(1)), None
    return _body_company(msg) or _sender_company(msg), None


def company_of(msg, analysis=None):
    return (analysis or {}).get("empresa") or _body_company(msg) or _sender_company(msg)


def _date_time(msg):
    text = msg.get("subject", "") + " " + msg.get("body", "")
    d = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", text)
    day = None
    if d:
        year = int(d.group(3)) + (2000 if len(d.group(3)) == 2 else 0)
        try:
            day = datetime.date(year, int(d.group(2)), int(d.group(1)))
        except ValueError:
            pass
    t = re.search(r"\b(\d{1,2}):(\d{2})\b", msg.get("body", ""))
    at = datetime.time(int(t.group(1)), int(t.group(2))) if t and int(t.group(1)) < 24 and int(t.group(2)) < 60 \
        else None
    return day, at
