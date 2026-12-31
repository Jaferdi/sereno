"""What the on-screen agent does without a model, which takes over a second to choose each step: writing to a chat and
going somewhere by its name.

known(goal) gives a function that is asked each turn, with what the window shows, for the next plan, in the model's own
format: pantalla.run checks it and carries it out the same way. It answers None as soon as the window does not have,
letter by letter, what the user named, and the model goes on from there. Knowing what comes next, it waits for that and
not for the whole window to stand still ("hasta")."""
import re

from sereno.windows import pantalla
from sereno.windows.pantalla import norm


# The goals herramientas.to_intent writes for the "mensaje" tool.
MESSAGE = re.compile(r"manda a ([^:]+): (.+)", re.S)
CHAT = re.compile(r"abre el chat de (.+)")

# "Escribir un mensaje para Paco", "Enviar mensaje a @paco": the field says who will get what is written in it.
WRITE_TO = re.compile(r"^(?:escrib\w+|env\w+|mensaje|type|send|message)\b.*?(?:\b(?:a|al|para|to)\b|(?=[@#])) *(.+)")
# Where a chat is looked for: a field in WhatsApp; in Discord, a button that opens one.
SEARCH = re.compile(r"^(?:busca|search|find)\w* .*\b(?:chats?|conversa\w+)\b|^quick switcher$")
# What a chat's row says after its name: when it was last used and the last message in WhatsApp; what it is, in Discord.
AFTER_NAME = re.compile(r" (?:\d{1,2}:\d\d|ayer|lunes|martes|miercoles|jueves|viernes|sabado|domingo"
                        r"|\d{1,2}/\d{1,2}/\d{2,4})\b| \((?:mensaje|direct|group)\b|, (?:usuario|user),")
GROUP = re.compile(r"^(?:el |la )?(?:grupo|chat)(?: del?(?: la| los| las)?)? (?=.)")

VERB = re.compile(r"^(?:(?:ve(?:te)?|ir|entrar?|abr(?:e|ir)|pulsar?|da(?:le|r)?|ha(?:z|cer) clic|pinchar?|tocar?|seleccionar?"
                  r"|elige)\b *)?(?:(?:a|al|en|sobre|hasta)\b *)?")
KIND = re.compile(r"^(?:(?:el|la|los|las) )?(?:boton|pestana|carpeta|apartado|seccion|opcion|menu|enlace|pagina)"
                  r"(?: del?(?: la| los| las)?)? (?=.)")
ARTICLE = re.compile(r"^(?:el|la|los|las) (?=.)")
AND_THEN = re.compile(r"(?:,| y | despues | luego | entonces )+(?:(?:despues|luego|entonces) )*")
KEYS = ((re.compile(r"(?:abr\w+ )?(?:una )?(?:nueva pestana|pestana nueva)"), "nueva pestaña"),
        (re.compile(r"(?:ve|vete|ir|volver|vuelve|regresar?) (?:hacia )?(?:atras|a la pagina (?:anterior|de antes))"
                    r"(?: en (?:la pagina|el navegador))?"), "atrás"),
        (re.compile(r"(?:recarga|actualiza|refresca)r?(?: (?:la|esta) (?:pagina|pestana))?"), "recargar"))
# Still opening: WhatsApp shows fewer controls than this, and in a browser the page is not there yet.
LOADING = 20
SITES = ("discord.com", "web.whatsapp.com")


def known(goal):
    message, chat = MESSAGE.fullmatch(goal), CHAT.fullmatch(goal)
    if message or chat:
        return Chat(*(message or chat).groups())
    return Go(goal)


def _plan(*steps, say="", until=None):
    return {"falta": "", "frase": say, "hasta": until,
            "pasos": [{"accion": do, "control": element and element["label"], "texto": text}
                      for do, element, text in steps]}


def _plain(name):
    """What is said out loud of a name: "Paco 💙" and "@paco" are Paco."""
    return " ".join(re.findall(r"\w+", re.sub(r"\((?:tu|you)\)", "", norm(name))))


def _bare(name):
    """"el grupo de pádel", "Grupo Pádel" and "Pádel" are the same chat."""
    return GROUP.sub("", _plain(name))


class Chat:
    def __init__(self, to, text=None):
        self.to, self.text, self.chat = to, text, _bare(to)
        self.waited = self.opened = self.searched = self.pressed = self.sent = False

    def __call__(self, elements, changed):
        box = self._box(elements)
        if self.sent:
            return _plan(say="Enviado a %s." % self.to) if box and not box.get("value") else None
        if box and not self.text:
            return _plan(say="Ya tienes delante el chat de %s." % self.to)
        if box:
            self.sent = True
            return _plan(("escribir", box, self.text), ("tecla", None, "enter"),
                         until=lambda now: self._box(now) and not self._box(now).get("value"))
        if self.pressed:
            return None  # another chat opened
        row = self._row(elements)
        if row:
            self.pressed = True
            return _plan(("pulsar", row, None), until=self._box)
        search = self._search(elements)
        if not search and not self.waited and (len(elements) < LOADING or pantalla.site_of(elements) in SITES):
            self.waited = True
            return _plan(("esperar", None, None), until=lambda now: self._there(now) or self._search(now))
        # "mi madre" is not what her chat is called: the model knows better what to look for.
        if not search or self.searched or self.chat.startswith("mi "):
            return None
        if search["role"] in pantalla.TYPABLE:
            self.searched = True
            return _plan(("escribir", search, GROUP.sub("", self.to)), until=self._there)
        if self.opened:
            return None
        self.opened = True
        return _plan(("pulsar", search, None),
                     until=lambda now: (self._search(now) or search)["role"] in pantalla.TYPABLE)

    def _box(self, elements):
        """The field that writes to that chat."""
        for e in elements:
            said = e["role"] == "campo" and WRITE_TO.match(norm(e["name"]))
            if said and _bare(said[1]) == self.chat:
                return e
        return None

    def _search(self, elements):
        found = [e for e in elements if e["role"] in pantalla.TYPABLE + ("botón",) and SEARCH.match(norm(e["name"]))]
        return next((e for e in found if e["role"] in pantalla.TYPABLE), found[0] if found else None)

    def _there(self, elements):
        """The chat itself is in sight. With only the start of its name, more of them may be on their way."""
        return self._box(elements) or self.chat in self._chats(elements)

    def _chats(self, elements):
        chats = {}
        for e in elements:
            name = norm(e["name"])
            who = _bare(AFTER_NAME.split(name)[0])
            # Discord's list of chats stays behind what its search finds.
            if e["role"] in ("celda", "elemento", "enlace") and (who not in chats or ", usuario," in name):
                chats[who] = e
        return chats

    def _row(self, elements):
        """The chat, by its whole name or, once searched for, by the start of the only one that has it."""
        chats = self._chats(elements)
        found = [self.chat] if self.chat in chats else \
            [name for name in chats if self.searched and name.startswith(self.chat + " ")]
        if len(found) != 1:
            return None
        self.chat = found[0]
        return chats[self.chat]


class Go:
    def __init__(self, goal):
        self.left, self.key = norm(goal).strip(" ."), None

    def __call__(self, elements, changed):
        if not changed and self.key != "recargar":
            return None
        if self.key:
            return _plan(say="Listo.")
        if pantalla.address_bar(elements):
            key = next((key for said, key in KEYS if said.fullmatch(self.left)), None)
            if key:
                self.key = key
                return _plan(("tecla", None, key))
        while self.left:
            found, self.left = self._next(elements)
            if not found:
                return None
            if found.get("state") != "seleccionado":
                # One that was there all along (a side menu) is no sign that the press has had its effect.
                return _plan(("pulsar", found, None), until=None if self.left and self._next(elements)[0] else
                             lambda now: not self.left or self._next(now)[0])
        return _plan(say="Listo.")

    def _next(self, elements):
        """(control, what is left to do): the longest start of what is left that names one, since names have an "and"
        in them too («Bluetooth y dispositivos»)."""
        ends = [(len(self.left), len(self.left))] + [m.span() for m in AND_THEN.finditer(self.left)][::-1]
        for end, start in ends:
            found = _named(self.left[:end], elements)
            if found:
                return found, self.left[start:]
        return None, self.left


def _named(said, elements):
    """The only control with that name, or whose name starts with it."""
    place = VERB.sub("", said)
    ways = {_plain(way) for way in (said, place, ARTICLE.sub("", place), KIND.sub("", place))} - {""}
    pressable = [(_plain(e["name"]), e) for e in elements if e["role"] not in pantalla.TYPABLE + (pantalla.DOCUMENT,)]
    for same in (lambda name, way: name == way, lambda name, way: name.startswith(way + " ")):
        found = [e for name, e in pressable if any(same(name, way) for way in ways)]
        # The label inside a button, or a page's heading, is not another place to go.
        found = [e for e in found if e["role"] != "texto"] or found
        if found:
            return found[0] if len(found) == 1 else None
    return None
