"""Writing events in Google Calendar (Calendar API v3), linked once from the panel with OAuth 2.0.

Google does not take app passwords for its calendar, so the link is OAuth for desktop apps: the user creates an OAuth
client ("Desktop app") in Google Cloud, pastes its ID and secret in the panel's /google page, and accepts in Google.
The redirect comes back to this PC (http://127.0.0.1:<port>/google/callback), with PKCE and a one-time state. Only
the refresh token and the client are kept, in data/google.json; the only scope asked for is calendar.events.
Reading the calendar for the briefing stays on the ICS address in agenda/config.txt, as before.
"""
import base64
import datetime
import hashlib
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from sereno import secretos
from sereno.servicios.calendario import CalendarError


SECRETS = ("client_secret", "refresh_token", "access_token")  # encrypted at rest with DPAPI (secretos.py)
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
EVENTS = "https://www.googleapis.com/calendar/v3/calendars/%s/events"
SCOPE = "https://www.googleapis.com/auth/calendar.events"
NOT_LINKED = ("No tengo acceso a tu Google Calendar. Enlázalo desde el navegador del PC en "
              "http://localhost:8800/google.")


class GoogleCalendar:
    def __init__(self, path, redirect_uri, opener=urllib.request.urlopen, calendar="primary"):
        self.path, self.redirect_uri, self.opener, self.calendar = path, redirect_uri, opener, calendar
        self.lock = threading.Lock()
        self.pending = {}
        self.access, self.expires = None, 0.0

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return secretos.opened(json.load(f), SECRETS)
        except (OSError, ValueError):
            return {}

    def _save(self, data):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(secretos.protected(data, SECRETS), f)
        os.replace(tmp, self.path)

    def linked(self):
        return bool(self._load().get("refresh_token"))

    # ---------- linking ----------
    def login_url(self, client_id, client_secret):
        """Google's consent page for this client. Nothing is saved until the user accepts (finish_login), so a wrong
        or foreign client cannot undo a working link."""
        client_id, client_secret = (client_id or "").strip(), (client_secret or "").strip()
        if not client_id.endswith(".apps.googleusercontent.com") or not client_secret:
            raise ValueError("Pega el ID de cliente (termina en .apps.googleusercontent.com) y su secreto, de un "
                             "cliente OAuth de tipo «App de escritorio» en console.cloud.google.com.")
        verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(16)
        self.pending = {"state": state, "verifier": verifier, "until": time.time() + 600,
                        "client_id": client_id, "client_secret": client_secret}
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return AUTH + "?" + urllib.parse.urlencode({
            "client_id": client_id, "redirect_uri": self.redirect_uri, "response_type": "code", "scope": SCOPE,
            "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
            # A refresh token, and asked for every time so a second link still gets one.
            "access_type": "offline", "prompt": "consent"})

    def finish_login(self, code, state):
        p = self.pending
        if not p or time.time() > p["until"] or not secrets.compare_digest(str(state or "").encode(),
                                                                            p["state"].encode()):
            raise ValueError("El enlace con Google ha caducado. Vuelve a empezar desde /google.")
        self.pending = {}
        tok = self._token({"grant_type": "authorization_code", "code": code, "redirect_uri": self.redirect_uri,
                           "client_id": p["client_id"], "client_secret": p["client_secret"],
                           "code_verifier": p["verifier"]})
        if not tok.get("refresh_token"):
            raise ValueError("Google no ha dado acceso permanente. Vuelve a empezar desde /google.")
        self._save({"client_id": p["client_id"], "client_secret": p["client_secret"],
                    "refresh_token": tok["refresh_token"]})

    def _token(self, form):
        req = urllib.request.Request(TOKEN, data=urllib.parse.urlencode(form).encode(),
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        with self.opener(req, timeout=15) as r:
            tok = json.loads(r.read())
        self.access, self.expires = tok["access_token"], time.time() + tok.get("expires_in", 3600) - 60
        return tok

    def _access_token(self):
        with self.lock:
            if self.access and time.time() < self.expires:
                return self.access
            data = self._load()
            if not data.get("refresh_token"):
                raise CalendarError(NOT_LINKED)
            try:
                self._token({"grant_type": "refresh_token", "refresh_token": data["refresh_token"],
                             "client_id": data["client_id"], "client_secret": data["client_secret"]})
            except urllib.error.HTTPError as exc:
                if exc.code in (400, 401):  # invalid_grant: revoked or expired; the user must link again
                    data.pop("refresh_token", None)
                    self._save(data)
                    raise CalendarError(NOT_LINKED)
                raise CalendarError("Google ha contestado %d." % exc.code)
            except OSError as exc:
                raise CalendarError("No llego a Google: %s" % exc)
            return self.access

    # ---------- events ----------
    @staticmethod
    def event_body(title, day, at=None, minutes=60):
        """The Calendar API event: a timed one in this PC's local time (with its UTC offset, so daylight saving is
        right), or an all-day one, whose end date is the day after."""
        if at is None:
            return {"summary": title, "start": {"date": day.isoformat()},
                    "end": {"date": (day + datetime.timedelta(days=1)).isoformat()}}
        start = datetime.datetime.combine(day, at).astimezone()
        end = (datetime.datetime.combine(day, at) + datetime.timedelta(minutes=minutes)).astimezone()
        return {"summary": title, "start": {"dateTime": start.isoformat(timespec="seconds")},
                "end": {"dateTime": end.isoformat(timespec="seconds")}}

    def create(self, title, day, at=None, minutes=60):
        """day: date; at: time or None for an all-day event. Returns the new event's id."""
        body = json.dumps(self.event_body(title, day, at, minutes)).encode()
        url = EVENTS % urllib.parse.quote(self.calendar, safe="")
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "Authorization": "Bearer " + self._access_token(), "Content-Type": "application/json"})
        try:
            with self.opener(req, timeout=15) as r:
                return json.loads(r.read()).get("id")
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                self.access = None
                raise CalendarError(NOT_LINKED)
            if exc.code == 403:
                raise CalendarError("Google no me deja escribir en ese calendario.")
            raise CalendarError("Google Calendar ha contestado %d." % exc.code)
        except OSError as exc:
            raise CalendarError("No llego a Google: %s" % exc)
