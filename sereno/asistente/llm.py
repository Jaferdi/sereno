"""Talking to the models: the local one in LM Studio (OpenAI API, JSON schema) and where the Claude Code CLI is."""
import json
import os
import shutil
import urllib.request


LLM_URL = "http://localhost:1235/v1"  # LM Studio's server (OpenAI API)
EMBEDDING_MODEL = "text-embedding-nomic-embed-text-v1.5"  # lms get nomic-ai/nomic-embed-text-v1.5


def _claude_exe():
    return shutil.which("claude") or os.path.join(os.path.expanduser("~"), ".local", "bin", "claude.exe")


def _post(url, body, timeout):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _chat_body(model, messages, schema, temperature, max_tokens, stream):
    body = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens,
            "stream": stream, "reasoning_effort": "none",
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": "respuesta", "strict": True, "schema": schema}}}
    if stream:
        body["stream_options"] = {"include_usage": True}  # the token count comes in the last chunk
    return body


def llm_json(url, model, messages, schema, temperature, max_tokens, timeout, on_text=None):
    """(answer, usage) from the local model in LM Studio, held to the JSON schema.
    Reasoning off: on the same order it took 191 more tokens and 4.9 s instead of 2.3 s, for the same answer.
    on_text(chunk): the answer's text as it is written (streamed), so the reply can be spoken before it ends."""
    if on_text is None:
        out = _post(url + "/chat/completions", _chat_body(model, messages, schema, temperature, max_tokens, False),
                    timeout)
        if not out.get("choices"):
            raise RuntimeError("LM Studio: %s" % (out.get("error") or "respuesta vacía"))
        return json.loads(out["choices"][0]["message"]["content"]), out.get("usage") or {}
    req = urllib.request.Request(url + "/chat/completions",
                                 data=json.dumps(_chat_body(model, messages, schema, temperature, max_tokens,
                                                            True)).encode(),
                                 headers={"Content-Type": "application/json"})
    text, usage = [], {}
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for line in r:
            # Server-sent events: "data: {...}" lines, then "data: [DONE]".
            line = line.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            try:
                chunk = json.loads(payload)
            except ValueError:
                continue  # one broken line must not throw away the rest of the answer
            usage = chunk.get("usage") or usage
            for choice in chunk.get("choices") or []:
                piece = (choice.get("delta") or {}).get("content")
                if piece:
                    text.append(piece)
                    on_text(piece)
    return json.loads("".join(text)), usage


def models_api(url):
    """LM Studio's native model API, which lives beside /v1 and not under it."""
    return url.rsplit("/v1", 1)[0] + "/api/v1/models"


def loaded_models(url):
    """LM Studio models in memory: {model key: [instance ids]}."""
    with urllib.request.urlopen(models_api(url), timeout=3) as r:
        models = json.loads(r.read()).get("models", [])
    return {m["key"]: [i["id"] for i in m["loaded_instances"]] for m in models if m.get("loaded_instances")}


class Embedder:
    """Text to vectors with an embedding model in LM Studio (/v1/embeddings), for the memory's search by meaning.
    ready() says whether it may run now: never during a game, when loading a model would take VRAM from it."""

    def __init__(self, url=LLM_URL, model=EMBEDDING_MODEL, ready=lambda: True, timeout=2.0):
        self.url, self.model, self.ready, self.timeout = url, model, ready, timeout

    def __call__(self, texts, query=False):
        # nomic-embed was trained with these prefixes; without them a question and its answer score lower.
        prefix = ("search_query: " if query else "search_document: ") if "nomic" in self.model.lower() else ""
        out = _post(self.url + "/embeddings", {"model": self.model, "input": [prefix + t for t in texts]},
                    self.timeout)
        return [d["embedding"] for d in sorted(out["data"], key=lambda d: d.get("index", 0))]
