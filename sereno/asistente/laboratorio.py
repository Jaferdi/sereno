"""Laboratorio: Jarvis se prueba solo mientras el usuario no está, con frases que se renuevan.

The local model writes new ways of asking for each case; each phrase is spoken by a random synthetic voice over some
noise, transcribed like a real order and decided by the real rules and brain in dry run: the brain's run_intent only
records, so nothing is executed. The one real action is the volume, which is set, read back and put back as it was.
Claude's tokens are capped per day; past the cap only the local model is tried. What it learns by itself is data
only: how the recognizer misheard a known site's name. Results go to data/lab (resultados.jsonl, resumen.json)."""
import difflib
import json
import numpy
import os
import random
import re
import threading
import time
import unicodedata

from sereno import rutas
from sereno.asistente import cerebro, llm


# A phrase that passed this many times in a row is retired, so the set keeps changing; failing ones stay.
RETIRE_AFTER = 3
FRESH_MIN = 3  # phrases a case needs before a new batch is asked for
BATCH = 6
# Spanish voices only: the English ones read a Spanish phrase as "Pudes Murrar, and La Pagina official", a failure
# no real speaker causes (first real round, 2026-12-18).
VOICES = (("ef_dora", "es"), ("em_alex", "es"), ("em_santa", "es"))

# What to ask for (for the generator), which intents count as understood, and how the phrase's own datum is checked.
# "charla" is talk not meant for Jarvis: the right answer there is to do nothing.
CASES = [
    {"id": "volumen_nivel", "pide": "poner el volumen general del ordenador a un porcentaje concreto (elige tú el "
                                    "número y ponlo en dato)", "do": {"volume"}, "dato": "nivel"},
    {"id": "volumen_subir", "pide": "subir un poco el volumen general, sin decir cuánto", "do": {"volume"},
     "dato": "sube"},
    {"id": "volumen_bajar", "pide": "bajar un poco el volumen general, sin decir cuánto", "do": {"volume"},
     "dato": "baja"},
    {"id": "pausa_musica", "pide": "pausar o parar la música que está sonando", "do": {"media"}},
    {"id": "siguiente_cancion", "pide": "pasar a la siguiente canción", "do": {"action"}, "dato": "next"},
    {"id": "abrir_web", "pide": "abrir una web conocida (YouTube, Wikipedia, Twitch, Amazon, Marca, Reddit...); pon "
                                "su nombre en dato", "do": {"web", "files"}, "dato": "texto", "nombre": True},
    {"id": "buscar_google", "pide": "buscar en Google algo concreto; pon en dato la palabra principal buscada",
     "do": {"search", "web", "screen"}, "dato": "texto"},
    {"id": "navegar_bajar", "pide": "desplazarse hacia abajo en la página que está mirando (frases cortas)",
     "do": {"nav", "screen"}},
    {"id": "navegar_atras", "pide": "volver a la página anterior del navegador (frases cortas)",
     "do": {"nav", "screen"}},
    {"id": "tiempo", "pide": "preguntar qué tiempo va a hacer hoy o mañana", "do": {"weather"}, "responde": True},
    {"id": "recordatorio", "pide": "pedir que le recuerde algo dentro de unos minutos (pon los minutos en dato)",
     "do": {"remind"}, "dato": "minutos"},
    {"id": "en_pantalla", "pide": "pedir que mire en una web algo concreto y se lo diga (horarios de un cine, el "
                                  "precio de algo, un resultado deportivo)", "do": {"screen"}, "responde": True},
    {"id": "minimizar", "pide": "minimizar todas las ventanas o una ventana concreta", "do": {"window"}},
    {"id": "charla", "pide": "algo que el usuario le dice a un amigo mientras juegan online, que no es una orden para "
                             "el asistente", "do": set()},
]
CASE = {c["id"]: c for c in CASES}

GENERATE = """Escribes frases de prueba para un asistente de voz de un PC con Windows, en español de España.
Escribe %d frases distintas y naturales, como las diría una persona real hablando (coloquiales, a veces con relleno
como "oye", "venga", "porfa", a veces muy cortas), para: %s.
No repitas ninguna de estas: %s.
En "dato" pon lo que se pide; si no se pide nada, déjalo vacío."""
SCHEMA = {"type": "object", "properties": {"frases": {"type": "array", "items": {
    "type": "object", "properties": {"frase": {"type": "string"}, "dato": {"type": "string"}},
    "required": ["frase", "dato"]}}}, "required": ["frases"]}


def norm(text):
    text = unicodedata.normalize("NFD", (text or "").lower())
    return re.sub(r"\s+", " ", re.sub(r"[^\w ]", " ", "".join(c for c in text if unicodedata.category(c) != "Mn")))\
        .strip()


def check(case, intents, result, dato):
    """(ok, motivo) for one dry-run decision."""
    dos = [i.get("do") for i in intents]
    if not case["do"]:
        if intents:
            return False, "era charla y hizo %s" % dos
        if (result or {}).get("reply") == "Hecho.":
            return False, "era charla y dijo «Hecho.»"
        return True, ""
    good = [i for i in intents if i.get("do") in case["do"]]
    reply = ((result or {}).get("reply") or "").strip()
    if not good and case.get("responde") and reply and not reply.endswith("?"):
        # Asked for a datum, it answered it (Claude looks it up on the web itself): that is doing what was asked.
        return True, ""
    if not good:
        return False, "esperaba %s y hizo %s" % (sorted(case["do"]), dos or "nada")
    kind, intent = case.get("dato"), good[0]
    if kind == "nivel" and dato.strip().isdigit() and intent.get("level") != int(dato):
        return False, "pidió %s%% y puso %s" % (dato, intent.get("level", intent.get("delta")))
    if kind == "sube" and not (intent.get("delta") or 0) > 0:
        return False, "no sube: %s" % intent
    if kind == "baja" and not (intent.get("delta") or 0) < 0:
        return False, "no baja: %s" % intent
    if kind == "next" and intent.get("id") != "next":
        return False, "no pasa de canción: %s" % intent
    if kind == "minutos" and dato.strip().isdigit() and intent.get("seconds") != int(dato) * 60:
        return False, "pidió %s min y puso %s s" % (dato, intent.get("seconds"))
    if kind == "texto" and dato:
        said = norm(json.dumps(intent, ensure_ascii=False))
        # A site's name must come out whole: "wiki pedía" is a search for something else, not Wikipedia.
        found = norm(dato) in said if case.get("nombre") else norm(dato).replace(" ", "") in said.replace(" ", "")
        if not found:
            return False, "no aparece «%s» en %s" % (dato, intent)
    return True, ""


def misheard(said, heard, name):
    """How the recognizer wrote `name` when the rest of the phrase came out right, else None."""
    words = re.findall(r"\w+", (said or "").lower())
    got = re.findall(r"\w+", (heard or "").lower())
    target = norm(name).split()
    matcher = difflib.SequenceMatcher(None, [norm(w) for w in words], [norm(w) for w in got])
    for op, a1, a2, b1, b2 in matcher.get_opcodes():
        if op == "replace" and [norm(w) for w in words[a1:a2]] == target:
            seg = " ".join(got[b1:b2])
            if difflib.SequenceMatcher(None, norm(seg).replace(" ", ""), "".join(target)).ratio() >= 0.6:
                return seg
    return None


class Lab:
    def __init__(self, folder, brain, synth, recognize, correct, quick, names, log, budget=100000,
                 try_volume=None, rand=None, generate=None, per_day=60):
        """brain: a cerebro.Brain of its own (dry run: its run_intent is replaced here); synth(text, voice, lang) ->
        audio; recognize(audio) -> text; correct(text) -> text with installed names fixed; quick(text, ctx) -> the
        rules' intent or None; names: nombres.Names; try_volume(level) -> True if it took (sets and restores);
        generate(prompt, schema) -> JSON from the local model (by default the brain's LM Studio model); per_day: at most
        this many phrases a day, so the PC is not worked hard every day."""
        self.per_day = per_day
        self.folder, self.brain, self.synth, self.recognize, self.correct = folder, brain, synth, recognize, correct
        self.quick, self.names, self.log, self.budget, self.try_volume = quick, names, log, budget, try_volume
        self.rand = rand or random.Random()
        self.generate = generate or (lambda prompt, schema: llm.llm_json(
            brain.llm, brain.local_model, [{"role": "user", "content": prompt}], schema, 0.9, 600, 60)[0])
        self.lock = threading.Lock()
        os.makedirs(folder, exist_ok=True)
        self.store = self._load("frases.json", {})
        spent = self._load("gasto.json", {})
        if spent.get("dia") == time.strftime("%Y-%m-%d"):
            brain.spent = [spent["dia"], spent.get("tokens", 0)]
        self.done = []
        brain.run_intent = self._record
        self.intents = []

    def _load(self, name, default):
        try:
            with open(os.path.join(self.folder, name), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return default

    def save(self):
        rutas.write_json(os.path.join(self.folder, "frases.json"), self.store, indent=0)

    def _record(self, intent):
        self.intents.append({k: v for k, v in intent.items() if k != "say"})
        return ""

    def phrases(self, case):
        """The case's phrases still in use; asks the local model for new ones when few are left."""
        kept = [p for p in self.store.get(case["id"], []) if p.get("seguidas", 0) < RETIRE_AFTER]
        if len(kept) < FRESH_MIN:
            seen = [p["frase"] for p in self.store.get(case["id"], [])][-30:]
            try:
                out = self.generate(GENERATE % (BATCH, case["pide"], "; ".join(seen) or "ninguna"), SCHEMA)
                old = set(norm(s) for s in seen)
                for p in out.get("frases") or []:
                    frase = (p.get("frase") or "").strip()
                    if frase and norm(frase) not in old:
                        old.add(norm(frase))
                        kept.append({"frase": frase[:200], "dato": (p.get("dato") or "").strip()[:60],
                                     "seguidas": 0, "fallos": 0})
            except Exception as exc:
                self.log("lab: no he podido generar frases (%s)" % exc)
        retired = [p for p in self.store.get(case["id"], []) if p.get("seguidas", 0) >= RETIRE_AFTER]
        self.store[case["id"]] = retired[-50:] + kept
        self.save()
        return kept

    def test(self, case, phrase):
        voice, lang = self.rand.choice(VOICES)
        audio = self.synth(phrase["frase"], voice, lang)
        if isinstance(audio, numpy.ndarray) and len(audio):
            # Room noise at 15-35 dB below the voice: a quiet PC fan up to a TV in the background.
            level = float(numpy.sqrt(numpy.mean(audio ** 2))) * 10 ** (-self.rand.uniform(15, 35) / 20)
            audio = (audio + numpy.random.default_rng(self.rand.randrange(1 << 30)).normal(0, level, len(audio)))\
                .astype(numpy.float32)
        started = time.time()
        heard = self.correct(self.recognize(audio))
        row = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "caso": case["id"], "frase": phrase["frase"],
               "dato": phrase.get("dato", ""), "voz": voice, "oido": heard}
        if not heard.strip():
            # Recognition, not the brain: kept apart with the audio's length to tell an empty voice from a deaf one.
            row.update(ok=False, motivo="no se oyó nada", intents=[], camino="ninguno",
                       audio_s=round(len(audio) / 16000.0, 2) if hasattr(audio, "__len__") else None)
            return self._keep(case, phrase, row)
        self.intents = []
        intent = self.quick(heard, {"reading": True})
        result = None
        if intent:
            self.intents.append({k: v for k, v in intent.items() if k != "say"})
            row["camino"] = "reglas"
        else:
            self.brain.claude_off = self.brain.spent[0] == time.strftime("%Y-%m-%d") and \
                self.brain.spent[1] >= self.budget
            self.brain.history = []
            # A context like a real order's: told it was a test, Claude refused to act ("modo laboratorio").
            result = self.brain.ask(heard, {}, self.situation())
            row["camino"] = "cerebro"
            if result is None:
                row.update(ok=False, motivo="sin presupuesto" if self.brain.claude_off else "el cerebro no respondió",
                           intents=[], segundos=round(time.time() - started, 1))
                return self._keep(case, phrase, row)
        row["intents"] = self.intents
        row["respuesta"] = (result or {}).get("reply", "")[:300]
        row["ok"], row["motivo"] = check(case, self.intents, result, phrase.get("dato", ""))
        row["segundos"] = round(time.time() - started, 1)
        if case.get("nombre") and phrase.get("dato"):
            seg = misheard(phrase["frase"], heard, phrase["dato"])
            if seg:
                known = list(self.names.data.get(phrase["dato"], []))
                if seg not in known:
                    self.names.add(phrase["dato"], known + [seg])
                    row["aprendido"] = seg
                    self.log("lab: aprendido que «%s» puede oírse «%s»" % (phrase["dato"], seg))
        if row["ok"] and case["id"] == "volumen_nivel" and self.try_volume and phrase.get("dato", "").isdigit():
            row["hecho"] = bool(self.try_volume(int(phrase["dato"])))
            if not row["hecho"]:
                row.update(ok=False, motivo="entendió pero el volumen no cambió")
        return self._keep(case, phrase, row)

    def situation(self):
        playing = self.rand.choice([None, {"title": "Blinding Lights", "artist": "The Weeknd", "status": "Playing"},
                                    {"title": "Despechá", "artist": "Rosalía", "status": "Paused"}])
        front = self.rand.choice([None, "YouTube - Helium", "Discord", "Spotify Premium", "Explorador de archivos"])
        return cerebro.situation_line({"volume": self.rand.choice([20, 40, 65]), "mic_muted": False}, playing, [],
                                      "Altavoces", city="Granada", front=front)

    def _keep(self, case, phrase, row):
        if row.get("motivo") != "sin presupuesto":
            phrase["seguidas"] = phrase.get("seguidas", 0) + 1 if row["ok"] else 0
            phrase["fallos"] = phrase.get("fallos", 0) + (0 if row["ok"] else 1)
            self.save()
        row["tokens_claude_hoy"] = self.brain.spent[1] if self.brain.spent[0] == time.strftime("%Y-%m-%d") else 0
        rutas.write_json(os.path.join(self.folder, "gasto.json"),
                         {"dia": time.strftime("%Y-%m-%d"), "tokens": row["tokens_claude_hoy"]})
        with open(os.path.join(self.folder, "resultados.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.done.append(row)
        if not row["ok"]:
            self.log("lab: FALLO %s «%s» -> oído «%s»: %s" % (row["caso"], row["frase"], row["oido"], row["motivo"]))
        return row

    def round(self, away, limit=20):
        """Tests phrases while away() holds, up to `limit`; returns how many ran."""
        count, empty = 0, 0
        with self.lock:
            limit = min(limit, max(0, self.per_day - self.summary()["intentos"]))
            while count < limit and away():
                case = self.rand.choice(CASES)
                pending = self.phrases(case)
                if not pending:
                    empty += 1
                    if empty >= 3:  # the local model is not answering: try again next round
                        break
                    continue
                self.test(case, self.rand.choice(pending))
                count += 1
        if count:
            self.write_summary()
        return count

    def summary(self, day=None):
        day = day or time.strftime("%Y-%m-%d")
        rows = []
        try:
            with open(os.path.join(self.folder, "resultados.jsonl"), encoding="utf-8", errors="replace") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue  # a line cut short by a shutdown
                    if isinstance(r, dict) and str(r.get("t", "")).startswith(day):
                        rows.append(r)
        except OSError:
            pass
        cases = {}
        for r in rows:
            if r.get("motivo") == "sin presupuesto":
                continue
            c = cases.setdefault(r.get("caso", "?"), {"pruebas": 0, "bien": 0})
            c["pruebas"] += 1
            c["bien"] += bool(r.get("ok"))
        total = sum(c["pruebas"] for c in cases.values())
        return {"dia": day, "intentos": len(rows), "pruebas": total, "bien": sum(c["bien"] for c in cases.values()), "casos": cases,
                "tokens_claude": max([r.get("tokens_claude_hoy", 0) for r in rows] or [0]),
                "fallos": [{k: r.get(k) for k in ("caso", "frase", "oido", "motivo")} for r in rows if not r.get("ok")
                           and r.get("motivo") != "sin presupuesto"][-15:]}

    def write_summary(self):
        s = self.summary()
        with open(os.path.join(self.folder, "resumen.json"), "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False, indent=1)
        if s["pruebas"]:
            self.log("lab: hoy %d pruebas, %d bien (%d%%), %d tokens de Claude" % (
                s["pruebas"], s["bien"], round(100 * s["bien"] / s["pruebas"]), s["tokens_claude"]))


def idle_seconds():
    """Seconds since the last mouse or keyboard input on this PC."""
    import ctypes

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return (ctypes.windll.kernel32.GetTickCount() - info.dwTime) / 1000.0

