"""Few-shot examples for the local model, picked per order by meaning instead of always the same four.

The pool (ejemplos.json) is written by hand and kept apart from the lab's phrases, which are the benchmark
(.local/sereno-stt/modelos_locales.py): examples taken from there would score the model on answers it was shown."""
import json
import os
import time

from sereno.asistente.herramientas import EXAMPLES_HEADER, TOOL_FIELDS
from sereno.asistente.memoria import _cosine

POOL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ejemplos.json")


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _render(example):
    # Every field of the tool, null when unused: the same shape the local schema forces on the answer.
    actions = [dict({"herramienta": a["herramienta"]},
                    **{(f if isinstance(f, str) else f[0]): a.get(f if isinstance(f, str) else f[0])
                       for f in TOOL_FIELDS[a["herramienta"]]}) for a in example["acciones"]]
    return "Orden: %s\n%s" % (example["frase"], json.dumps({"acciones": actions,
                                                            "respuesta": example.get("respuesta", "")},
                                                           ensure_ascii=False))


class Examples:
    def __init__(self, embed, path=POOL, k=3, retry_after=300):
        """embed(texts, query=False) -> vectors (llm.Embedder); k: closest examples per order. One chat example
        (no actions) always comes along, since taking chat for an order is the local model's commonest mistake."""
        self.embed, self.pool, self.k, self.retry_after = embed, load(path), k, retry_after
        self.vectors, self.off_until = None, 0.0

    def _embed(self, texts):
        # Both sides as queries: this compares an order with orders, not a question with documents.
        if time.time() < self.off_until or not getattr(self.embed, "ready", lambda: True)():
            return None
        try:
            return self.embed(texts, query=True)
        except Exception:
            self.off_until = time.time() + self.retry_after  # it is on every order's path
            return None

    def block(self, text):
        """The examples' text for the prompt, or None to keep the fixed ones (no embedding model right now)."""
        if self.vectors is None:
            self.vectors = self._embed([e["frase"] for e in self.pool])
            if self.vectors is None:
                return None
        query = self._embed([text])
        if query is None:
            return None
        ranked = sorted(range(len(self.pool)), key=lambda i: -_cosine(query[0], self.vectors[i]))
        picked = ranked[:self.k]
        if all(self.pool[i]["acciones"] for i in picked):
            picked.append(next((i for i in ranked if not self.pool[i]["acciones"]), picked[-1]))
        return EXAMPLES_HEADER + "\n".join(_render(self.pool[i]) for i in dict.fromkeys(picked))
