"""Speaking the reply while the model is still writing it.

Claude answers with JSON, {"acciones": [...], "respuesta": "..."}, which arrives a few characters at a time.
ReplyStream reads it as it comes and hands each finished sentence of "respuesta" to on_sentence, so the first one can
be said before the model has finished the rest (a long answer from the internet takes several seconds to write).
CallStream does the same with the local model's plain text (llamadas.py).

Only a reply with no actions is spoken early: with actions, what is said depends on how they went (the panel reads the
real data, a failure is reported, a shutdown waits for a yes), so that reply waits for the whole answer as before.
"""
import json
import queue
import re
import threading
import time


ACTIONS_KEY = re.compile(r'"acciones"\s*:\s*\[\s*(\S)')
REPLY_KEY = re.compile(r'"respuesta"\s*:\s*"')
SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")
LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
URL = re.compile(r"\s*\(?https?://\S+\)?")


def speakable(text):
    """A link read aloud is noise: keep the link text, drop the address (as cerebro does with the whole reply)."""
    return URL.sub("", LINK.sub(r"\1", text)).strip()


class ReplyStream:
    """Feed it the model's JSON text as it arrives; it calls on_sentence(text) for each finished sentence of the reply.

    keep(sentence) -> bool may refuse a sentence (the local model saying it has to look something up: Claude will
    answer instead); after a refused sentence nothing else is spoken from this stream.
    """

    def __init__(self, on_sentence, keep=lambda sentence: True):
        self.on_sentence, self.keep = on_sentence, keep
        self.raw = ""
        self.no_actions = None  # unknown until the "acciones" array opens
        self.text = ""  # the reply decoded so far
        self.sent = 0  # characters of self.text already handed over (or held back)
        self.spoken = []
        self.stopped = False

    def feed(self, chunk):
        if not chunk or self.stopped:
            return
        self.raw += chunk
        if self.no_actions is None:
            self.no_actions = self._only_talks()
            if self.no_actions is False:
                self.stopped = True
                return
        self.text = self._decode()
        if self.no_actions:
            self._emit(final=False)

    def finish(self):
        """The answer is complete: the last sentence goes out too."""
        if self.stopped or not self.no_actions:
            return
        self.text = self._decode()
        self._emit(final=True)

    @property
    def said(self):
        """Everything spoken so far, as one text."""
        return " ".join(self.spoken)

    def _only_talks(self):
        """Whether the answer has no actions; None until it is known."""
        m = ACTIONS_KEY.search(self.raw)
        return m.group(1) == "]" if m else None

    def _decode(self):
        m = REPLY_KEY.search(self.raw)
        if not m:
            return ""
        body, out, i = self.raw[m.end():], [], 0
        while i < len(body):
            c = body[i]
            if c == '"':
                break
            if c == "\\":
                if i + 1 >= len(body):
                    break  # the escape is cut in two: wait for the rest
                if body[i + 1] == "u":
                    if i + 6 > len(body):
                        break
                    size = 6
                else:
                    size = 2
                try:
                    out.append(json.loads('"%s"' % body[i:i + size]))
                except ValueError:
                    # "\z": the model made up an escape; keep the letter instead of losing the whole reply.
                    out.append(body[i + 1])
                    size = 2
                i += size
                continue
            out.append(c)
            i += 1
        return "".join(out)

    def _emit(self, final):
        pending = self.text[self.sent:]
        parts = SENTENCE_END.split(pending)
        ready = parts if final else parts[:-1]
        for part in ready:
            self.sent += len(part)
            # Account for the whitespace the split took after this sentence.
            while self.sent < len(self.text) and self.text[self.sent].isspace():
                self.sent += 1
            sentence = speakable(part)
            if not sentence:
                continue
            if not self.keep(sentence):
                self.stopped = True
                return
            self.spoken.append(sentence)
            self.on_sentence(sentence)


class CallStream(ReplyStream):
    """The local model's text, which starts with its calls when it has any."""

    def _only_talks(self):
        start = re.match(r"\s*([a-z_]*)(.?)", self.raw, re.S)
        return (start[2] not in "(\n" or not start[1]) if start[2] else None

    def _decode(self):
        return re.split(r"\b[a-z_]+\(", self.raw.lstrip(), maxsplit=1)[0]


class Ahead:
    """An answer being written while the order may not be over yet. read() gives it from its start, as it comes."""

    def __init__(self, order, system, schema, prompt, write):
        """write(on_text) -> what read() returns."""
        self.order, self.system, self.schema, self.prompt = order, system, schema, prompt
        self.at, self.pieces, self.wanted, self.out = time.time(), queue.Queue(), True, None
        threading.Thread(target=self._run, args=(write,), daemon=True).start()

    def _run(self, write):
        try:
            self.out = write(self._piece)
        except Exception as exc:
            self.out = exc
        self.pieces.put(None)

    def _piece(self, text):
        if not self.wanted:
            raise InterruptedError("la orden seguía")  # it closes the connection, and LM Studio stops writing
        self.pieces.put(text)

    def read(self, on_text):
        for piece in iter(self.pieces.get, None):
            on_text(piece)
        if isinstance(self.out, Exception):
            raise self.out
        return self.out
