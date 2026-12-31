"""Talking to the models: the local one in LM Studio (OpenAI API) and where the Claude Code CLI is."""
import json
import os
import shutil
import socket
import subprocess
import time
import urllib.parse
import urllib.request


LLM_URL = "http://127.0.0.1:1235/v1"  # LM Studio's server (OpenAI API)
EMBEDDING_MODEL = "text-embedding-nomic-embed-text-v1.5"  # lms get nomic-ai/nomic-embed-text-v1.5
# Gemma 4's ids of the token that opens its thinking channel and of 2 to 31 line breaks in a row. Whatever
# reasoning_effort says, with a prompt as long as Jarvis's it opens the channel by itself.
NEMOTRON_BOLT_VETO = {str(token): -100 for token in (100, *range(108, 138))}
# The one of a single line break: in JSON it gives every brace a line of its own.
NEMOTRON_BOLT_BREAK = {"107": -100}


def _claude_exe():
    return shutil.which("claude") or os.path.join(os.path.expanduser("~"), ".local", "bin", "claude.exe")


def server_open(url):
    """Whether LM Studio's server takes connections. It is on this PC, so it does it at once or it is closed."""
    at = urllib.parse.urlsplit(url)
    try:
        socket.create_connection((at.hostname, at.port), 0.2).close()
        return True
    except OSError:
        return False


def start_server(url):
    """Opens LM Studio's server without a window, and LM Studio itself if it was closed (up to a minute)."""
    lms = shutil.which("lms") or os.path.join(os.path.expanduser("~"), ".lmstudio", "bin", "lms.exe")
    try:
        # No pipes: LM Studio would inherit them, and reading its output would never end.
        why = "código %s" % subprocess.run(
            [lms, "server", "start", "--port", str(urllib.parse.urlsplit(url).port)], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90,
            creationflags=subprocess.CREATE_NO_WINDOW).returncode
    except (OSError, subprocess.TimeoutExpired) as exc:
        why = exc.__class__.__name__
    if not server_open(url):
        raise RuntimeError("LM Studio no abre su servidor (%s)" % why)


_closed = {}  # server -> until when it is taken as closed without looking


def _open(url, req, timeout):
    """urlopen that knows at once that the server is closed: Windows insists for 2 s on a port nobody listens to, and an
    order asks four times (two searches by meaning, loading the model and the answer) before Claude gets it. Only the
    first of the four looks."""
    server = urllib.parse.urlsplit(url).netloc
    if time.monotonic() >= _closed.get(server, 0):
        if server_open(url):
            return urllib.request.urlopen(req, timeout=timeout)
        _closed[server] = time.monotonic() + 2
    raise ConnectionError("el servidor de LM Studio está cerrado")


def _post(url, body, timeout):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with _open(url, req, timeout) as r:
        return json.loads(r.read())


def _chat_body(model, messages, temperature, max_tokens, **more):
    body = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens,
            "reasoning_effort": "none", **more}
    if "nemotron-3.5-bolt" in model:
        body["logit_bias"] = NEMOTRON_BOLT_VETO | (NEMOTRON_BOLT_BREAK if "response_format" in more else {})
    return body


def llm_json(url, model, messages, schema, temperature, max_tokens, timeout):
    """(answer, usage) from the local model in LM Studio, held to the JSON schema, with no reasoning first."""
    held = {"type": "json_schema", "json_schema": {"name": "respuesta", "strict": True, "schema": schema}}
    out = _post(url + "/chat/completions",
                _chat_body(model, messages, temperature, max_tokens, response_format=held), timeout)
    if not out.get("choices"):
        raise RuntimeError("LM Studio: %s" % (out.get("error") or "respuesta vacía"))
    return json.loads(out["choices"][0]["message"]["content"]), out.get("usage") or {}


def llm_text(url, model, messages, temperature, max_tokens, timeout, on_text=lambda piece: None):
    """(text, usage) from the local model, free to write what it wants, with no reasoning first.
    on_text(chunk): the text as it is written, so the reply can be spoken before it ends."""
    body = _chat_body(model, messages, temperature, max_tokens, stream=True,
                      stream_options={"include_usage": True})  # the token count comes in the last chunk
    req = urllib.request.Request(url + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    text, usage = [], {}
    with _open(url, req, timeout) as r:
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
            if chunk.get("error"):
                raise RuntimeError("LM Studio: %s" % chunk["error"])
            usage = chunk.get("usage") or usage
            for choice in chunk.get("choices") or []:
                piece = (choice.get("delta") or {}).get("content")
                if piece:
                    text.append(piece)
                    on_text(piece)
    return "".join(text), usage


def models_api(url):
    """LM Studio's native model API, which lives beside /v1 and not under it."""
    return url.rsplit("/v1", 1)[0] + "/api/v1/models"


def loaded_models(url):
    """LM Studio models in memory: {model key: [instance ids]}."""
    with _open(url, models_api(url), 3) as r:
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
