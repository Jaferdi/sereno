"""Names of what is installed (programs, games) the way the speech recognizer writes them, learnt with Sereno's own
synthetic voices so nobody has to record anything: "abre white paper en cine" -> "abre Wallpaper Engine".

Learnt with 4 voices and tested with 2 others on 175 names of a real PC: Parakeet alone got 56% of the names right,
Whisper small with its prompt 61%, Parakeet with this 87% (.local/sereno-stt/aprender_nombres.py)."""
import difflib
import json
import re
import threading
import time
import unicodedata

from sereno import rutas


# Two Spanish and two English voices: names are said both ways.
VOICES = (("em_alex", "es"), ("ef_dora", "es"), ("am_michael", "en-us"), ("bf_emma", "en-gb"))
THRESHOLD = 0.82
# A reading this unlike the name is the recognizer giving up ("Core Keeper" -> "Ponme el"); kept, it would rename
# everyday talk.
MIN_LIKENESS = 0.5
# Shorter keys only count when they match exactly: "team" must not become Steam.
FUZZY_FROM = 6
MAX_WORDS = 6
# Start-menu entries nobody says out loud.
JUNK = re.compile(r"(?i)prompt|documentation|docs\b|manual|help|guide|getting started|release notes|faq|website|"
                  r"learn more|tools? for|sample|sdk|kit\b|\(x86\)|\bise\b|install|error report|bug report|config|"
                  r"speed test|soundtrack|driver|support|python 3|node\.js |debuggable|verifier|odbc|iscsi|safe mode|"
                  r"uninstall|readme|license|command prompt|developer|powershell")


def norm(text):
    text = unicodedata.normalize("NFKD", (text or "").lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def key(text):
    return norm(text).replace(" ", "")


def worth(name):
    return len(name) <= 40 and not JUNK.search(name)


def _closer(alias, other, likeness):
    sm = difflib.SequenceMatcher(None, alias, other)
    # Only a name it would actually be taken for: "slight speed 2" is a bit nearer Lightshot than Slay the Spire 2,
    # but nowhere near enough to be read as it.
    floor = max(likeness, THRESHOLD - 0.001)
    return sm.real_quick_ratio() > floor and sm.quick_ratio() > floor and sm.ratio() > floor


def _ratio(a, b):
    sm = difflib.SequenceMatcher(None, a, b)
    if sm.real_quick_ratio() < THRESHOLD or sm.quick_ratio() < THRESHOLD:
        return 0.0
    return sm.ratio()


class Names:
    def __init__(self, path):
        self.path, self.lock = path, threading.Lock()
        try:
            with open(path, encoding="utf-8") as f:
                self.data = dict(json.load(f))
        except (OSError, ValueError, TypeError):
            self.data = {}
        self._index()

    def _index(self):
        own = {key(name): name for name in self.data}
        index = dict(own)
        for name, heard in self.data.items():
            mine = key(name)
            for alias in (key(h) for h in heard):
                if len(alias) < 3 or alias in index:
                    continue
                # Learning "Spotifast" heard "Spotifi": a reading closer to another installed name would rename it.
                likeness = difflib.SequenceMatcher(None, alias, mine).ratio()
                if not any(_closer(alias, other, likeness) for other in own if other != mine):
                    index[alias] = name
        self.index, self.dirty = list(index.items()), False

    def has(self, name):
        return name in self.data

    def add(self, name, heard):
        with self.lock:
            self.data[name] = sorted(set(norm(h) for h in heard if norm(h)))
            self.dirty = True
            try:
                rutas.write_json(self.path, self.data, indent=0)
            except OSError:
                pass

    def correct(self, text):
        """The text with each stretch that sounds like an installed name replaced by it."""
        if self.dirty:
            with self.lock:
                self._index()
        text = text or ""
        words = text.split()
        keys = [key(w) for w in words]
        found = []
        for i in range(len(words)):
            for j in range(i + 1, min(len(words), i + MAX_WORDS) + 1):
                joined = "".join(keys[i:j])
                if len(joined) < 3:
                    continue
                for alias, name in self.index:
                    if len(alias) < FUZZY_FROM:
                        score = 1.0 if joined == alias else 0.0
                    elif abs(len(alias) - len(joined)) > max(2, len(alias) * 0.25):
                        continue
                    else:
                        score = _ratio(joined, alias)
                    if score >= THRESHOLD:
                        found.append((score, -(j - i), i, j, name))
        out, taken = list(words), set()
        # Best matches first; a stretch already reading as the name is left as it was ("pon música").
        for score, _, i, j, name in sorted(found, reverse=True):
            if taken & set(range(i, j)):
                continue
            taken |= set(range(i, j))
            if "".join(keys[i:j]) == key(name):
                continue
            lead = re.match(r"^\W*", words[i]).group()
            tail = re.search(r"\W*$", words[j - 1]).group()
            out[i:j] = [lead + name + tail] + [None] * (j - i - 1)
        return " ".join(w for w in out if w is not None)


def learn(names, store, synth, recognize, busy, pause=0.2, sleep=time.sleep):
    """Says each new name with every voice and keeps how the recognizer wrote it. synth(text, voice, lang) -> audio;
    recognize(audio) -> text; busy() -> True while a game or an order is going on, so this never gets in the way."""
    learnt = 0
    for name in names:
        if store.has(name):
            continue
        heard = []
        for voice, lang in VOICES:
            while busy():
                sleep(5)
            text = recognize(synth(name, voice, lang))
            if difflib.SequenceMatcher(None, key(text), key(name)).ratio() >= MIN_LIKENESS:
                heard.append(text)
            sleep(pause)
        store.add(name, heard)
        learnt += 1
    return learnt
