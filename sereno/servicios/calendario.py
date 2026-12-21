"""Creates events in iCloud Calendar over CalDAV, with an app-specific password from appleid.apple.com.
Reading stays in agenda.py (the published ICS); this only writes, and only after the user says yes."""
import base64
import datetime
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET

from sereno import secretos
from sereno.asistente import reglas


ROOT = "https://caldav.icloud.com/"
NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav"}
WEEKDAYS = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
          "noviembre", "diciembre"]
SETUP = ("No tengo acceso a ningún calendario. Enlaza Google Calendar desde el navegador del PC en "
         "localhost:8800/google, o crea una contraseña específica de app de iCloud en appleid.apple.com y guárdala en "
         "data/icloud.json con usuario y clave_app.")


class CalendarError(Exception):
    pass


# ---------------------------------------------------------------- spoken dates

def _date(year, month, day):
    try:
        return datetime.date(year, month, day)
    except ValueError:
        return None


def parse_day(text, today):
    """The day the user said ("mañana", "el martes", "el 22 de diciembre", "2027-01-05"); None if not a day.
    A bare weekday or day number is the next one to come, never one already past."""
    text = reglas.numbers_to_digits(reglas.norm(text or ""))
    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", text)
    if m:
        return _date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2}|\d{4}))?\b", text) or re.search(
        r"\b(\d{1,2}) de (%s)(?: (?:de|del) (\d{4}))?\b" % "|".join(MONTHS), text)
    if m:
        month = int(m.group(2)) if m.group(2).isdigit() else MONTHS.index(m.group(2)) + 1
        if m.group(3):
            # A year the user said wins: "20/12/2027" used to land on this year's 20 December.
            year = int(m.group(3))
            return _date(year + 2000 if year < 100 else year, month, int(m.group(1)))
        day = _date(today.year, month, int(m.group(1)))
        if day and day < today:
            day = _date(today.year + 1, month, int(m.group(1)))
        return day
    m = re.search(r"\b(?:el|dia) (\d{1,2})\b", text) or re.fullmatch(r"(\d{1,2})", text)
    if m:
        n = int(m.group(1))
        year, month = today.year, today.month
        if n < today.day:
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        # The next month that has that day: on 31 January "el 30" is 30 March, not "no day" (30 February).
        for _ in range(12):
            day = _date(year, month, n)
            if day:
                return day
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return None
    if re.search(r"\bpasado manana\b", text):
        return today + datetime.timedelta(days=2)
    if re.search(r"\bmanana\b", text):
        return today + datetime.timedelta(days=1)
    if re.search(r"\bhoy\b", text):
        return today
    m = re.search(r"\b(%s)\b" % "|".join(WEEKDAYS), text)
    if m:
        ahead = (WEEKDAYS.index(m.group(1)) - today.weekday()) % 7 or 7
        return today + datetime.timedelta(days=ahead)
    return None


# ---------------------------------------------------------------- ICS

def _escape(text):
    return re.sub(r"([\\;,])", r"\\\1", text).replace("\n", "\\n")


def _fold(line):
    """RFC 5545 caps lines at 75 octets; a multi-byte character must not be split across the fold."""
    out, cur = [], ""
    for ch in line:
        limit = 75 if not out else 74
        if len((cur + ch).encode("utf-8")) > limit:
            out.append(cur)
            cur = ""
        cur += ch
    out.append(cur)
    return "\r\n ".join(out)


def _utc(dt):
    return dt.astimezone(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def build_ics(uid, title, start, minutes, stamp):
    """start: a date (all-day event) or a naive local datetime lasting `minutes`."""
    if isinstance(start, datetime.datetime):
        when = ["DTSTART:" + _utc(start), "DTEND:" + _utc(start + datetime.timedelta(minutes=minutes or 60))]
    else:
        when = ["DTSTART;VALUE=DATE:" + start.strftime("%Y%m%d"),
                "DTEND;VALUE=DATE:" + (start + datetime.timedelta(days=1)).strftime("%Y%m%d")]
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Sereno//ES", "BEGIN:VEVENT", "UID:" + uid,
             "DTSTAMP:" + _utc(stamp)] + when + ["SUMMARY:" + _escape(title), "END:VEVENT", "END:VCALENDAR"]
    return "".join(_fold(ln) + "\r\n" for ln in lines)


# ---------------------------------------------------------------- CalDAV

class Calendar:
    def __init__(self, creds_path, cache_path, opener=urllib.request.urlopen, timeout=10):
        self.creds_path, self.cache_path, self.opener, self.timeout = creds_path, cache_path, opener, timeout

    def _creds(self):
        try:
            with open(self.creds_path, encoding="utf-8-sig") as f:
                creds = secretos.opened(json.load(f), ("clave_app",))
            return creds["usuario"], creds["clave_app"], (creds.get("calendario") or "").lower()
        except (OSError, ValueError, KeyError):
            raise CalendarError(SETUP)

    def _request(self, method, url, body, headers):
        user, password, _ = self._creds()
        auth = base64.b64encode(("%s:%s" % (user, password)).encode()).decode()
        req = urllib.request.Request(url, data=body.encode("utf-8"), method=method,
                                     headers=dict(headers, Authorization="Basic " + auth))
        try:
            with self.opener(req, timeout=self.timeout) as resp:
                return resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                raise CalendarError("iCloud no acepta la contraseña de app de data/icloud.json.")
            if exc.code == 403:
                # A read-only or shared calendar also answers 403: it is not a wrong password.
                raise CalendarError("iCloud no me deja escribir en ese calendario (¿es compartido o de solo lectura?).")
            raise CalendarError("iCloud ha contestado %d." % exc.code)
        except OSError as exc:
            raise CalendarError("No llego a iCloud: %s" % exc)

    def _propfind(self, url, props, depth):
        body = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
                "<d:prop>%s</d:prop></d:propfind>" % props)
        text = self._request("PROPFIND", url, body, {"Depth": depth, "Content-Type": "application/xml"})
        try:
            return ET.fromstring(text)
        except ET.ParseError:
            raise CalendarError("iCloud ha devuelto una respuesta que no entiendo.")

    def _discover(self):
        tree = self._propfind(ROOT, "<d:current-user-principal/>", "0")
        href = tree.find(".//d:current-user-principal/d:href", NS)
        if href is None:
            raise CalendarError("No encuentro tu cuenta en iCloud.")
        principal = urllib.parse.urljoin(ROOT, href.text.strip())
        tree = self._propfind(principal, "<c:calendar-home-set/>", "0")
        href = tree.find(".//c:calendar-home-set/d:href", NS)
        if href is None:
            raise CalendarError("No encuentro tus calendarios en iCloud.")
        home = urllib.parse.urljoin(principal, href.text.strip())
        tree = self._propfind(home, "<d:displayname/><d:resourcetype/><c:supported-calendar-component-set/>", "1")
        wanted, found = self._creds()[2], []
        for resp in tree.findall("d:response", NS):
            if resp.find(".//d:resourcetype/c:calendar", NS) is None:
                continue
            comps = [c.get("name") for c in resp.findall(".//c:supported-calendar-component-set/c:comp", NS)]
            if comps and "VEVENT" not in comps:
                continue
            name = (resp.findtext(".//d:displayname", "", NS) or "").strip().lower()
            found.append((name, urllib.parse.urljoin(home, resp.findtext("d:href", "", NS).strip())))
        if not found:
            raise CalendarError("No tienes ningún calendario de iCloud donde apuntar eventos.")
        if not wanted:
            return found[0][1]
        # Exact name, else a close one ("casa" for "Casa 🏠"); a name that matches nothing is an error, not a silent
        # fall back to the first calendar, which may be someone else's shared one.
        match = next((url for name, url in found if name == wanted), None) or next(
            (url for name, url in found if name and (wanted in name or name in wanted)), None)
        if not match:
            raise CalendarError("No tienes ningún calendario de iCloud llamado «%s». Tienes: %s." % (
                wanted, ", ".join(name or "(sin nombre)" for name, _ in found)))
        return match

    def calendar_url(self):
        try:
            with open(self.cache_path, encoding="utf-8") as f:
                return json.load(f)["url"]
        except (OSError, ValueError, KeyError):
            pass
        url = self._discover()
        with open(self.cache_path, "w", encoding="utf-8") as f:
            json.dump({"url": url}, f)
        return url

    def create(self, title, day, at=None, minutes=60, now=None):
        """day: date; at: time or None for an all-day event. Returns the new event's UID."""
        uid = str(uuid.uuid4()).upper()
        start = datetime.datetime.combine(day, at) if at else day
        body = build_ics(uid, title, start, minutes, now or datetime.datetime.now())
        try:
            self._request("PUT", self.calendar_url() + uid + ".ics", body,
                          {"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"})
        except CalendarError:
            # The cached calendar may have been deleted or moved; look it up again next time.
            if os.path.exists(self.cache_path):
                os.remove(self.cache_path)
            raise
        return uid
