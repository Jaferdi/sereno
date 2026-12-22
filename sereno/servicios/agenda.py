"""Morning briefing: today's calendar (iCloud ICS), yesterday's unticked daily minimums and today's priorities.
The ICS logic is a port of the desktop widget's ics.ps1 and the minimums come from its habits.ps1, read as is, so the
widget stays the only place where they are defined. Everything here is read-only."""
import calendar
import csv
import datetime
import os
import re
import threading
import time
import urllib.request


WIDGET = os.path.join(os.path.expanduser("~"), "dev", "Personal", ".local", "widget")
DAILY_LOG = os.path.join(os.path.expanduser("~"), "dev", "Personal", "DAILY_LOG.md")
MAX_CHARS = 600  # Kokoro reads ~18 characters/s: this keeps the briefing near 33 s, under the 40 s asked for.

DAY_NAMES = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
HOURS = ["doce", "una", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve", "diez", "once"]


# ---------------------------------------------------------------- ICS

def _zone(params):
    """The ZoneInfo named by a TZID parameter, or None (no TZID, or a name the tz database does not know, such as
    Outlook's "(UTC+01:00) Madrid": those stay as local time, as before)."""
    m = re.search(r';TZID=("[^"]*"|[^;:]*)', params, re.I)
    if not m:
        return None
    name = m.group(1).strip('"').strip()
    try:
        import zoneinfo
        return zoneinfo.ZoneInfo(name)
    except Exception:
        return None


def _ics_date(params, value):
    """(naive datetime, all_day, utc). A TZID time is converted to this PC's local time: an invitation at 10:00
    Europe/London used to be announced at 10:00 Madrid time."""
    value = value.strip()
    if re.search(r"VALUE=DATE(?!-)", params) or len(value) == 8:
        return datetime.datetime.strptime(value, "%Y%m%d"), True, False
    if value.endswith("Z"):
        return datetime.datetime.strptime(value, "%Y%m%dT%H%M%SZ"), False, True
    naive = datetime.datetime.strptime(value, "%Y%m%dT%H%M%S")
    zone = _zone(params)
    if zone is not None:
        return naive.replace(tzinfo=zone).astimezone().replace(tzinfo=None), False, False
    # Floating time: local, like the widget.
    return naive, False, False


def _duration(value):
    """RFC 5545 DURATION ("PT1H30M", "P1D", "P2W") as a timedelta."""
    m = re.fullmatch(r"([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value.strip())
    if not m:
        raise ValueError("DURATION no válida: %s" % value)
    sign, w, d, h, mi, sec = m.groups()
    delta = datetime.timedelta(weeks=int(w or 0), days=int(d or 0), hours=int(h or 0), minutes=int(mi or 0),
                               seconds=int(sec or 0))
    return -delta if sign == "-" else delta


def _to_local(utc):
    return utc.replace(tzinfo=datetime.timezone.utc).astimezone().replace(tzinfo=None)


def _local(d):
    return _to_local(d[0]) if d[2] else d[0]


def _unescape(text):
    return re.sub(r"\\(.)", lambda m: " " if m.group(1) in "nN" else m.group(1), text)


def read_events(text):
    events, cur, alarm = [], None, False
    for line in re.split(r"\r?\n", re.sub(r"\r?\n[ \t]", "", text)):
        if line == "BEGIN:VEVENT":
            cur = {"ex": set()}
            continue
        if cur is None:
            continue
        if line == "END:VEVENT":
            if not cur.get("broken"):
                events.append(cur)
            cur = None
            continue
        if line in ("BEGIN:VALARM", "END:VALARM"):
            alarm = line == "BEGIN:VALARM"
            continue
        # Parameter values may be quoted and hold colons: DTSTART;TZID="(UTC+01:00) Madrid":2026... (Outlook).
        m = re.match(r'^([^:;]+)((?:;(?:"[^"]*"|[^:;"])*)*):(.*)$', line)
        if alarm or not m:
            continue
        name, params, value = m.group(1).upper(), m.group(2), m.group(3)
        try:
            _read_property(cur, name, params, value)
        except (ValueError, KeyError):
            # One badly written event is skipped instead of taking the whole briefing down.
            cur["broken"] = True
    return events


def _read_property(cur, name, params, value):
    if name == "UID":
        cur["uid"] = value
    elif name == "SUMMARY":
        cur["summary"] = _unescape(value)
    elif name == "STATUS":
        cur["status"] = value.upper()
    elif name == "DTSTART":
        cur["start"] = _ics_date(params, value)
    elif name == "DTEND":
        cur["end"] = _ics_date(params, value)
    elif name == "DURATION":
        cur["duration"] = _duration(value)
    elif name == "RECURRENCE-ID":
        cur["recid"] = _ics_date(params, value)
    elif name == "EXDATE":
        cur["ex"].update(_local(_ics_date(params, x)) for x in value.split(",") if x.strip())
    elif name == "RRULE":
        rule = {k.upper(): v for k, v in (kv.split("=", 1) for kv in value.split(";") if "=" in kv)}
        # Checked now so a bad UNTIL or COUNT skips this event here rather than failing the whole day later.
        int(rule.get("COUNT") or 0), int(rule.get("INTERVAL") or 1)
        if rule.get("UNTIL"):
            _ics_date("", rule["UNTIL"])
        cur["rule"] = rule


WEEKDAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
LIMITS = {"DAILY": 20000, "WEEKLY": 5000, "MONTHLY": 2000, "YEARLY": 300}


def _ints(text):
    return [int(x) for x in (text or "").split(",") if x.strip().lstrip("+-").isdigit()]


def _bydays(text):
    """"2TU,-1FR,MO" -> [(2, 1), (-1, 4), (None, 0)]."""
    out = []
    for part in (text or "").split(","):
        m = re.fullmatch(r"\s*([+-]?\d+)?([A-Za-z]{2})\s*", part)
        if m and m.group(2).upper() in WEEKDAYS:
            out.append((int(m.group(1)) if m.group(1) else None, WEEKDAYS[m.group(2).upper()]))
    return out


def _in_month(year, month, days, monthdays):
    """Days of one month that match BYDAY (with "2TU"/"-1FR" ordinals) and BYMONTHDAY (negative from the end)."""
    last = calendar.monthrange(year, month)[1]
    all_days = [datetime.date(year, month, d) for d in range(1, last + 1)]
    found = None
    if monthdays:
        found = {datetime.date(year, month, d if d > 0 else last + 1 + d) for d in monthdays
                 if 1 <= (d if d > 0 else last + 1 + d) <= last}
    if days:
        picked = set()
        for nth, wd in days:
            same = [d for d in all_days if d.weekday() == wd]
            if nth is None:
                picked.update(same)
            elif -len(same) <= nth <= len(same) and nth != 0:
                picked.add(same[nth - 1] if nth > 0 else same[nth])
        found = picked if found is None else found & picked
    return found


def _occurrences(start, rule):
    """Start datetimes of a recurring event, in order. Handles FREQ DAILY/WEEKLY/MONTHLY/YEARLY with INTERVAL, BYDAY
    (ordinals too: the second Tuesday), BYMONTHDAY, BYMONTH, BYSETPOS and WKST. A plain monthly/yearly rule on a day
    a month lacks (the 31st, 29 February) is clamped to the month's last day, as the desktop widget does; with an
    explicit BYMONTHDAY the missing days are skipped, as RFC 5545 says."""
    if not rule:
        yield start
        return
    freq = (rule.get("FREQ") or "").upper()
    if freq not in LIMITS:
        yield start  # HOURLY and the like: at least the first one, instead of the event vanishing
        return
    step = max(1, int(rule.get("INTERVAL") or 1))
    days, monthdays = _bydays(rule.get("BYDAY")), _ints(rule.get("BYMONTHDAY"))
    months, setpos = _ints(rule.get("BYMONTH")), _ints(rule.get("BYSETPOS"))
    wkst = WEEKDAYS.get((rule.get("WKST") or "MO").upper(), 0)
    first = start.date()
    time_of_day = start - datetime.datetime.combine(first, datetime.time())
    for k in range(LIMITS[freq]):
        if freq == "DAILY":
            d = first + datetime.timedelta(days=step * k)
            dates = [d] if (not months or d.month in months) and (not monthdays or d.day in monthdays) and (
                not days or d.weekday() in {wd for _, wd in days}) else []
        elif freq == "WEEKLY":
            week = first - datetime.timedelta(days=(first.weekday() - wkst) % 7) + datetime.timedelta(weeks=step * k)
            wds = sorted({wd for _, wd in days} or {first.weekday()}, key=lambda wd: (wd - wkst) % 7)
            dates = [week + datetime.timedelta(days=(wd - wkst) % 7) for wd in wds]
            dates = [d for d in dates if not months or d.month in months]
        elif freq == "MONTHLY":
            y, m = divmod(first.month - 1 + step * k, 12)
            y, m = first.year + y, m + 1
            if months and m not in months:
                continue
            found = _in_month(y, m, days, monthdays)
            if found is None:
                found = {datetime.date(y, m, min(first.day, calendar.monthrange(y, m)[1]))}
            dates = sorted(found)
        else:  # YEARLY
            y = first.year + step * k
            found = set()
            for m in months or [first.month]:
                if not days and not monthdays:
                    found.add(datetime.date(y, m, min(first.day, calendar.monthrange(y, m)[1])))
                elif days and not months and not monthdays and any(n for n, _ in days):
                    # "20MO" with no BYMONTH counts within the year.
                    for nth, wd in days:
                        same = [datetime.date(y, mm, dd) for mm in range(1, 13)
                                for dd in range(1, calendar.monthrange(y, mm)[1] + 1)
                                if datetime.date(y, mm, dd).weekday() == wd]
                        if nth is None:
                            found.update(same)
                        elif nth and -len(same) <= nth <= len(same):
                            found.add(same[nth - 1] if nth > 0 else same[nth])
                    break
                else:
                    found |= _in_month(y, m, days, monthdays) or set()
            dates = sorted(found)
        if setpos:
            dates = sorted({dates[p - 1 if p > 0 else p] for p in setpos if p and -len(dates) <= p <= len(dates)})
        for d in dates:
            yield datetime.datetime.combine(d, datetime.time()) + time_of_day


def day_events(text, day):
    """Events of that day (date), all-day ones first, then by start: [{title, all_day, start, end}]."""
    day_start = datetime.datetime.combine(day, datetime.time())
    day_end = day_start + datetime.timedelta(days=1)
    events = read_events(text)
    overrides = {(e.get("uid"), _local(e["recid"])) for e in events if e.get("recid")}
    out = []
    for ev in events:
        if not ev.get("start") or ev.get("status") == "CANCELLED":
            continue
        s, all_day, utc = ev["start"]
        loc_start = _local(ev["start"])
        if ev.get("end"):
            dur = _local(ev["end"]) - loc_start
        elif ev.get("duration"):
            dur = ev["duration"]  # DURATION instead of DTEND: was taken as zero length and hidden once started
        else:
            dur = datetime.timedelta(days=1) if all_day else datetime.timedelta()
        rule = ev.get("rule")
        limit = int(rule["COUNT"]) if rule and rule.get("COUNT") else 0
        until = None
        if rule and rule.get("UNTIL"):
            u = _ics_date("", rule["UNTIL"])
            if u[1]:
                until = u[0] + datetime.timedelta(days=1) - datetime.timedelta(microseconds=1)
            elif utc:
                # UTC events are expanded in UTC, so a local UNTIL is converted to compare like with like.
                until = u[0] if u[2] else u[0].astimezone(datetime.timezone.utc).replace(tzinfo=None)
            else:
                until = _to_local(u[0]) if u[2] else u[0]
        n = 0
        for c in _occurrences(s, rule):
            if c < s:
                continue
            if until and c > until:
                break
            if limit and n >= limit:
                break
            n += 1
            loc = _to_local(c) if utc else c
            if loc >= day_end:
                break
            if loc in ev["ex"]:
                continue
            if not ev.get("recid") and (ev.get("uid"), loc) in overrides:
                continue
            if loc >= day_start or loc + dur > day_start:
                out.append({"title": ev.get("summary") or "", "all_day": all_day, "start": loc, "end": loc + dur})
    return sorted(out, key=lambda e: (not e["all_day"], e["start"], e["title"]))


def calendar_urls(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            lines = [ln.strip() for ln in f]
    except OSError:
        return []
    return [re.sub(r"^webcal://", "https://", ln, flags=re.I) for ln in lines
            if ln and not ln.startswith("#") and not ln.startswith("PEGA_AQUI")]


def fetch(url, cache, fallback=None, tries=3, timeout=6, wait=1.0, opener=urllib.request.urlopen):
    """(text, fresh). iCloud answers 404 now and then for a published calendar that is fine: retry, then fall back to
    our last good copy, then to the widget's. (None, False) when there is nothing at all."""
    for attempt in range(tries):
        try:
            with opener(url, timeout=timeout) as resp:
                text = resp.read().decode("utf-8", "replace")
            if "BEGIN:VCALENDAR" in text:
                tmp = "%s.%d.tmp" % (cache, threading.get_ident())  # two downloads of one feed must not share it
                with open(tmp, "w", encoding="utf-8", newline="") as f:
                    f.write(text)
                os.replace(tmp, cache)
                return text, True
        except Exception:
            pass
        if attempt < tries - 1:
            time.sleep(wait * (attempt + 1))
    for path in (cache, fallback):
        if path and os.path.exists(path):
            with open(path, encoding="utf-8", errors="replace") as f:
                return f.read(), False
    return None, False


# ---------------------------------------------------------------- daily minimums (habits.ps1 / habitos.csv)

def _ps_string(expr):
    """Evaluates the only kind of PowerShell string habits.ps1 uses: 'quoted' pieces and [char]0xNN joined by +."""
    out = []
    for piece in re.split(r"\s*\+\s*", expr.strip()):
        m = re.fullmatch(r"'((?:[^']|'')*)'", piece)
        if m:
            out.append(m.group(1).replace("''", "'"))
            continue
        m = re.fullmatch(r"\[char\](0x[0-9a-fA-F]+|\d+)", piece)
        if not m:
            raise ValueError("no entiendo %r en habits.ps1" % piece)
        out.append(chr(int(m.group(1), 0)))
    return "".join(out)


def _ps_days(expr):
    days = set()
    for part in expr.split(","):
        m = re.fullmatch(r"\s*(\d)\s*(?:\.\.\s*(\d)\s*)?", part)
        if not m:
            raise ValueError("no entiendo los días %r en habits.ps1" % expr)
        days.update(range(int(m.group(1)), int(m.group(2) or m.group(1)) + 1))
    return days


def habit_rules(ps1_text):
    """[(name, {DayOfWeek numbers, Sunday = 0})] in the widget's order."""
    rules = [(_ps_string(m.group(1)), _ps_days(m.group(2)))
             for m in re.finditer(r"@\{\s*Name\s*=\s*(.+?)\s*;\s*Days\s*=\s*([\d.,\s]+?)\s*\}", ps1_text)]
    if not rules:
        raise ValueError("no hay reglas en habits.ps1")
    return rules


def habits_for(rules, day):
    dow = (day.weekday() + 1) % 7
    return [name for name, days in rules if dow in days]


def habits_marked(path, day):
    """{habit: done} for that day; empty when nothing was ticked or unticked (or there is no file yet)."""
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
    except OSError:
        return {}
    wanted = day.strftime("%Y-%m-%d")
    return {r["habito"]: r.get("hecho") == "1" for r in rows if r.get("fecha") == wanted}


# ---------------------------------------------------------------- DAILY_LOG.md

def _entry_date(heading):
    m = re.search(r"(\d{1,2})\s+(\w{3})\w*\.?\s+(\d{4})", heading)
    if not m or m.group(2).lower() not in MONTHS:
        return None
    try:
        return datetime.date(int(m.group(3)), MONTHS.index(m.group(2).lower()) + 1, int(m.group(1)))
    except ValueError:
        return None


def _items(block):
    items = []
    for line in block:
        line = line.strip()
        if not line:
            if items:
                break
            continue
        m = re.match(r"^(?:\d+[.)]|[-*])\s+(.+)$", line)
        if not m:
            break
        items.append(m.group(1))
    return items


def _inline(value):
    value = value.strip()
    if not value or value in ("—", "-", "…"):
        return []
    parts = [p.strip(" .;") for p in re.split(r"\s*\d+\)\s*", value) if p.strip(" .;")]
    return [p for p in parts if p not in ("—", "…")]


def priorities(log_text, today):
    """Today's priorities from the latest DAILY_LOG entry: its own list if the entry is today's, yesterday's
    "Prioridades de mañana" otherwise; nothing if the last entry is older (stale priorities would mislead)."""
    entries = []
    for m in re.finditer(r"^## (.+)$", log_text, re.M):
        when = _entry_date(m.group(1))
        if when:
            end = log_text.find("\n## ", m.end())
            entries.append((when, log_text[m.end():end if end != -1 else len(log_text)].splitlines()))
    if not entries:
        return []
    when, lines = max(entries, key=lambda e: e[0])
    if when == today:
        for i, line in enumerate(lines):
            s = line.strip()
            if re.match(r"^\**Prioridades\**\s*$", s):
                return _items(lines[i + 1:])
            m = re.match(r"^\**Prioridades\**\s*:\s*(.*)$", s)
            if m:
                return _inline(m.group(1)) or _items(lines[i + 1:])
        return []
    if when == today - datetime.timedelta(days=1):
        for i, line in enumerate(lines):
            m = re.match(r"^\**Prioridades de mañana\**\s*:\s*(.*)$", line.strip())
            if m:
                return _inline(m.group(1)) or _items(lines[i + 1:])
    return []


# ---------------------------------------------------------------- spoken text

def spoken_time(t):
    h, m = t.hour, t.minute
    if m == 45:
        h, tail = h + 1, " menos cuarto"
    else:
        tail = {0: "", 15: " y cuarto", 30: " y media"}.get(m, " y %d" % m)
    h %= 24
    word = HOURS[h % 12]
    head = "a la" if h % 12 == 1 else "a las"
    if h >= 21 or h == 0:
        period = " de la noche"
    elif h >= 13:
        period = " de la tarde"
    elif h < 7:
        period = " de la madrugada"
    else:
        period = ""
    return "%s %s%s%s" % (head, word, tail, period)


def speakable(text):
    """Turns what reads fine on screen into what Kokoro says well."""
    # Only real times: "98:95" in a mail subject (a score) raised here and took the whole morning briefing down.
    text = re.sub(r"\b([01]?\d|2[0-3]):([0-5]\d)\b",
                  lambda m: spoken_time(datetime.time(int(m.group(1)), int(m.group(2)))), text)
    text = re.sub(r"\b(\d+(?:,\d+)?)\s*L\b", r"\1 litros", text)
    text = re.sub(r"\b(\d+)-(\d+)\s*min\b", r"\1 a \2 minutos", text)
    text = re.sub(r"\bmin\b", "minutos", text)
    text = text.replace(" + ", " y ").replace("&", "y")
    return re.sub(r"\s+", " ", text).strip(" .")


def _habit_label(name):
    return speakable(re.sub(r"^\d{1,2}:\d{2}\s+", "", name)).replace(": ", ", ")


def _lower_first(text):
    """"Llamar a la DGT" -> "llamar a la DGT"; an acronym ("DGT") stays as it is."""
    return text[0].lower() + text[1:] if len(text) > 1 and text[1].islower() else text


def _join(items):
    return items[0] if len(items) == 1 else "%s y %s" % (", ".join(items[:-1]), items[-1])


def _pick(options, today):
    return options[today.toordinal() % len(options)]


def _greeting(now):
    return "Buenos días" if now.hour < 14 else "Buenas tardes" if now.hour < 21 else "Buenas noches"


def compose(now, events, habits_today, done_today, yesterday_habits, yesterday_marked, prios, calendar_note="",
            mail_note=""):
    """events: today's calendar; habits_today / yesterday_habits: names from habits.ps1; *_marked: {name: done}."""
    today = now.date()
    agenda = []  # (sort time, all_day, spoken text)
    for e in events:
        if e["all_day"]:
            agenda.append((datetime.time(0), True, _lower_first(speakable(e["title"]))))
        elif e["end"] > now or e["start"] >= now:
            when = "desde ayer" if e["start"].date() < today else spoken_time(e["start"])
            agenda.append((e["start"].time() if e["start"].date() == today else datetime.time(0), False,
                           "%s, %s" % (when, speakable(e["title"]))))
    for name in habits_today:
        m = re.match(r"^(\d{1,2}):(\d{2})\s+", name)
        if not m or done_today.get(name):
            continue
        at = datetime.time(int(m.group(1)), int(m.group(2)))
        if datetime.datetime.combine(today, at) + datetime.timedelta(minutes=30) > now:
            agenda.append((at, False, "%s, %s" % (spoken_time(at), _habit_label(name))))
    agenda.sort(key=lambda a: (not a[1], a[0]))

    skipped = []
    if not yesterday_habits:
        past = ""
    elif not yesterday_marked:
        past = _pick(["Ayer no marcaste ni un mínimo: o no hiciste nada o no lo apuntaste, y no sé qué es peor.",
                      "De ayer no consta ni un mínimo marcado. Lo dejo a tu conciencia."], today)
    else:
        skipped = [h for h in yesterday_habits if not yesterday_marked.get(h)]
        labels = [_habit_label(h) for h in skipped]
        if not skipped:
            past = "Ayer cumpliste todos los mínimos. No te acostumbres."
        elif len(skipped) <= 3:
            past = "Ayer esquivaste con bastante elegancia: %s." % _join(labels)
        else:
            past = "Ayer esquivaste %d de %d mínimos, entre ellos %s." % (len(skipped), len(yesterday_habits),
                                                                          _join(labels[:2]))

    if prios:
        start = "Yo empezaría por %s, antes de que se te ocurra algo más urgente." % _lower_first(speakable(prios[0]))
        rest = [_lower_first(speakable(p)) for p in prios[1:3]]
        if rest:
            start += " Después, %s." % _join(rest)
    elif agenda and agenda[0][1]:
        start = "Yo empezaría por %s; esas cosas no se hacen solas." % agenda[0][2]
    elif agenda:
        start = "Lo primero es %s; yo no lo retrasaría." % agenda[0][2]
    elif skipped:
        start = "Yo empezaría por recuperar %s." % _lower_first(_habit_label(skipped[0]))
    else:
        start = "Por dónde empezar lo decides tú; yo solo trabajo aquí."

    head = "%s. Hoy es %s %d." % (_greeting(now), DAY_NAMES[today.weekday()], today.day)

    def build(n):
        shown = agenda[:n]
        untimed = [t for _, all_day, t in shown if all_day]
        timed = "; ".join(t for _, all_day, t in shown if not all_day)
        plan = []
        if untimed:
            plan.append("Sin hora: %s." % _join(untimed))
        if timed:
            plan.append(timed[0].upper() + timed[1:] + ".")
        if len(agenda) > n:
            plan.append("Y %d cosas más." % (len(agenda) - n))
        if not agenda:
            plan.append(_pick(["Agenda vacía. Sospechosamente libre.",
                               "No tienes nada apuntado, lo cual no es lo mismo que no tener nada que hacer."], today))
        elif len(agenda) >= 6:
            plan.append("Un día ligerito.")
        return " ".join(p for p in [head, calendar_note] + plan + [mail_note, past, start] if p)

    n = len(agenda)
    text = build(n)
    while len(text) > MAX_CHARS and n > 1:
        n -= 1
        text = build(n)
    return text


def briefing(widget_dir=WIDGET, daily_log=DAILY_LOG, cache_dir=".", now=None, fetcher=fetch, mail_note=""):
    now = now or datetime.datetime.now()
    today, yesterday = now.date(), now.date() - datetime.timedelta(days=1)
    note, texts = "", []
    urls = calendar_urls(os.path.join(widget_dir, "config.txt"))
    for i, url in enumerate(urls):
        text, fresh = fetcher(url, os.path.join(cache_dir, "agenda-%d.ics" % i),
                              os.path.join(widget_dir, "cache-%d.ics" % i))
        if text:
            texts.append(text)
        if not fresh:
            note = ("iCloud no contesta, así que tiro de la copia guardada." if text
                    else "iCloud no contesta y no tengo copia del calendario.")
    if not urls:
        note = "No tengo el calendario configurado."
    events = day_events("\n".join(texts), today) if texts else []
    try:
        with open(os.path.join(widget_dir, "habits.ps1"), encoding="utf-8-sig") as f:
            rules = habit_rules(f.read())
    except (OSError, ValueError):
        rules = []
    csv_path = os.path.join(widget_dir, "habitos.csv")
    try:
        with open(daily_log, encoding="utf-8-sig") as f:
            prios = priorities(f.read(), today)
    except OSError:
        prios = []
    return compose(now, events, habits_for(rules, today), habits_marked(csv_path, today),
                   habits_for(rules, yesterday), habits_marked(csv_path, yesterday), prios, note,
                   mail_note)
