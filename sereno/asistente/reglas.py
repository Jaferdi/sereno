"""Turns a spoken or typed Spanish sentence into an intent. Pure functions: the server executes the result."""
import datetime
import difflib
import re
import unicodedata

from sereno.asistente import nombres
from sereno.windows import ventanas


UNITS = {"cero": 0, "un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7,
         "ocho": 8, "nueve": 9, "diez": 10, "once": 11, "doce": 12, "trece": 13, "catorce": 14, "quince": 15,
         "dieciseis": 16, "diecisiete": 17, "dieciocho": 18, "diecinueve": 19, "veinte": 20, "veintiuno": 21,
         "veintidos": 22, "veintitres": 23, "veinticuatro": 24, "veinticinco": 25, "veintiseis": 26,
         "veintisiete": 27, "veintiocho": 28, "veintinueve": 29, "treinta": 30, "cuarenta": 40, "cincuenta": 50,
         "sesenta": 60, "setenta": 70, "ochenta": 80, "noventa": 90, "cien": 100, "ciento": 100}

APP_WORDS = {
    "youtube": ["youtube", "yutub"], "spotify": ["spotify", "espotifai", "musica"], "discord": ["discord"],
    "browser": ["navegador", "google", "chrome", "internet"], "explorer": ["archivos", "explorador", "carpetas"],
    "desktop": ["escritorio"], "taskmgr": ["administrador de tareas", "tareas"], "settings": ["configuracion", "ajustes"],
    "calc": ["calculadora"], "steam": ["steam"], "gamebar": ["game bar", "barra de juego"],
}

# Morning briefing. On normalised text (no accents); BEFORE_WAKE is on Whisper's raw text, for "Buenos días, Jarvis".
BRIEFING = r"\b(buen[oa]s dias|que (tengo|me toca)( para)? hoy|que me toca$|mi agenda|agenda de hoy)\b"
BEFORE_WAKE = r"(buen[oa]s d[ií]as|qu[eé] (tengo|me toca)( para)?( hoy)?|mi agenda( de hoy)?)\W*$"

# Routines ("todos los días a las 8 dame el briefing"): the day phrase, then the hour and the order to repeat.
# After norm() the text has no accents, so "miércoles" is "miercoles".
_DAY = r"(?:lunes|martes|miercoles|jueves|viernes|sabados?|domingos?)"
_ROUTINE_DAYS = (r"(?:todos los dias|cada dia|todas las mananas|cada manana|de lunes a viernes|entre semana|laborables|"
                 r"(?:todos )?los fines de semana|(?:todos |cada )?los %(d)s(?:\s*(?:,|\by\b|\be\b)\s*(?:los |las )?%(d)s)*"
                 r"|cada %(d)s(?:\s*(?:,|\by\b|\be\b)\s*%(d)s)*)" % {"d": _DAY})
ROUTINE = re.compile(r"^(?P<days>%s)\s*,?\s*(?P<rest>.+)$" % _ROUTINE_DAYS)
ROUTINE_ORDER = re.compile(r"\b(briefing|resumen(?: del dia)?|buenos dias|que tengo hoy|mi agenda|agenda de hoy)\b")
ROUTINE_LEAD = re.compile(r"^(?:dame|dime|hazme|haz|di|mandame|enviame|quiero que me|quiero|que me)\s+")
ROUTINE_REMIND = re.compile(r"^(?:recuerdame|avisame|recordatorio|temporizador|alarma)\b")

# «¿Qué te pedí ayer?»: the orders already given, from the trace (memory and data/ordenes.jsonl).
HISTORY = re.compile(r"\b(?:que (?:te )?(?:pedi|he pedido|te he dicho|te dije|has hecho)(?: (?:hoy|ayer|esta manana|esta tarde|antes))?"
                     r"|que ordenes (?:te )?(?:he dado|te he dado|hay|tengo)|ultimas ordenes|historial(?: de ordenes)?)\b")

HELP = ("Puedo: poner música, pausar, siguiente; subir o bajar el volumen (\"volumen 30\"); volumen por app "
        "(\"Discord al 20\"); cambiar la salida (\"pon los auriculares\"); abrir apps y juegos (\"abre Discord\", "
        "\"juega a Counter\"); buscar en Google o YouTube; escribir en el PC (\"escribe hola\"); recordatorios "
        "(\"recuérdame en 10 minutos la pizza\"); rutinas que se repiten (\"todos los días a las 8 dame el briefing\"); "
        "apagar o suspender el PC (también \"apaga en 30 minutos\"); y decirte la hora, qué suena o cómo va el PC.")


def norm(text):
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    text = re.sub(r"[¿?¡!.,;:\"]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


# "20 minutos", "2 horas y media".
DURATION = r"(\d+)\s*(segundos?|seg|minutos?|min|horas?|h)\b(?: y (media|cuarto)\b)?"


def numbers_to_digits(text):
    # Dictation usually writes digits, but "treinta y cinco" or "media hora" also happen.
    for said, minutes in (("media hora", 30), ("tres cuartos de hora", 45), ("(?:un )?cuarto de hora", 15),
                          ("(?:una )?hora y media", 90), ("(?:una )?hora y cuarto", 75)):
        text = re.sub(r"\b%s\b" % said, "%d minutos" % minutes, text)
    words = text.split(" ")
    out, i = [], 0
    while i < len(words):
        w = words[i]
        if w in UNITS and not (w in ("un", "una") and i + 1 < len(words) and words[i + 1] not in
                               ("minuto", "minutos", "hora", "horas", "segundo", "segundos")):
            n = UNITS[w]
            if n >= 20 and n % 10 == 0 and i + 2 < len(words) and words[i + 1] == "y" and UNITS.get(words[i + 2], 99) < 10:
                n += UNITS[words[i + 2]]
                i += 2
            elif n == 100 and i + 1 < len(words) and UNITS.get(words[i + 1], 999) < 100:
                n += UNITS[words[i + 1]]
                i += 1
            out.append(str(n))
        else:
            out.append(w)
        i += 1
    return " ".join(out)


def seconds_in(text):
    """Seconds in a duration: "en 2 horas y media" or "en 1 hora y 20 minutos" add up all their parts (only the first
    number used to count, so they came out as 2 h and 1 h)."""
    total, found = 0, False
    for m in re.finditer(DURATION, text):
        n, unit = int(m.group(1)), m.group(2)
        size = 3600 if unit.startswith("h") else 60 if unit.startswith("min") else 1
        total += n * size + {"media": size // 2, "cuarto": size // 4}.get(m.group(3), 0)
        found = True
    return total if found else None


# "a las 7", "a la 1", "a las 7 y media", "a las 7 y 20", "a las 8 menos 10", "a las 9 de la mañana".
CLOCK = (r"\ba las? (\d{1,2})(?:[ :](\d{2})\b| y (media|cuarto|\d{1,2})\b| menos (cuarto|\d{1,2})\b)?"
         r"(?: (?:de|por) la (manana|madrugada|tarde|noche))?")
PERIOD = r"\b(?:de|por) la (manana|madrugada|tarde|noche)\b"


def day_offset(text):
    """0 today, 1 for "mañana", 2 for "pasado mañana"; "de/por/esta mañana" is the morning, not tomorrow."""
    if re.search(r"\bpasado manana\b", text):
        return 2
    if re.search(r"(?<!de la )(?<!por la )(?<!esta )\bmanana\b", text):
        return 1
    return 0


def clock_seconds(text, now, wake=False, days=None, period=None):
    """Seconds from now (a datetime) to a clock time said in normalized text ("a las 7 y media de la tarde").
    Without "de la mañana/tarde/noche", "a las 7" means the next 7 o'clock, morning or evening,
    except for a wake-up alarm, which is always in the morning. "mañana a las 9" is tomorrow (the day used to be
    ignored); tomorrow with no period, 1 to 6 o'clock are taken as the afternoon. days/period override the text."""
    wake = wake or re.search(r"\bdesp(ie|e)rt", text)
    text = re.sub(r"\ba la una\b", "a la 1", text)  # numbers_to_digits keeps "una" unless a unit follows
    m = re.search(CLOCK, text)
    if not m:
        return None
    h, minute = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3):
        minute = {"media": 30, "cuarto": 15}.get(m.group(3)) or int(m.group(3))
    if m.group(4):
        h, minute = h - 1, 60 - ({"cuarto": 15}.get(m.group(4)) or int(m.group(4)))
    if h < 0 or h > 23 or minute > 59 or minute < 0:
        return None
    period = period or m.group(5)
    if not period:
        found = re.search(PERIOD, text)
        period = found.group(1) if found else None
    if period in ("tarde", "noche") and h < 12:
        h += 12
    elif period in ("noche", "madrugada") and h == 12:
        h = 0
    if days is None:
        days = day_offset(text)

    def secs(day, hour):
        when = datetime.datetime.combine(day, datetime.time(hour % 24, minute))
        # Through timestamps, so a night with a clock change still rings at the hour said.
        return when.timestamp() - now.timestamp()

    if days:
        day = now.date() + datetime.timedelta(days=days)
        if not period and not wake and 1 <= h <= 6:
            h += 12
        return int(secs(day, h))
    # 0 o'clock only comes from a 24 h time ("00:00"): it is never the afternoon.
    hours = [h] + ([h + 12] if not period and 0 < h < 12 and not wake else [])
    best = None
    for hour in hours:
        left = secs(now.date(), hour)
        if left <= 0:
            left = secs(now.date() + datetime.timedelta(days=1), hour)
        best = left if best is None else min(best, left)
    return int(best)


def clock_hhmm(text):
    """«08:30» for a clock time said in normalized text, or None. Without a period the hour is taken as said
    (8 -> 08:00), unlike clock_seconds: a routine at 8 is at 8 in the morning. Used by the routines."""
    m = re.search(CLOCK, text)
    if not m:
        return None
    h, minute = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3):
        minute = {"media": 30, "cuarto": 15}.get(m.group(3)) or int(m.group(3))
    if m.group(4):
        h, minute = h - 1, 60 - ({"cuarto": 15}.get(m.group(4)) or int(m.group(4)))
    period = m.group(5)
    if not period:
        found = re.search(PERIOD, text)
        period = found.group(1) if found else None
    if period in ("tarde", "noche") and h < 12:
        h += 12
    elif period in ("noche", "madrugada") and h == 12:
        h = 0
    if h < 0 or h > 23 or minute < 0 or minute > 59:
        return None
    return "%02d:%02d" % (h, minute)


def routine_order(remainder):
    """The order inside a routine phrase: «buenos días» for anything about the briefing, else what was said."""
    order = re.sub(CLOCK, "", remainder)
    order = re.sub(PERIOD, "", order).strip(" ,.")
    while ROUTINE_LEAD.match(order):
        order = ROUTINE_LEAD.sub("", order, count=1)
    if ROUTINE_REMIND.match(order):
        return {"say": "Las rutinas repiten una orden, como el briefing o la música. Para un aviso diario, pídeme "
                       "que te dé el briefing; para uno suelto, «recuérdame en 20 minutos…»."}
    if ROUTINE_ORDER.search(order):
        return "buenos días"
    return order or {"say": "¿Qué quieres que haga a esa hora?"}


def routine_intent(text):
    """The intent for «todos los días a las 8 dame el briefing», or None when it is not a routine."""
    m = ROUTINE.match(text)
    if not m:
        return None
    from sereno.servicios import rutinas
    rest = m.group("rest").strip()
    when = clock_hhmm(rest)
    if not when:
        return {"say": "¿A qué hora? Por ejemplo: todos los días a las 8 dame el briefing."}
    try:
        days = rutinas.parse_days(m.group("days"))
    except ValueError as exc:
        return {"say": str(exc)}
    order = routine_order(rest)
    if isinstance(order, dict):
        return order
    item = {"time": when, "days": days, "text": order}
    return {"do": "routine_add", "time": when, "days": days, "text": order,
            "say": "Vale: %s." % rutinas.describe(item)}


def percent_in(text):
    m = re.search(r"(\d{1,3})\s*(%|por ?ciento)?", text)
    return max(0, min(100, int(m.group(1)))) if m else None


def relative(text):
    """"sube el volumen 20 puntos" / "baja un 10%" change it by that much; "sube el volumen al 50" sets it."""
    return bool(re.search(r"\b((?:sube|baja)(?:me|le)?|mas alto|mas bajo|mas fuerte|mas flojo)\b", text)) and \
        not re.search(r"\b(al?|hasta(?: el)?)\s+\d", text)


def initials(name):
    return "".join(w[0] for w in re.findall(r"[a-z0-9]+", norm(name)) if w)


def best_match(query, items, key=lambda x: x, threshold=0.6):
    """Fuzzy match a spoken name against a list (games, apps, devices). Returns the item or None."""
    q = norm(query)
    if not q:
        return None
    best, score = None, 0.0
    for item in items:
        name = norm(key(item))
        compact = re.sub(r"[^a-z0-9]", "", name)
        ini = initials(key(item))
        if q == name or q == ini or q.replace(" ", "") == compact:
            s = 1.0
        elif len(q) >= 2 and " " not in q and ini.startswith(q) and len(ini) - len(q) <= 1:
            s = 0.95
        # Only at the start of a word: "que" sits inside "bloquear" and a bare "qué" locked the PC.
        elif re.search(r"(^|\s)" + re.escape(q), name) or (len(name) > 3 and name in q):
            s = 0.9
        else:
            s = difflib.SequenceMatcher(None, q, name).ratio()
            qw = set(q.split())
            if qw and qw <= set(name.split()):
                s = max(s, 0.85)
        if s > score:
            best, score = item, s
    return best if score >= threshold else None


def strip_lead(text, words):
    for w in sorted(words, key=len, reverse=True):
        if text.startswith(w + " "):
            return text[len(w) + 1:].strip()
        if text == w:
            return ""
    return text


def drop_articles(text):
    return re.sub(r"^(el|la|los|las|a|al|en|de|del|un|una)\s+", "", text).strip()


def clean(raw):
    text = numbers_to_digits(norm(raw))
    text = re.sub(r"^(oye|hey|eh|venga|por favor|porfa)\s+", "", text)
    return re.sub(r"\s+(por favor|porfa|porfavor)$", "", text)


# Whole sentences only: a keyword search would turn "se me bloquea el juego" into locking the PC. The small model went
# back a song for "baja la música", paused for "play" and turned the volume up for "silencia el ordenador".
QUICK = re.compile(r"^(?:"
                   r"(?:sube|baja)(?:me|le)?(?: un poco| un poquito)?(?: mas)? (?:el|al|la|a la) (?:volumen|sonido|musica)"
                   r"(?: un poco| un poquito)?(?: mas)?(?: (?:al?|un) \d{1,3}(?: por (?:ciento|100))?)?|"
                   r"mas (?:alto|bajo|fuerte|flojo)|(?:pon el )?volumen al? \d{1,3}(?: por (?:ciento|100))?|"
                   r"(?:quita|silencia) el sonido|silencia el (?:pc|ordenador)|quita el silencio|"
                   r"(?:pon|activa|vuelve a poner) el sonido|"
                   r"(?:pausa|para|quita) la musica|pausa|(?:pausa|para) la cancion|"
                   r"(?:pon|reanuda|continua|sigue con) (?:la )?musica|(?:dale al )?play|reanuda|"
                   r"(?:(?:la )?siguiente|(?:pasa|salta) la|salta esta)(?: cancion)?|"
                   r"(?:(?:pasa|cambia) de|cambia la|(?:pon(?:me)? )?otra) cancion|"
                   r"(?:(?:vuelve a |pon )?la )?cancion anterior|(?:(?:pon )?la )?anterior|"
                   r"minimiza (?:todo|todas las ventanas)|(?:minimiza|maximiza) (?:esto|(?:la|esta) ventana)|"
                   r"(?:ensena|muestra)(?:me)? el escritorio|"
                   r"(?:adelanta|pasa|salta|cambia)(?: el| este| de)? tema(?: de ahora)?|siguiente tema|"
                   r"(?:silencia|mutea|apaga|activa|enciende) el micro(?:fono)?|"
                   r"que hora es|que dia es(?: hoy)?|cancela el apagado|bloquea el (?:pc|ordenador)|"
                   r"(?:que rutinas|mis rutinas)(?: tengo| hay)?(?: programadas)?|(?:las )?rutinas(?: programadas)?|"
                   r"(?:cancela|anula|borra|quita|elimina)\s+(?:(?:todas\s+)?las\s+rutinas?|(?:la\s+)?rutina)\b.*|"
                   r"(?:pausa|pausar|reanuda|reanudar|activa|desactiva|haz|ejecuta|lanza)\s+"
                   r"(?:(?:todas\s+)?las\s+rutinas?|(?:la\s+)?rutina)\b.*|"
                   r"(?:quita|borra|cancela|anula|elimina)\s+(?:el\s+|la\s+)?(?:recordatorio|temporizador|alarma)\b.*|"
                   r"(?:aplaza|pospon|retrasa)\b.*|"
                   r"(?:todos los dias|cada dia|todas las mananas|cada manana|de lunes a viernes|entre semana|"
                   r"(?:todos )?los fines de semana|(?:todos |cada )?los %(d)s"
                   r"(?:\s*(?:,|\by\b|\be\b)\s*(?:los |las )?%(d)s)*|cada %(d)s).*|"
                   r"(?:que (?:te )?(?:pedi|he pedido|te dije)(?: hoy| ayer| esta manana| esta tarde)?|"
                   r"que ordenes (?:he dado|te he dado|hay|tengo)(?: hoy| ayer| esta manana| esta tarde)?|"
                   r"ultimas ordenes|historial(?: de ordenes)?)"
                   r")$" % {"d": _DAY})


# A whole order that only says stop (idea from Freefall's is_stop). The wake word already cut the reply; the model
# used to read these as something to do: "basta" as goodnight, "cállate" as private mode. Not "para": with music on
# it most likely means the music, so it stays with the model.
STOP = re.compile(r"^(?:(?:basta|calla|callate|deja de hablar)(?: ya)?|ya vale)(?: jarvis)?$")

# Short moves on the window in front, said one after another while looking at it: whole phrases only, so "baja el
# volumen" or "baja a comprar pan" never scroll. The first match wins: "baja un poco" before "baja".
NAV = [(re.compile(r"^(?:%s)$" % pattern), key) for pattern, key in (
    (r"(?:baja|bajar|bajale|ve abajo|mas abajo|sigue bajando|baja mas)", "pagina_abajo"),
    (r"(?:baja|bajar|bajale|mas abajo) un poco(?: mas)?|un poco mas abajo", "abajo"),
    (r"(?:sube|subir|subele|ve arriba|mas arriba|sigue subiendo|sube mas)", "pagina_arriba"),
    (r"(?:sube|subir|subele|mas arriba) un poco(?: mas)?|un poco mas arriba", "arriba"),
    (r"(?:ve |vete |baja |vuelve )?(?:al final|abajo del todo|hasta abajo)", "final"),
    (r"(?:ve |vete |sube |vuelve )?(?:al principio|arriba del todo|hasta arriba)", "principio"),
    # "atrás, que no sé qué he hecho": the reason after it changes nothing.
    (r"(?:vuelve |ve |vete )?(?:para )?atras(?: un poco)?(?: que .*)?|(?:vuelve a la )?pagina (?:anterior|antes)",
     "atras"),
    (r"(?:ve |vete )?(?:hacia )?adelante|pagina siguiente", "adelante"),
    (r"(?:recarga|actualiza)(?: la pagina)?", "recargar"),
    (r"(?:abre )?(?:una )?nueva pestana", "nueva_pestana"),
    (r"(?:pasa a la |ve a la )?(?:siguiente pestana|pestana siguiente)", "pestana_siguiente"),
    (r"(?:vuelve a la |ve a la )?pestana anterior", "pestana_anterior"))]
NAV_MAX_REPEAT = 5
# Only moves repeat: "recarga, recarga" is a gun being reloaded.
NAV_REPEATS = {"pagina_abajo", "pagina_arriba", "abajo", "arriba", "atras", "adelante"}
# "Jarvis, baja" also means the volume: these move the page only with a page in front (ctx["reading"]).
VOLUME_LIKE = re.compile(r"^(?:baja|bajar|bajale|sube|subir|subele)\b")


def nav(text):
    """{"do": "nav", "key", "count"} for a short move ("baja, baja, baja" moves three times), else None."""
    words = text.split()
    for size in range(1, len(words) // 2 + 1):
        part = words[:size]
        if len(words) % size == 0 and words == part * (len(words) // size):
            text, count = " ".join(part), len(words) // size
            break
    else:
        count = 1
    key = next((key for pattern, key in NAV if pattern.match(text)), None)
    if not key or (count > 1 and key not in NAV_REPEATS):
        return None
    return {"do": "nav", "key": key, "count": min(count, NAV_MAX_REPEAT)}


# The small model reads these wrong: "baja discord" pressed its mute shortcut, "baja el rocket" launched the game,
# "baja chrome" minimised it. Whole sentences again, and only when the target is something that is there.
APP_ORDER = re.compile(
    r"^(?:(?:(?:sube|subele|baja|bajale)(?: un poco| un poquito)?(?: mas)?|silencia|mutea|calla|pon|"
    r"(?:quita el (?:sonido|silencio)|activa el sonido)(?= (?:a|al|de|del) ))(?: solo)?"
    r"(?: (?:el )?(?:volumen|sonido|audio))?(?: (?:a|al|de|del))?(?: (?:el|la))? )?"
    r"(?P<target>.+?)(?: un poco| un poquito| un \d{1,3}(?: por (?:ciento|100))?| al \d{1,3}(?: por (?:ciento|100))?)?$")
DEVICE_ORDER = re.compile(
    r"^(?P<verb>(?:pasa|cambia|pon|manda|devuelve)(?:me|lo|melo)?(?: (?:el )?(?:sonido|audio)| la salida)?"
    r"(?: a| al| en| por)?|(?:quiero )?(?:oirlo|escucharlo) (?:en|por)|que (?:suene|se oiga) (?:en|por)|usa|"
    r"salida(?: a| por)?|sonido (?:a|en|por))(?: (?:el|la|los|las))? (?P<target>.+)$")
DEVICE_WORDS = {"headset": ("cascos", "auriculares", "headset"), "monitor": ("tele", "television", "tv", "monitor"),
                "speaker": ("altavoces", "altavoz", "bafles"), "pad": ("mando", "dualsense")}
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "vivaldi.exe", "opera.exe", "brave.exe"}


def match_app(target, ctx):
    """The one audio session that `target` names: whole name, "el juego", "el navegador" or a word of the name."""
    apps = ctx.get("apps", [])
    games = {norm(g["name"]) for g in ctx.get("games", [])}
    for wanted in (lambda a: norm(a["name"]) == target,
                   lambda a: target == "juego" and norm(a["name"]) in games,
                   lambda a: target == "navegador" and a["app"].lower() in BROWSERS,
                   lambda a: len(target) >= 4 and target in norm(a["name"]).split()):
        found = [a for a in apps if wanted(a)]
        if found:
            return found[0] if len(found) == 1 else None
    return None


def app_order(app, text):
    """What `text` asks of this app's volume, else None."""
    def intent(say, **change):
        return dict({"do": "app", "app": app["app"], "say": say % app["name"]}, **change)

    if re.search(r"\b(silencia|mutea|calla|quita el sonido)\b", text):
        return intent("%s silenciado.", mute=True)
    if re.search(r"\b(quita el silencio|desmutea|desilencia|activa)\b", text):
        return intent("%s con sonido.", mute=False)
    down = re.search(r"\b(baja|bajale|mas bajo|mas flojo)\b", text)
    pct = percent_in(text)
    if pct is not None and not relative(text):
        return intent("%%s al %d%%%%." % pct, level=pct)
    if pct is None and not down and not re.search(r"\b(sube|subele|mas alto|mas fuerte)\b", text):
        return None
    step = pct if pct is not None else 15
    return intent("Bajo %s." if down else "Subo %s.", delta=-step if down else step)


def audio_order(text, ctx):
    """Per-app volume or output device for a sentence that says nothing else, else None."""
    m = DEVICE_ORDER.match(text)
    if m:
        target, devices = m["target"], ctx.get("devices", [])
        kind = next((k for k, words in DEVICE_WORDS.items() if target in words), None)
        named = any(target in norm(d["label"]).split() for d in devices)
        # "pon la tele" may mean watching it: a bare "pon" only switches to something you listen on.
        if (kind or named) and not (m["verb"] in ("pon", "ponme") and kind == "monitor"):
            dev = match_device(target, devices)
            if dev:
                return {"do": "device", "id": dev["id"], "say": "Sonido por %s." % dev["label"]}
    m = APP_ORDER.match(text)
    app = match_app(m["target"], ctx) if m else None
    return app_order(app, text) if app else None


WINDOW_VERBS = {"cierr": "cerrar", "cerra": "cerrar", "minim": "minimizar", "maxim": "maximizar"}
OPEN_ORDER = re.compile(
    r"^(?:(?:me|puedes|podrias|quiero|que|vamos a) )*"
    r"(?:(?P<window>cierra|cerrar|minimiza|minimizar|maximiza|maximizar)|abre(?:me)?|abres|abras|abrir(?:me)?|lanza(?:me)?|"
    r"lanzar|inicia|iniciar|arranca|arrancar|ejecuta|ejecutar|(?:juega|jugar) al?) (?:(?:el|la|los|las) )?(?P<target>.+)$")


def open_installed(said, ctx, least=0.0):
    """The intent that opens the game or program that `said` names, whoever installed it, else None."""
    games = ctx.get("games", [])
    name = nombres.find(said, [g["name"] for g in games] + list(ctx.get("programs", ())), least=least)
    # Steam's games are in the Start menu too, some without the colon of their name.
    game = next((g for g in games if name and norm(g["name"]) == norm(name)), None)
    if game:
        return {"do": "game", "appid": game["appid"], "say": "Lanzando %s." % game["name"]}
    return {"do": "files", "op": "abrir_programa", "nombre": name} if name else None


def open_order(text, ctx):
    """Opening (or closing) one thing this PC surely has, else None. The model only repeated its name back."""
    m = OPEN_ORDER.match(text)
    if not m:
        return None
    target = m["target"]
    site = target in ventanas.SITES
    intent = open_installed(target, ctx, least=1.0 if site else nombres.SURE)
    if m["window"]:
        # "Todo" is every window, not Microsoft To Do.
        known = (intent or site) and target != "todo"
        return {"do": "window", "action": WINDOW_VERBS[m["window"][:5]], "name": target} if known else None
    if intent and intent["do"] == "game":
        return intent
    if intent or site:
        return dict(intent or {"do": "web", "site": target}, quiet=True)
    button = next((a["id"] for a in ctx.get("actions", []) if target in APP_WORDS.get(a["id"], ())), None)
    return {"do": "action", "id": button, "say": None} if button else None


def quick(raw, ctx):
    """The intent for an order clear enough to run without asking the model, else None."""
    text = clean(raw)
    if STOP.match(text):
        return {"do": "hush"}
    moves = nav(text)
    if moves and (ctx.get("reading", True) or not VOLUME_LIKE.match(text)):
        return moves
    audio = audio_order(text, ctx)
    if audio:
        return audio
    opening = open_order(text, ctx)
    if opening:
        return opening
    if not QUICK.match(text):
        return None
    intent = interpret(raw, ctx)
    return intent if intent.get("do") else None


def interpret(raw, ctx):
    """ctx: games [{appid, name}], apps [{app, name}] (audio sessions), devices [{id, name}], actions [{id, label}],
    programs (names)."""
    original = raw.strip()
    text = clean(raw)
    if not text:
        return {"say": "No te he oído. Prueba otra vez."}

    if re.search(r"\b(ayuda|que puedes hacer|que sabes hacer|comandos)\b", text):
        return {"say": HELP}

    # Typing must win over everything else: whatever comes after "escribe" (or "dicta") is literal text.
    m = re.match(r"^(escribe|escribir|teclea|dicta|dictar)\s+(.+)$", text)
    if m:
        lead = re.match(r"^\s*\S+\s+", original)
        literal = original[lead.end():] if lead else m.group(2)
        return {"do": "type", "text": literal, "say": "Escrito."}

    # Routines before reminders: "todos los días a las 8 dame el briefing" is a routine, not an alarm.
    if re.search(r"\b(que rutinas|mis rutinas)\b|\brutinas programadas\b|^rutinas\b", text):
        return {"do": "routines"}
    if re.search(r"^(?:pausa|pausar|suspende|suspender|para|parar)\s+(?:todas\s+)?las\s+rutinas\b", text):
        return {"do": "routine_pause", "on": True, "say": "Rutinas en pausa."}
    if re.search(r"^(?:reanuda|reanudar|activa|reactiva|vuelve\s+a\s+activar|quita\s+la\s+pausa\s+de)\s+(?:todas\s+)?las\s+rutinas\b",
                 text):
        return {"do": "routine_pause", "on": False, "say": "Rutinas reanudadas."}
    m = re.match(r"^(?:haz|hazme|ejecuta|lanza|corre|quiero)\s+(?:la\s+)?rutina\b\s*(.*)$", text)
    if m:
        return {"do": "routine_run", "text": m.group(1).strip(" ,.") or None}
    m = re.match(r"^(desactiva|deshabilita|apaga)\s+(?:la\s+)?rutina\b\s*(.*)$", text)
    if m:
        return {"do": "routine_enable", "on": False, "text": m.group(2).strip(" ,.") or None}
    m = re.match(r"^(activa|habilita|reactiva)\s+(?:la\s+)?rutina\b\s*(.*)$", text)
    if m:
        return {"do": "routine_enable", "on": True, "text": m.group(2).strip(" ,.") or None}
    m = re.match(r"^(cancela|anula|borra|quita|elimina)\s+(?:(?:todas\s+)?las\s+rutinas?|(?:la\s+)?rutina)\b\s*(.*)$", text)
    if m:
        rest = m.group(2).strip(" ,.")
        return {"do": "cancel_routines", "time": clock_hhmm(text), "text": rest or None}
    routine = routine_intent(text)
    if routine:
        return routine

    # Moving a reminder before creating one: "aplaza la pizza 10 minutos".
    m = re.match(r"^(aplaza|pospon|retrasa)\b(.*)$", text)
    if m:
        rest = m.group(2)
        secs = seconds_in(text) or clock_seconds(text, datetime.datetime.now())
        if not secs:
            return {"say": "¿Cuánto lo aplazo? Por ejemplo: aplaza la pizza 10 minutos."}
        what = re.sub(r"(?:en|dentro de|de)?\s*" + DURATION, "", rest)
        what = re.sub(r"\ba la una\b", "a la 1", what)
        what = re.sub(CLOCK, "", what)
        what = re.sub(PERIOD + r"|\b(?:pasado )?manana\b", "", what)
        what = re.sub(r"^(?:el|la|los|las)?\s*(?:recordatorio|temporizador|alarma)"
                      r"(?:\s+(?:de|del|para))?\s*", "", what.strip())
        what = drop_articles(re.sub(r"^(?:que\s+me\s+recuerdes?\s+(?:de\s+)?)", "", what.strip(" ,.")))
        return {"do": "snooze_reminder", "seconds": secs, "text": what or None}

    # One reminder by name before the blanket "cancela los recordatorios".
    m = re.match(r"^(quita|borra|cancela|anula|elimina|para)\s+(?:el\s+|la\s+)?(?:recordatorio|temporizador|alarma)"
                 r"(?:\s+(?:de|del|para|que me recuerdes? de|que me recuerdes?)\s*(.*))?$", text)
    if m and m.group(2):
        return {"do": "cancel_reminder", "text": drop_articles(m.group(2).strip(" ,."))}

    m = re.match(r"^(recuerdame|avisame|recordatorio|temporizador|alarma|pon un temporizador|pon una alarma)\b(.*)$", text)
    if m:
        secs = seconds_in(text) or clock_seconds(text, datetime.datetime.now())
        if not secs:
            return {"say": "¿Dentro de cuánto? Por ejemplo: recuérdame en 10 minutos sacar la pizza."}
        what = re.sub(r"(?:en|dentro de|de)?\s*" + DURATION, "", m.group(2))
        what = re.sub(r"\ba la una\b", "a la 1", what)
        what = re.sub(CLOCK, "", what)
        what = re.sub(PERIOD + r"|\b(?:pasado )?manana\b|\by\b(?=\s*$)", "", what).strip()
        what = re.sub(r"^(que|de|para)\s+", "", what).strip() or "Se acabó el tiempo"
        return {"do": "remind", "seconds": secs, "text": what[:120]}

    if re.search(r"\b(quita|desactiva|sal del|salir del|apaga|termina)\b.*\bmodo privado\b", text):
        return {"do": "private", "on": False}
    if re.search(r"\b(modo privado|deja de escuchar(me)?|no me escuches|para de escuchar(me)?)\b", text):
        return {"do": "private", "on": True}

    if re.search(r"\b(cancela|anula|borra|quita)\b.*\b(recordatorios?|temporizador(es)?|alarmas?)\b", text):
        return {"do": "cancel_reminders"}

    if re.search(r"\b(cancela|anula|para)\b.*\b(apagado|apagar|reinicio)\b", text):
        return {"do": "action", "id": "cancelshutdown", "say": "Apagado cancelado."}

    if re.search(r"\b(apaga|apagar)\b.*\b(pantalla|monitor)\b", text):
        return {"do": "action", "id": "monitoroff", "say": "Pantalla apagada."}

    if re.search(r"\b(apaga|apagar|apagate)\b", text) and not re.search(r"\b(micro|microfono|sonido|volumen|musica)\b", text):
        secs = seconds_in(text)
        if secs:
            return {"do": "shutdown_in", "seconds": secs, "confirm": "¿Apago el PC dentro de %s?" % human_time(secs),
                    "say": "Apagaré el PC en %s." % human_time(secs)}
        return {"do": "action", "id": "shutdown", "confirm": "¿Apago el PC? Tendrás 15 segundos para cancelarlo.", "say": "Apagando el PC en 15 segundos."}

    if re.search(r"\b(reinicia|reiniciar|reinicio)\b", text):
        return {"do": "action", "id": "restart", "confirm": "¿Reinicio el PC?", "say": "Reiniciando en 15 segundos."}

    # Anchored: it shuts the PC down, so "dile buenas noches a mi madre" must not count.
    if re.search(r"^(?:jarvis )?(buenas noches|me voy a (dormir|acostar|la cama)|me acuesto)\b", text):
        return {"do": "goodnight", "shutdown": 15, "confirm": "Buenas noches. ¿Apago el PC?",
                "say": "Buenas noches. Apago el PC en 15 segundos; si no quieres, dale a cancelar."}

    if re.search(r"\b(suspende|suspender|a dormir|duerme|hibernar?)\b", text):
        return {"do": "action", "id": "sleep", "confirm": "¿Suspendo el PC?", "say": "Suspendiendo el PC."}

    if re.search(r"\b(bloquea|bloquear)\b", text):
        return {"do": "action", "id": "lock", "say": "PC bloqueado."}

    if re.search(r"\b(que horas? es|la hora|dime la hora|hora es)\b", text) or re.match(r"^que horas?$", text):
        return {"do": "time"}
    if re.search(BRIEFING, text):
        return {"do": "briefing"}
    if HISTORY.search(text):
        day = "ayer" if re.search(r"\bayer\b", text) else ("hoy" if re.search(r"\b(hoy|esta manana|esta tarde)\b", text) else None)
        return {"do": "history", "day": day}
    if re.search(r"\b(que dia es|que fecha|dia es hoy)\b", text):
        return {"do": "date"}
    if re.search(r"\b(que suena|que cancion|que esta sonando|quien canta)\b", text):
        return {"do": "playing"}
    if re.search(r"\b(como va|como esta|estado|temperatura|rendimiento|cpu|ram|grafica|gpu)\b", text) and \
            not re.search(r"\b(abre|lanza)\b", text):
        return {"do": "status"}
    if re.search(r"\b(candidaturas?|me han contestado de (las ofertas|las empresas)|"
                 r"alguna respuesta de (trabajo|las empresas))\b", text):
        return {"do": "applications"}
    if re.search(r"\b(correos?|e-?mails?|mails?|bandeja|me ha llegado algo al correo)\b", text) and \
            not re.search(r"\b(abre|abrir|abreme|lanza|manda|envia|redacta)\b", text):
        return {"do": "mail"}
    if re.search(r"\b(notificaciones|tengo (algun )?mensajes?|me ha escrito|leeme los mensajes)\b", text):
        return {"do": "notifications"}
    if re.search(r"\b(recordatorios|que tengo pendiente|alarmas)\b", text):
        return {"do": "reminders"}

    # Microphone before generic mute so "silencia el micro" does not mute the speakers.
    if re.search(r"\b(micro|microfono)\b", text):
        if re.search(r"\b(activa|enciende|abre|quita el silencio|desmutea|desilencia)\b", text):
            return {"do": "mic", "on": False, "say": "Micrófono activado."}
        if re.search(r"\b(silencia|mutea|apaga|desactiva|cierra|calla)\b", text):
            return {"do": "mic", "on": True, "say": "Micrófono silenciado."}
        return {"do": "mic", "toggle": True}

    # Output device: "pon los auriculares", "salida altavoces", "cambia el sonido a la tele".
    m = re.search(r"\b(?:salida|sonido por|sonido en|cambia (?:el sonido |la salida )?a|pasa(?: el sonido)? a|pon (?:el sonido en )?(?:los|las|el|la)?)\s*(.+)$", text)
    if m and ctx.get("devices"):
        dev = match_device(m.group(1), ctx["devices"])
        if dev:
            return {"do": "device", "id": dev["id"], "say": "Sonido por %s." % dev["label"]}

    # Per-app volume: "discord al 20", "baja spotify", "silencia discord".
    for app in ctx.get("apps", []):
        aname = norm(app["name"])
        if aname and re.search(r"\b%s\b" % re.escape(aname), text):
            intent = app_order(app, text)
            if intent:
                return intent

    if re.search(r"\b(volumen|(?:sube|baja)(?:me|le)?|mas alto|mas bajo|mas fuerte|mas flojo)\b", text) and \
            not re.search(r"\b(abre|busca)\b", text):
        pct = percent_in(text)
        if pct is not None and not relative(text):
            return {"do": "volume", "level": pct, "say": "Volumen al %d%%." % pct}
        step = pct if pct is not None else 10
        if re.search(r"\b(baja(?:me|le)?|mas bajo|mas flojo)\b", text):
            return {"do": "volume", "delta": -step, "say": "Bajo el volumen."}
        return {"do": "volume", "delta": step, "say": "Subo el volumen."}

    # Unmute first: "quita el silencio" contains "silencio" and used to mute.
    if re.search(r"\b(quita el silencio|desmutea|desilencia|(?:activa|vuelve a poner) el sonido)\b|^pon el sonido$", text):
        return {"do": "mute", "on": False, "say": "Sonido activado."}
    if re.search(r"\b(silencia|mutea|silencio|calla|quita el sonido)\b", text):
        return {"do": "mute", "on": True, "say": "Silenciado."}

    if re.search(r"\b(siguiente|pasa(la)?|salta(la)?|adelanta|otra cancion|cambia (?:de|la) cancion|la proxima)\b", text):
        return {"do": "action", "id": "next", "say": ""}
    if re.search(r"\b(anterior|atras|la de antes|repite)\b", text):
        return {"do": "action", "id": "prev", "say": ""}
    # QUICK lets "para/pausa/quita la música" and "reanuda/pon la música" skip the model: they must land here, not
    # fall through to APP_WORDS ("musica" -> open Spotify).
    if re.search(r"^(pausa|pausar|para|parar|stop|(?:para|pausa|quita) la musica|para la cancion)$", text) or \
            re.search(r"\b(?:pausa|pausar) (?:la |esta )?(?:musica|cancion|reproduccion)\b", text) or \
            re.search(r"\b(?:pausa|pausar)(?: esto| un momento| por favor| spotify)?$", text):
        return {"do": "media", "play": False, "say": ""}
    if re.search(r"^((?:dale al )?play|reproduce|reproducir|continua|sigue|dale|reanuda|"
                 r"(?:pon|reanuda|continua|sigue con) (la )?musica|pon algo)$", text):
        return {"do": "media", "play": True, "say": ""}

    m = re.match(r"^(?:busca|buscar|googlea)\s+(?:en\s+)?youtube\s+(.+)$", text) or \
        re.match(r"^pon\s+en\s+youtube\s+(.+)$", text) or re.match(r"^(?:busca|buscar)\s+(.+)\s+en\s+youtube$", text)
    if m:
        return {"do": "search", "where": "youtube", "query": m.group(1), "say": "Buscando en YouTube."}
    m = re.match(r"^(?:busca|buscar|googlea|que es|quien es)\s+(?:en google\s+)?(.+)$", text)
    if m:
        return {"do": "search", "where": "google", "query": m.group(1), "say": "Buscando %s." % m.group(1)}

    if re.search(r"\b(minimiza|minimizar|esconde)\b.*\b(todo|todas|ventanas)\b", text) or \
            re.search(r"\b((?:ensena|muestra)(?:me)?|ver) el escritorio\b", text):
        return {"do": "window", "action": "minimizar_todo"}
    m = re.match(r"^(minimiza|maximiza) (?:esto|(?:la|esta) ventana)$", text)
    if m:
        return {"do": "window", "action": WINDOW_VERBS[m.group(1)[:5]]}
    m = re.match(r"^(cierra|cerrar|minimiza|minimizar|maximiza|maximizar)\s+(?:el |la |los |las )?(.+)$", text)
    if m and m.group(2) not in ("sesion", "todo"):
        return {"do": "window", "action": WINDOW_VERBS[m.group(1)[:5]], "name": m.group(2)}
    m = re.match(r"^(?:abre|abreme|entra en|ve a)\s+(?:la (?:web|pagina) de\s+)?(netflix|twitch|mi correo|el correo|"
                 r"gmail|outlook|whatsapp|prime video|disney plus|instagram|twitter|reddit|chatgpt|"
                 r"\S+(?: punto | )(?:com|es|net|org|tv))$", text)
    if m:
        # norm() dropped the dot of "marca.com"; put it back.
        return {"do": "web", "site": re.sub(r"(?: punto | )(com|es|net|org|tv)$", r".\1", m.group(1))}

    if re.search(r"\b(captura|pantallazo)\b", text):
        return {"do": "action", "id": "gameshot", "say": "Captura hecha."}
    if re.search(r"\b(clip|guarda (lo|los) ultimo)\b", text):
        return {"do": "action", "id": "clip", "say": "Clip guardado."}
    if re.search(r"\b(graba|grabar|grabacion)\b", text):
        return {"do": "action", "id": "record", "say": "Grabación alternada."}

    wants_game = re.match(r"^(juega|jugar|quiero jugar|vamos a jugar|echa|echar)\b", text)
    target = strip_lead(text, ["abre", "abrir", "lanza", "lanzar", "ejecuta", "inicia", "arranca", "juega a",
                               "jugar a", "juega al", "jugar al", "juega", "jugar", "pon", "quiero jugar a",
                               "vamos a jugar a", "echa un", "echar un"])
    # A bare word with no verb only counts on a near-exact name: speech recognition turned "qué horas" into
    # "quedarás", which fuzzy-matched "Bloquear" and locked the PC.
    loose = 0.6 if target != text else 0.9
    target = drop_articles(target)
    if target:
        game = best_match(target, ctx.get("games", []), key=lambda g: g["name"], threshold=loose)
        for action_id, words in APP_WORDS.items():
            if any(re.search(r"\b%s\b" % re.escape(w), target) for w in words):
                if not game or norm(game["name"]) != target:
                    return {"do": "action", "id": action_id, "say": None}
        if game:
            return {"do": "game", "appid": game["appid"], "say": "Lanzando %s." % game["name"]}
        action = best_match(target, ctx.get("actions", []), key=lambda a: a["label"], threshold=loose)
        if action:
            return {"do": "action", "id": action["id"], "say": None}
        program = nombres.find(target, ctx.get("programs", ())) if target != text else None
        if program:
            return {"do": "files", "op": "abrir_programa", "nombre": program}
        if wants_game:
            return {"say": "No encuentro %s entre tus juegos de Steam." % target}

    return {"say": "No te he entendido. Di \"ayuda\" para ver lo que sé hacer."}


def match_device(query, devices):
    q = norm(query)
    q = re.sub(r"^(los|las|el|la)\s+", "", q)
    kinds = {"headset": ["auricular", "cascos", "casco", "headset", "cabeza"],
             "monitor": ["tele", "television", "tv", "monitor", "pantalla", "hdmi"],
             "speaker": ["altavoz", "altavoces", "bafles", "speakers"],
             "pad": ["mando", "dualsense", "controller"]}
    for kind, words in kinds.items():
        if any(w in q for w in words):
            matches = [d for d in devices if d.get("kind") == kind]
            if len(matches) == 1:
                return matches[0]
            if matches:
                return best_match(q, matches, key=lambda d: d["label"]) or matches[0]
    return best_match(q, devices, key=lambda d: d["label"])


def human_time(secs):
    if secs >= 3600 and secs % 3600 == 0:
        h = secs // 3600
        return "%d hora%s" % (h, "" if h == 1 else "s")
    if secs >= 60:
        m = round(secs / 60)
        return "%d minuto%s" % (m, "" if m == 1 else "s")
    return "%d segundo%s" % (secs, "" if secs == 1 else "s")
