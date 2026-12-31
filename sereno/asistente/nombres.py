"""Names of what is installed (programs, games) the way the speech recognizer writes them, learnt with Sereno's own
synthetic voices so nobody has to record anything: "abre white paper en cine" -> "abre Wallpaper Engine".

Learnt with 4 voices and tested with 2 others on 175 names of a real PC: Parakeet alone got 56% of the names right,
Whisper small with its prompt 61%, Parakeet with this 87% (.local/sereno-stt/aprender_nombres.py)."""
import difflib
import functools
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

# How sure find() is: the same name but for the words in FILLER, and enough to open it without asking the model.
SAME_NAME, SURE = 0.95, 0.85
# What is said around a program's name ("la app de Telegram") and what is left out of it ("Telegram Desktop").
ARTICLES = set("el la los las un una de del al app aplicacion programa juego".split())
FILLER = ARTICLES | set("microsoft windows desktop escritorio launcher software edition beta x64 x86 64 32 bit "
                        "bits".split())
# One spelling for what is said or written in several: "Riot Client" is listed as "Cliente de Riot", GTA 5 as GTA V.
SAME = {"client": "cliente", "ajustes": "configuracion", "settings": "configuracion", "tienda": "store",
        "estudio": "studio", "wasap": "whatsapp", "wasp": "whatsapp", "guasap": "whatsapp", "whatsup": "whatsapp",
        "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ix": "9", "dos": "2",
        "tres": "3", "cuatro": "4", "cinco": "5", "seis": "6", "siete": "7", "ocho": "8", "nueve": "9"}
# What comes with a program and shares its name: only opened when that is what was said.
EXTRA = re.compile(r"(?i)\b(tracker|overlay|updater?|actualizaci[oó]n)\b")


def norm(text):
    text = unicodedata.normalize("NFKD", (text or "").lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def key(text):
    return norm(text).replace(" ", "")


def worth(name):
    return len(name) <= 40 and not JUNK.search(name)


@functools.lru_cache(maxsize=2048)
def _words(name):
    """The words of a name with one spelling for each: (all, without ARTICLES, without FILLER)."""
    text = unicodedata.normalize("NFKD", re.sub("[®™©]", "", name).replace("+", " plus ").lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    words = [SAME.get(w, w) for w in re.findall(r"[^\W_]+", text)]
    return words, [w for w in words if w not in ARTICLES], [w for w in words if w not in FILLER]


def _abbreviates(said, words):
    """"gta5", "vscode", "poe2": each word from the first gives itself or its initial, and at least two do."""
    ends = {0}
    for n, word in enumerate(words):
        ends = {i + len(part) for i in ends for part in (word, word[0]) if said.startswith(part, i)}
        if n and len(said) in ends:
            return True
    return False


def _inside(said, words):
    """How well `said` (no spaces) is a stretch of the name."""
    name, starts = "".join(words), [0]
    for word in words:
        starts.append(starts[-1] + len(word))
    if name.startswith(said) and len(said) in starts:
        return 0.92
    if len(said) > 2 and _abbreviates(said, words):
        return 0.85
    if any(name.startswith(said, i) and i + len(said) in starts for i in starts):
        return 0.8
    if len(said) >= 5 and name.startswith(said):
        return 0.7
    return 0.65 if len(said) >= 6 and said in name else 0.0


def _likeness(said, name):
    """0 to 1. Everything said has to be in the name (or the name whole in what was said): "Teams" and "Steam" share
    all their letters and are not the same program."""
    (all_said, plain, said), (all_name, _, name) = _words(said), _words(name)
    if all_said and "".join(all_said) == "".join(all_name):
        return 1.0
    if not said or not name:
        return 0.0
    short, whole = "".join(said), "".join(name)
    if short == whole:
        return SAME_NAME
    best = max(_inside("".join(plain), name), _inside("".join(all_said), all_name)) if len(short) > 1 else 0.0
    if len(plain) > 1 and set(plain) <= set(all_name):
        best = max(best, 0.75)
    if len(short) == 2 and _abbreviates(short, all_name):
        best = max(best, 0.72)
    if len(whole) >= 4 and " %s " % " ".join(name) in " %s " % " ".join(said):
        best = max(best, 0.7 + min(len(whole), 40) / 1000.0)  # the longest of the names said
    if not best and len(short) >= 5 and re.findall(r"\d+", short) == re.findall(r"\d+", whole):
        ratio = _ratio(short, whole)
        best = 0.6 * ratio if ratio >= THRESHOLD else 0.0
    return best


def find(spoken, items, key=lambda x: x, least=0.0):
    """The item whose name is what was said ("VS Code", "el lol", "gta 5"), or None. least: how sure it has to be."""
    def rank(item):
        name = key(item)
        return (_likeness(spoken or "", name), not (JUNK.search(name) or EXTRA.search(name)), -len(_words(name)[2]),
                -len(name))
    best = max(items, key=rank, default=None)
    return best if best is not None and rank(best)[0] > 0 and rank(best)[0] >= least else None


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
