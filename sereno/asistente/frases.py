"""What a short answer means: a yes or a no to a pending question, a question, or a request for data."""
import re

from sereno.asistente import reglas


QUESTION = re.compile(r"^\W*(qu[eé]|c[oó]mo|cu[aá]l(es)?|cu[aá]nto|qui[eé]n(es)?|d[oó]nde|cu[aá]ndo|por qu[eé]|sabes|"
                      r"te acuerdas|recuerdas)\b|\?\s*$", re.I)


YES = re.compile(r"^\W*(s[ií]|vale|venga|dale|claro|ok|okay|adelante|hazlo|confirmo|de acuerdo|perfecto)\b", re.I)


# A typed or spoken order that is nothing but the answer to "¿apago?"; anything longer is a new order.
_YES_WORD = r"(s[ií]|vale|venga|dale|claro|ok|okay|adelante|hazlo|confirmo|de acuerdo|perfecto)\b"
ONLY_YES = re.compile(r"^\W*%s(\W*(%s|por favor|jarvis|ap[aá]galo|que s[ií]\b))*\W*$" % (_YES_WORD, _YES_WORD), re.I)
_NO_WORD = r"(no|cancela(lo)?|anula(lo)?|d[eé]jalo|olv[ií]dalo|mejor no)\b"
ONLY_NO = re.compile(r"^\W*%s(\W*(%s|gracias|jarvis))*\W*$" % (_NO_WORD, _NO_WORD), re.I)
# After a yes, only a no aimed at the action takes it back: "sí, no te preocupes" is still a yes.
# "vale, cancela", "claro que no", "ok, déjalo" and "sí... no, no" start like a yes but take it back: they used to run a
# pending shutdown. A bare "no" after the yes stays a yes ("sí, no te preocupes").
TAKE_BACK = re.compile(r"\bno (lo |la |le )?(hagas|apagues|borres|sigas)\b|\bmejor no\b|^\W*vale\W+para\W*(ya)?\W*$"
                       r"|\b(cancela|cancelalo|anula|anulalo|espera|d[eé]jalo|olv[ií]dalo|quieto|para ya)\b"
                       r"|\bque no\b|\bno\W+no\b|\W\s*no\W*$", re.I)


GOODNIGHT = re.compile(r"buenas noches|dormir|acuest|acostar|a la cama|hasta manana")


def is_yes(text):
    """True for a spoken yes ("sí", "vale, hazlo"); "vale, no lo hagas", "déjalo" or "para" are a no."""
    return bool(YES.match(text)) and not TAKE_BACK.search(text)


# "¿Puedes recordar que soy alérgico a las nueces?" is a request phrased as a question; "¿recuerdas que...?" is not.
REMEMBER_ME = re.compile(r"\b(recuerda|recordar|recuerdalo|acuerdate|apunta|apuntate|guarda|memoriza|que sepas|"
                         r"no (?:te )?olvides)\b")


def is_question(text):
    text = (text or "").strip()
    if not QUESTION.search(text):
        return False
    plain = reglas.norm(text)
    return not (REMEMBER_ME.search(plain) and not re.match(r"^(te acuerdas|recuerdas|sabes)\b", plain))


# An order that wants something told back, anywhere in it: "busca el cine y dime qué horario hay".
_ASKING = r"(?:qu[eé]|cu[aá]l(?:es)?|cu[aá]nt[oa]s?|cu[aá]ndo|d[oó]nde|qui[eé]n(?:es)?|c[oó]mo)\b"
ASKS_DATA = re.compile(r"\b(?:(?:dime|dimelo|cu[eé]ntame|l[eé]eme|av[ií]same)\b|%s)|\?" % _ASKING, re.I)
TELL_ME = re.compile(r"\b(?:dime|cuentame|leeme)(?:l[oa]s?)?\b")
# Two that only look like it: what to search for ("busca en Google cómo quitar manchas") and a favour ("¿puedes abrir…?").
SEARCHED = re.compile(r"\b(?:busca(?:me|r|rme)?|googlea)(?:\s+en\s+\w+)?\s+%s" % _ASKING, re.I)
FAVOUR = re.compile(r"^\W*(?:me\s+)?(?:puedes|podr[ií]as)\b(.*)\?\W*$", re.I | re.S)


def asks_data(text):
    return bool(ASKS_DATA.search(SEARCHED.sub(" ", FAVOUR.sub(r"\1", text or ""))))
