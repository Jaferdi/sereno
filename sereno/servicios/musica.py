"""Plays what the user asks for by name: Spotify (Web API, needs Premium) or, if not linked, the first YouTube result.

Linking is the PKCE flow, so no client secret is stored; the refresh token lives in data/ (never in git)."""
import base64
import hashlib
import html
import json
import os
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from sereno import secretos


SECRETS = ("refresh_token",)  # encrypted at rest with DPAPI (secretos.py)
API = "https://api.spotify.com/v1"
ACCOUNTS = "https://accounts.spotify.com"
SCOPES = "user-read-playback-state user-modify-playback-state playlist-read-private"
KINDS = {"cancion": "track", "artista": "artist", "album": "album", "lista": "playlist"}


def _words(text):
    plain = text.lower().translate(str.maketrans("áéíóúüñ", "aeiouun"))
    return re.findall(r"\w+", plain)


FILLER = {"lista", "mi", "mis", "de", "la", "el", "playlist"}


def best_track(items, query):
    """Spotify ranks by popularity and a misheard artist ("Diana" for "Aitana") can push the song down; prefer the
    track whose title is all in what was said, then one whose artist was said, then Spotify's own order."""
    said = set(_words(query))

    def score(pair):
        i, item = pair
        title = set(_words(re.split(r" - |\(", item["name"])[0])) or {""}
        artists = set(w for a in item.get("artists", []) for w in _words(a["name"]))
        return (title <= said, len(title & said) / len(title), bool(artists & said), -i)
    return max(enumerate(items), key=score)[1]


class NotLinked(Exception):
    pass


class Spotify:
    def __init__(self, path, redirect_uri, open_app=lambda: os.startfile("spotify:"), prefer_pc=lambda: True,
                 can_open=lambda: True):
        """prefer_pc(): music asked for by voice plays on this PC (opening Spotify if needed), not on the phone.
        can_open(): False while gaming, when popping up the Spotify window would pull the player out of the game."""
        self.path, self.redirect_uri, self.open_app = path, redirect_uri, open_app
        self.prefer_pc, self.can_open = prefer_pc, can_open
        self.lock = threading.Lock()
        self.access, self.expires, self.pending = None, 0.0, {}

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return secretos.opened(json.load(f), SECRETS)
        except (OSError, ValueError):
            return {}

    def _save(self, data):
        # Temp file + replace: a crash mid-write used to leave a broken file that reads as "not linked".
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(secretos.protected(data, SECRETS), f)
        os.replace(tmp, self.path)

    def linked(self):
        return bool(self._load().get("refresh_token"))

    # ---------- linking ----------
    def login_url(self, client_id):
        client_id = client_id.strip()
        if not re.fullmatch(r"[0-9a-fA-F]{32}", client_id):
            raise ValueError("El Client ID son 32 letras y números; cópialo de la app en developer.spotify.com.")
        data = self._load()
        data["client_id"] = client_id
        self._save(data)
        verifier = secrets.token_urlsafe(64)
        state = secrets.token_urlsafe(16)
        self.pending = {"state": state, "verifier": verifier, "until": time.time() + 600}
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return ACCOUNTS + "/authorize?" + urllib.parse.urlencode({
            "client_id": client_id, "response_type": "code", "redirect_uri": self.redirect_uri, "scope": SCOPES,
            "code_challenge_method": "S256", "code_challenge": challenge, "state": state})

    def finish_login(self, code, state):
        p = self.pending
        if not p or time.time() > p["until"] or not secrets.compare_digest(state or "", p["state"]):
            raise ValueError("El enlace de Spotify ha caducado. Vuelve a empezar desde el panel.")
        self.pending = {}
        data = self._load()
        tok = self._token_request({"grant_type": "authorization_code", "code": code, "redirect_uri": self.redirect_uri,
                                   "client_id": data["client_id"], "code_verifier": p["verifier"]})
        data["refresh_token"] = tok["refresh_token"]
        self._save(data)

    def _token_request(self, form):
        req = urllib.request.Request(ACCOUNTS + "/api/token", data=urllib.parse.urlencode(form).encode(),
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(req, timeout=15) as r:
            tok = json.loads(r.read())
        self.access, self.expires = tok["access_token"], time.time() + tok.get("expires_in", 3600) - 60
        return tok

    def _access_token(self):
        with self.lock:
            if self.access and time.time() < self.expires:
                return self.access
            data = self._load()
            if not data.get("refresh_token"):
                raise NotLinked()
            try:
                tok = self._token_request({"grant_type": "refresh_token", "refresh_token": data["refresh_token"],
                                           "client_id": data["client_id"]})
            except urllib.error.HTTPError as e:
                if e.code == 400:  # invalid_grant: revoked or expired, the user must link again
                    data.pop("refresh_token", None)
                    self._save(data)
                    raise NotLinked()
                raise
            if tok.get("refresh_token"):
                data["refresh_token"] = tok["refresh_token"]
                self._save(data)
            return self.access

    # ---------- playing ----------
    def _api(self, method, path, body=None):
        req = urllib.request.Request(API + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": "Bearer " + self._access_token(),
                                              "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read()
        return json.loads(raw) if raw else None

    def _own_playlist(self, query):
        words = set(_words(query)) - FILLER
        if not words:
            return None
        mine = []
        try:
            # Every page, not only the first 50: "mi lista X" beyond them answered "no encuentro ninguna lista tuya".
            for offset in range(0, 1000, 50):
                page = self._api("GET", "/me/playlists?limit=50&offset=%d" % offset) or {}
                mine += [p for p in page.get("items", []) if p]
                if not page.get("next"):
                    break
        except urllib.error.HTTPError:  # linked before playlist access was asked for
            if not mine:
                return None
        best = max(mine, key=lambda p: len(words & set(_words(p["name"]))), default=None)
        # Most of what was said must be in the name: one shared word ("éxitos") is not "my playlist".
        if best and len(words & set(_words(best["name"]))) >= 0.6 * len(words):
            return {"context_uri": best["uri"]}, "tu lista %s" % best["name"]
        return None

    def find(self, query, kind):
        if kind == "lista":
            own = self._own_playlist(query)
            if own or {"mi", "mis"} & set(_words(query)):
                return own
            query = " ".join(w for w in _words(query) if w not in FILLER) or query
        t = KINDS.get(kind, "track")
        res = self._api("GET", "/search?" + urllib.parse.urlencode({"q": query, "type": t, "limit": 10}))
        items = [i for i in (res.get(t + "s") or {}).get("items", []) if i]
        if not items:
            return None
        if t != "track":
            item = items[0]
            label = {"artist": "música de %s", "album": "el disco %s", "playlist": "la lista %s"}[t] % item["name"]
            return {"context_uri": item["uri"]}, label
        item = best_track(items, query)
        artists = ", ".join(a["name"] for a in item.get("artists", [])[:2])
        return {"uris": [item["uri"]]}, "%s, de %s" % (item["name"], artists) if artists else item["name"]

    def _device(self, wait=20):
        # A cold-started Spotify took longer than 12 s to show up as a device.
        deadline = time.time() + wait
        opened, host = False, socket.gethostname().lower()
        while True:
            devices = [d for d in self._api("GET", "/me/player/devices").get("devices", [])
                       if d.get("id") and not d.get("is_restricted")]
            pc = (next((d for d in devices if d.get("name", "").lower() == host), None)
                  or next((d for d in devices if d.get("type") == "Computer"), None))
            active = next((d for d in devices if d.get("is_active")), None)
            if pc and self.prefer_pc():
                return pc["id"]
            # Wanting the PC, wait for its Spotify to come up before settling for the phone.
            if devices and (not self.prefer_pc() or not self.can_open() or opened and time.time() > deadline):
                return (active or pc or devices[0])["id"]
            if time.time() > deadline:
                return None
            if not opened:
                if not self.can_open():
                    return None
                self.open_app()
                opened = True
            time.sleep(1.5)

    def play(self, query, kind="cancion"):
        found = self.find(query, kind)
        if not found:
            if kind == "lista" and {"mi", "mis"} & set(_words(query)):
                return "No encuentro ninguna lista tuya que se llame así."
            return "No encuentro %s en Spotify." % query
        body, label = found
        for attempt in range(2):
            device = self._device()
            if not device:
                if not self.can_open():
                    # During a game nothing is opened, so do not claim it was.
                    return "Ahora mismo no abro Spotify para no molestar en la partida; ábrelo tú y pídemelo otra vez."
                return "He abierto Spotify pero no responde todavía. Pídemelo otra vez en unos segundos."
            try:
                self._api("PUT", "/me/player/play?device_id=" + device, body)
                return "Pongo %s." % label
            except urllib.error.HTTPError as e:
                if e.code == 403:
                    return "Spotify no me deja controlar la reproducción: hace falta Premium."
                # 404: the device went away between listing it and playing on it; look for it once more.
                if e.code != 404 or attempt:
                    raise


YT_HEADERS = {"User-Agent": "Mozilla/5.0", "Accept-Language": "es-ES"}


def _yt_get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=YT_HEADERS), timeout=8) as r:
        return r.read().decode("utf-8", "replace")


LATEST = re.compile(r"^\W*(?:el\s+)?[uú]ltimo\s+v[ií]deo\s+(?:de(?:l)?\s+)?", re.I)


def youtube_latest(channel):
    """(url, channel title, video title) of the channel's newest regular video, or None.

    The channel's RSS feed is official and stable, unlike the page markup; Shorts are skipped."""
    channel = LATEST.sub("", channel).strip() or channel
    page = _yt_get("https://www.youtube.com/results?" + urllib.parse.urlencode({"search_query": channel,
                                                                                 "sp": "EgIQAg=="}))
    m = re.search(r'"channelId":"(UC[\w-]{22})"', page)
    if not m:
        return None
    feed = _yt_get("https://www.youtube.com/feeds/videos.xml?channel_id=" + m.group(1))
    name = re.search(r"<title>(.*?)</title>", feed)
    for entry in re.findall(r"<entry>(.*?)</entry>", feed, re.S):
        link = re.search(r'<link rel="alternate" href="([^"]+)"', entry)
        if link and "/shorts/" not in link.group(1):
            title = re.search(r"<title>(.*?)</title>", entry)
            return (link.group(1), html.unescape(name.group(1)) if name else channel,
                    html.unescape(title.group(1)) if title else "")
    return None


def youtube_first(query):
    """URL of the first video for the query, or the results page when YouTube's markup can't be read."""
    url = "https://www.youtube.com/results?" + urllib.parse.urlencode({"search_query": query})
    try:
        m = re.search(r'"videoId":"([\w-]{11})"', _yt_get(url))
        if m:
            return "https://www.youtube.com/watch?v=" + m.group(1)
    except OSError:
        pass
    return url
