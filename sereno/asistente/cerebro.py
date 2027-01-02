"""Claude as Jarvis's brain: turns what the user said into panel actions.

Runs through the Claude Code CLI (`claude -p`) so it uses the user's Claude subscription instead of an API key. One call
returns a structured list of actions plus the spoken reply; the panel's own functions do the work. Any failure (not
signed in, no internet, timeout) returns None so the caller falls back to the rule-based parser in asistente.py.
"""
import collections
import json
import os
import queue
import re
import subprocess
import threading
import time

from sereno import traza
from sereno.asistente import llamadas
from sereno.asistente.flujo import Ahead, CallStream, ReplyStream
from sereno.asistente.frases import asks_data, is_question, is_yes
from sereno.asistente.herramientas import (CLAIMS_DONE, FILE_TOOLS, LOOKS_UP, QUIET_TOOLS, SPOKEN_TOOLS, build_schema,
    Missing, build_schema_local, build_system, drop_empty, fix_order, local_fields, made_up_memory,
    needs_internet, claims_done, only_opens, to_intent, wrong_message,
    ASKS_ALREADY, describe_held, held_by_web)
from sereno.asistente.llm import LLM_URL, _claude_exe, _post, llm_text, loaded_models, models_api


HISTORY_TTL = 180
PRESTART_TTL = 30  # a wake word with no order after it: the waiting Claude is killed after this
AHEAD_TTL = 10  # the same words later than this are another order, with another time and another song playing


class Brain:
    def __init__(self, model, run_intent, park, confirm_pending, log, workdir, timeout=60, memory=None,
                 local_model=None, use_local=lambda: True, llm=LLM_URL, prestart_always=True, examples=None):
        """run_intent(intent) -> reply text, or execute()'s {"reply", "confirm"?}; park(intent) -> confirmation token
        if the intent must wait for the user's yes, else None; confirm_pending() -> reply text; memory: memoria.Memory or None.
        local_model: LM Studio model tried before Claude whenever use_local() says the GPU is free.
        prestart_always: start Claude on the wake word even when the local model will answer first, since an order
        that needs the internet ends up with Claude anyway; the process waits unused and is killed after 30 s.
        examples: ejemplos.Examples, the local model's few-shot examples picked for each order; None keeps fixed ones."""
        self.model, self.workdir, self.timeout, self.memory = model, workdir, timeout, memory
        self.examples = examples
        self.local_model, self.use_local, self.llm = local_model, use_local, llm
        self.prestart_always = prestart_always
        self.load_lock = threading.Lock()  # wake words 2 s apart while the ~6 s load runs must not start a second one
        self.pinned = {}  # LM Studio model -> instance id of the copy this process loaded
        self.primed = False  # whether that copy of local_model has read its instructions
        self.run_intent, self.park, self.confirm_pending, self.log = run_intent, park, confirm_pending, log
        self.lock = threading.Lock()
        self.history, self.last, self.order, self.forgot = [], 0.0, "", False
        self.held = None  # (actions, ctx, order) waiting for one yes, because Claude had read the web
        # What for -> ((system, schema), a Claude already started that only waits for its message, since when).
        self.pre, self.pre_lock = {}, threading.Lock()
        self.spent, self.spent_lock = ["", 0], threading.Lock()  # [day, tokens], so the log shows what Jarvis spends
        self.said = ""  # the part of the last reply already spoken while it was being written
        self.ahead = None  # flujo.Ahead: the local model's answer to an order that may not be over
        self.claude_off = False  # the lab measures the local model alone: nothing may go to Claude

    def _spawn(self, system, schema, web=True):
        # stream-json input: plain -p gives up after 3 s without stdin, shorter than a spoken order.
        cmd = [_claude_exe(), "-p", "--model", self.model, "--effort", "low",
               *(("--tools", "WebSearch,WebFetch", "--allowedTools", "WebSearch", "WebFetch") if web else ("--tools", "")),
               "--no-session-persistence", "--strict-mcp-config", "--setting-sources", "local",
               "--system-prompt", system, "--json-schema", json.dumps(schema),
               "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               # Partial events: the reply can be spoken while Claude is still writing it (asistente/flujo.py).
               "--include-partial-messages"]
        # The panel may have been started from inside a Claude Code session; its variables would make this call
        # behave like a child of that session instead of a fresh one.
        env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}
        os.makedirs(self.workdir, exist_ok=True)
        return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", errors="replace", cwd=self.workdir, env=env,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def _take(self, system, schema, web):
        key = (system, json.dumps(schema))
        with self.pre_lock:
            for use, (made_for, proc, since) in self.pre.items():
                if made_for == key and time.time() - since < PRESTART_TTL and proc.poll() is None:
                    del self.pre[use]
                    return proc
        return self._spawn(system, schema, web)

    def _expire(self, proc):
        with self.pre_lock:
            for use, pre in list(self.pre.items()):
                if pre[1] is proc:
                    del self.pre[use]
                    proc.kill()

    def _prestart(self, use, made_for, web=True):
        """made_for() -> (system, schema), what the process is started with."""
        try:
            system, schema = made_for()
            proc = self._spawn(system, schema, web)
        except Exception as exc:
            self.log("claude: no he podido prearrancar (%s)" % exc)
            return
        with self.pre_lock:
            old, self.pre[use] = self.pre.get(use), ((system, json.dumps(schema)), proc, time.time())
        if old:
            old[1].kill()
        timer = threading.Timer(PRESTART_TTL, self._expire, [proc])
        timer.daemon = True
        timer.start()

    def _call(self, system, schema, prompt, stream=None, web=True):
        """Claude's structured answer. stream: a flujo.ReplyStream fed with the answer's JSON as Claude writes it."""
        proc = self._take(system, schema, web)
        msg = {"type": "user", "message": {"role": "user", "content": prompt}}
        data, block, tail, read_web = None, None, [], False
        for item in self._exchange(proc, json.dumps(msg, ensure_ascii=False) + "\n"):
            tail = (tail + [item])[-3:]
            if not isinstance(item, dict):
                continue
            if item.get("type") == "assistant":
                # Its only tools are WebSearch and WebFetch, besides the one that carries the answer.
                read_web = read_web or any(
                    c.get("type") in ("tool_use", "server_tool_use") and c.get("name") != "StructuredOutput"
                    for c in (item.get("message") or {}).get("content") or [] if isinstance(c, dict))
            if item.get("type") == "result":
                data = item
            elif item.get("type") == "stream_event" and stream is not None:
                block = self._partial(item.get("event") or {}, block, stream)
        if data is None:
            raise RuntimeError("salida no válida (código %s): %s" % (proc.returncode, str(tail)[-300:]))
        if data.get("is_error") or not isinstance(data.get("structured_output"), dict):
            raise RuntimeError("%s: %s" % (data.get("subtype"), str(data.get("result"))[:300]))
        if stream is not None:
            stream.finish()
        return dict(data, web=read_web)

    def _exchange(self, proc, line):
        """Sends one message and yields Claude's output lines as they arrive (parsed JSON, or the raw text), within the
        timeout. Reading as it comes, rather than all at the end, is what lets the reply be spoken early."""
        lines, errors = queue.Queue(), collections.deque(maxlen=50)

        def pump(pipe, put):
            for text in pipe:
                put(text)
            put(None)
        threading.Thread(target=pump, args=(proc.stdout, lines.put), daemon=True).start()
        threading.Thread(target=pump, args=(proc.stderr, errors.append), daemon=True).start()
        try:
            proc.stdin.write(line)
            proc.stdin.close()
        except OSError:
            pass
        deadline = time.time() + self.timeout
        while True:
            try:
                text = lines.get(timeout=max(0.0, deadline - time.time()))
            except queue.Empty:
                proc.kill()
                raise subprocess.TimeoutExpired(proc.args, self.timeout)
            if text is None:
                break
            try:
                item = json.loads(text)
            except ValueError:
                item = text
            yield item
            if isinstance(item, dict) and item.get("type") == "result":
                # Its last line. Claude Code takes another half a second to close: nobody has to wait for that.
                threading.Thread(target=self._close, args=(proc,), daemon=True).start()
                return
        self._close(proc)

    @staticmethod
    def _close(proc):
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()  # the answer is already here; only the process is lingering

    @staticmethod
    def _partial(event, block, stream):
        """Feeds the stream with the structured answer's JSON from one partial event; returns the block being read.
        Claude Code returns the schema's answer through a StructuredOutput tool call, whose input arrives as
        input_json_delta pieces. Only its first call is spoken: a retry after a failed validation is not."""
        kind = event.get("type")
        if kind == "content_block_start":
            content = event.get("content_block") or {}
            if content.get("type") == "tool_use" and content.get("name") == "StructuredOutput":
                if block is None:
                    return event.get("index")
                stream.stopped = True
        elif kind == "content_block_delta" and event.get("index") == block:
            delta = event.get("delta") or {}
            if delta.get("type") == "input_json_delta":
                stream.feed(delta.get("partial_json") or "")
        return block

    def decide(self, system, schema, prompt):
        """One structured answer for the on-screen agent (pantalla.py). Always Claude: asked to search for "modo
        oscuro" in Settings, qwen3.5:9b applied the dark theme 2 times out of 2; Claude searched."""
        started = time.time()
        data = self._call(system, schema, prompt, web=False)
        self.log("pantalla: %.1f s, %s" % (time.time() - started, self.spend(data.get("usage") or {})))
        if data["structured_output"].get("pasos"):
            self.expect(system, schema)
        return data["structured_output"]

    def expect(self, system, schema):
        """Starts the Claude of the next decide() while the window takes the steps in: starting it takes 0.4 s."""
        threading.Thread(target=self._prestart, args=("pantalla", lambda: (system, schema), False), daemon=True).start()

    def spend(self, usage, day=None, paid=True):
        """Log text for one call's tokens, the cached ones included (Claude reports only the uncached as input).
        Claude's (paid) also go to the day's total; the local model's are free."""
        day = day or time.strftime("%Y-%m-%d")
        cached = (usage.get("cache_creation_input_tokens") or 0) + (usage.get("cache_read_input_tokens") or 0)
        given, out = (usage.get("input_tokens") or 0) + cached, usage.get("output_tokens") or 0
        reasoning = usage.get("reasoning_tokens")
        line = "entrada %d%s, salida %d%s" % (given, " (%d de caché)" % cached if cached else "", out,
                                              " (%d razonando)" % reasoning if reasoning else "")
        if not paid:
            return line
        with self.spent_lock:
            if self.spent[0] != day:
                self.spent = [day, 0]
            self.spent[1] += given + out
            total = self.spent[1]
        return "%s; hoy %d" % (line, total)

    def _local_text(self, system, prompt, on_text):
        try:
            with self.load_lock:
                self._pin()
        except Exception as exc:
            self.log("local: no he podido cargar (%s)" % exc)
        # Short timeout: the model is loaded, so anything slower means a busy GPU and Claude is the better bet.
        return llm_text(self.llm, self.local_model,
                        [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                        0, 400, 20, on_text)

    def _local_args(self, text, ctx):
        shown = self.examples.block(text) if self.examples else None
        return build_system(ctx, local=True, examples=shown), build_schema_local(ctx)

    def think_ahead(self, text, ctx, situation):
        """Starts the local model on an order while the pause that closes it is still waited out: ask() takes the answer
        if the order did end there. Nothing is done or said before that."""
        if not (self.local_model and self.use_local()) or not self.lock.acquire(blocking=False):
            return
        try:
            self._drop_ahead()
            prompt = self._prompt(text, situation)
            system, schema = self._local_args(text, ctx)
            self.ahead = Ahead(text, system, schema, prompt,
                               lambda on_text: self._local_text(system, prompt, on_text))
        finally:
            self.lock.release()

    def _drop_ahead(self):
        if self.ahead:
            self.ahead.wanted, self.ahead = False, None

    def _call_local(self, system, schema, prompt, stream=None):
        write = stream.feed if stream else lambda piece: None
        ahead, self.ahead = self.ahead, None
        text, usage = ahead.read(write) if ahead else self._local_text(system, prompt, write)
        if stream is not None:
            stream.finish()
        data, fields = llamadas.read(text, schema), local_fields(schema)
        data["acciones"] = [dict(dict.fromkeys(fields), **a) for a in drop_empty(data["acciones"])]
        return {"structured_output": data,
                "usage": {"input_tokens": usage.get("prompt_tokens"), "output_tokens": usage.get("completion_tokens"),
                          "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")}}

    def free_gpu(self):
        """Unloads every LM Studio model now; returns their names. Used when a game starts so it gets all the VRAM."""
        with self.load_lock:  # a load under way would leave its model there for the whole game
            loaded = loaded_models(self.llm)
            self.pinned = {}
            for ids in loaded.values():
                for instance in ids:
                    _post(models_api(self.llm) + "/unload", {"instance_id": instance}, 10)
        return list(loaded)

    def _pin(self):
        """Leaves local_model, and the model that picks its examples, loaded on purpose; call it holding load_lock.
        LM Studio's Auto-Evict throws a just-in-time copy out to load the other one, and back, on every order (~10 s
        each), and an hour without orders takes it out too (1.6 s for the next one). Its API does not say how a copy
        was loaded, so one this process did not load is replaced."""
        loaded = loaded_models(self.llm)
        wanted = [{"model": self.local_model, "context_length": 8192}]
        if self.examples:
            wanted.append({"model": self.examples.embed.model})
        for body in wanted:
            model = body["model"]
            if self.pinned.get(model) in loaded.get(model, []):
                continue
            # Loading again would add a second copy: LM Studio keeps one instance per load call.
            for instance in loaded.get(model, []):
                _post(models_api(self.llm) + "/unload", {"instance_id": instance}, 10)
            if model == self.local_model:
                self.primed = False
            self.pinned[model] = _post(models_api(self.llm) + "/load", body, 60).get("instance_id")

    def get_ready(self, context):
        """Loads the local model and has it read its instructions before anyone speaks: the first order after starting
        the panel took 7.7 s, or 1.3 s with the model just loaded, against 0.3 s the ones after. Costs nothing while it
        stays in memory. context() -> ctx, as in warm()."""
        with self.load_lock:
            if not self.use_local():
                return  # a game began while LM Studio was opening
            start = time.time()
            self._pin()
            if not self.primed:
                system, _ = self._local_args("hola", context())
                llm_text(self.llm, self.local_model,
                         [{"role": "system", "content": system}, {"role": "user", "content": "hola"}], 0, 1, 20)
                self.primed = True
                self.log("local: cargado y listo en %.1f s" % (time.time() - start))

    def warm(self, context=None):
        """Starts loading the local model in the background, so the order that follows skips the ~7 s cold load.
        Called on the wake word (while the user is still talking) and when a game ends.
        With context() -> ctx it also starts Claude now with that context's tools, so an order Claude answers only has
        to be sent (1.7 s instead of 2.1 s measured): always while gaming, and with prestart_always also when the local
        model goes first."""
        local = bool(self.local_model and self.use_local())
        if context is not None and (self.prestart_always or not local):
            def made_for():
                ctx = context()
                return build_system(ctx), build_schema(ctx)
            threading.Thread(target=self._prestart, args=("orden", made_for), daemon=True).start()
        if not local:
            return context is not None

        if not self.load_lock.acquire(blocking=False):
            return True

        def load():
            try:
                self._pin()
                if self.examples:
                    self.examples.prepare()
            except Exception as exc:
                self.log("local: no he podido precargar (%s)" % exc)
            finally:
                self.load_lock.release()
        threading.Thread(target=load, daemon=True).start()
        return True

    def _think(self, ctx, prompt, on_sentence=None):
        """(data, provider). Local first; Claude when the local model asks for internet, fails, or can't be used.
        on_sentence(text): each sentence of a reply with no actions, as soon as it is written; what went there is left
        in self.said."""
        streams = []
        self.said = ""

        def stream(kind, *keep):
            if on_sentence is None:
                return None
            streams.append(kind(on_sentence, *keep))
            return streams[-1]

        def said():
            self.said = " ".join(s.said for s in streams if s.said)

        if self.local_model and self.use_local():
            try:
                # A sentence about looking something up means Claude will answer: it is not said.
                started = (self.ahead.system, self.ahead.schema) if self.ahead else self._local_args(self.order, ctx)
                args = (*started, prompt)
                live = stream(CallStream,
                              lambda sentence: not (LOOKS_UP.search(sentence) or CLAIMS_DONE.search(sentence)))
                data = self._call_local(*args, live) if live else self._call_local(*args)
                out = data["structured_output"]
                tools = [a.get("herramienta") for a in out.get("acciones") or []]
                if "consultar_internet" in tools or needs_internet(out):
                    self.log("local: necesita internet, paso a Claude")
                elif claims_done(dict(out, acciones=fix_order(out.get("acciones") or [], self.order))):
                    self.log("local: dice que lo ha hecho sin acción, paso a Claude")
                elif only_opens(out, self.order):
                    self.log("local: solo abre y la orden pide un dato, paso a Claude")
                elif wrong_message(out, self.order, prompt):
                    self.log("local: un mensaje que nadie ha pedido o para quien nadie ha nombrado, paso a Claude")
                elif made_up_memory(out, self.order):
                    self.log("local: recuerda algo que nadie ha dicho, paso a Claude")
                else:
                    said()
                    return data, "local"
            except Exception as exc:
                self.log("local: %s, paso a Claude" % exc)
        if self.claude_off:
            raise RuntimeError("Claude desactivado")
        args = (build_system(ctx), build_schema(ctx), prompt)
        # With half a reply already said, a second stream would say a whole other one on top: the full reply is said once,
        # at the end.
        live = None if any(s.said for s in streams) else stream(ReplyStream)
        data = self._call(*args, live) if live else self._call(*args)
        if live:
            said()
        out = data["structured_output"]
        fields = args[1]["properties"]["acciones"]["items"]["properties"]
        out["acciones"] = [dict(dict.fromkeys(fields), **a) for a in out.get("acciones") or []]
        return data, "claude"

    def note(self, said, reply):
        """An order the rules handled without the model; kept so "más" right after still has its context."""
        with self.lock:
            if time.time() - self.last > HISTORY_TTL:
                self.history = []
            self.history = (self.history + [("Usuario", said), ("Jarvis", reply)])[-12:]
            self.last = time.time()

    def _prompt(self, text, situation, alts=()):
        if time.time() - self.last > HISTORY_TTL:
            self.history = []
        lines = []
        try:
            known = self.memory.relevant(text) if self.memory else []
        except Exception as exc:
            self.log("memoria: %s" % exc)
            known = []
        if known:
            lines.append("Lo que sabes del usuario:")
            lines += ["- %s" % m["text"] for m in known]
            lines.append("")
        if self.history:
            lines.append("Conversación reciente:")
            lines += ["%s: %s" % (who, said) for who, said in self.history]
            lines.append("")
        lines += ["[%s]" % situation, "Orden: %s" % text]
        if alts:
            lines.append("Otras lecturas del reconocedor (pueden acertar un nombre propio): %s" % " / ".join(alts))
        return "\n".join(lines)

    def ask(self, text, ctx, situation, alts=(), on_sentence=None):
        """Returns {"reply", "ok", "confirm"?, "spoken"?} or None when Claude can't be used right now.
        alts: the other recognizer's readings; it sometimes gets a proper name Whisper mangled ("o cine serrallo").
        on_sentence: see _think; "spoken" in the result is the part of the reply already handed to it."""
        with self.lock:
            self.order = text
            if self.ahead and (self.ahead.order != text or time.time() - self.ahead.at > AHEAD_TTL):
                self._drop_ahead()
            prompt = self.ahead.prompt if self.ahead else self._prompt(text, situation, alts)
            started = time.time()
            try:
                self.said = ""
                data, provider = self._think(ctx, prompt, on_sentence) if on_sentence else self._think(ctx, prompt)
            except FileNotFoundError:
                self.log("claude: no encuentro el programa claude")
                return None
            except subprocess.TimeoutExpired:
                self.log("claude: no contestó en %d s" % self.timeout)
                return None
            except Exception as exc:
                self.log("claude: %s" % exc)
                return None
            thought = time.time()
            out = data["structured_output"]
            fixed = fix_order(out.get("acciones") or [], text)
            if fixed and fixed != (out.get("acciones") or []):
                out["respuesta"] = ""  # it spoke about the shutdown it was going to ask for; the cancel speaks for itself
            out["acciones"] = fixed
            traza.TRACE.add("decision", "%s %.1f s: %s" % (provider, thought - started, traza.tools_text(fixed) or "sin acciones"),
                            who=provider, seconds=round(thought - started, 1))
            pending, spoken, done, failures = {}, [], [], []
            actions, held = out.get("acciones") or [], []
            if data.get("web") and any(held_by_web(a) for a in actions):
                held = [a for a in actions if held_by_web(a) or a.get("herramienta") in ASKS_ALREADY]
                actions = [a for a in actions if a not in held]
            for args in actions:
                name = args.get("herramienta")
                asked = pending.get("token")
                result, failed = self._run_tool(name, args, ctx, pending)
                failures.append(failed)
                # A question must be heard, even when the reply has words of its own.
                if failed or name in SPOKEN_TOOLS or pending.get("token") != asked:
                    spoken.append(result)
                elif result:
                    done.append(result)
            if held:
                spoken.append(self._hold(held, ctx, pending))
            names = [a.get("herramienta") for a in out.get("acciones") or []]
            # When the panel speaks real data (PC stats, folder contents) the model's own text can only be a guess.
            lead = "" if any(failures) or SPOKEN_TOOLS.intersection(names) else out.get("respuesta", "").strip()
            # "Hecho." only when something ran: chat taken for an order got it with no action at all.
            reply = " ".join([lead] + spoken).strip() or " ".join(done) or ("Hecho." if names else "")
            # Read aloud, a link is noise: keep the link text, drop the address.
            reply = re.sub(r"\s*\(?https?://\S+\)?", "", re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", reply)).strip()
            if self.forgot:
                self.forgot = False
            else:
                self.history += [("Usuario", text), ("Jarvis", reply)]
            self.history = self.history[-12:]
            self.last = time.time()
            self.log("%s: %.1f s, %s, acciones=%s" % (
                provider, time.time() - started, self.spend(data.get("usage") or {}, paid=provider == "claude"),
                [a.get("herramienta") for a in out.get("acciones") or []]))
            result = {"reply": reply, "ok": True}
            if not names and not reply:
                result["nothing"] = True
            if names and set(names) <= QUIET_TOOLS and not any(failures) and not pending and not asks_data(text):
                result.update(reply="", quiet=True)
            if pending.get("token"):
                result["confirm"] = pending["token"]
            if pending.get("cancel"):
                result["cancel"] = pending["cancel"]
            if self.said:
                result["spoken"] = self.said
            return result

    def _hold(self, actions, ctx, pending):
        """Parks them all behind one yes and returns the question, which names each one."""
        self.held = (actions, ctx, self.order)
        pending["token"] = self.park({"do": "held", "what": "; ".join(describe_held(a) for a in actions)})
        self.log("claude: ha usado internet, espero un sí para %s" % [a.get("herramienta") for a in actions])
        return "He mirado en internet, así que antes pregunto. Voy a: %s. ¿Lo hago?" % \
            "; ".join(describe_held(a) for a in actions)

    def run_held(self):
        """The user said yes to what _hold() named. Returns {"reply", "ok", "confirm"?}. No lock: the yes can come
        from inside ask() (confirmar_pendiente)."""
        if not self.held:
            return {"reply": "No hay nada pendiente de confirmar.", "ok": False}
        (actions, ctx, order), self.held = self.held, None
        current, self.order = self.order, order
        replies, pending = [], {}
        try:
            for done, args in enumerate(actions, 1):
                reply, _ = self._run_tool(args.get("herramienta"), args, ctx, pending, approved=True)
                replies.append(reply)
                if pending.get("token") and done < len(actions):
                    # Only one thing can wait for a yes: going on would drop this question.
                    replies.append("Lo que quedaba no lo he hecho; pídemelo después.")
                    break
        finally:
            self.order = current
        out = {"reply": " ".join(r for r in replies if r) or "Hecho.", "ok": True}
        if pending.get("token"):
            out["confirm"] = pending["token"]
        if pending.get("cancel"):
            out["cancel"] = pending["cancel"]
        return out

    def _run_tool(self, name, args, ctx, pending, approved=False):
        """approved: the user has already said yes to this very action."""
        try:
            if name == "confirmar_pendiente":
                # "No apagues el ordenador" sometimes comes back as a confirmation; with a shutdown pending that
                # would do exactly what the user just refused.
                if not is_yes(self.order):
                    # The model means "cancel it" and says so in its reply; no prompt wording moved qwen3.5 off this.
                    if re.search(r"\bapag", self.order, re.I):
                        self.log("confirmar: la orden pide no apagar, cancelo el apagado (%s)" % self.order)
                        return self._run_tool("boton_panel", {"id": "cancelshutdown"}, ctx, pending)
                    self.log("confirmar: ignorado, la orden no es un sí (%s)" % self.order)
                    return "", False
                out = self.confirm_pending()
                # Claude already words the success; only "nothing was pending" contradicts its reply.
                return out, out.startswith("No hay nada pendiente")
            if name in ("recordar", "olvidar"):
                if not self.memory:
                    return "No tengo memoria activada.", True
                if name == "recordar":
                    # Small local models sometimes "remember" while answering a question, even facts just forgotten.
                    if is_question(self.order) and not approved:
                        self.log("memoria: ignoro recordar en una pregunta")
                        return "", False
                    self.memory.save(args.get("texto"), args.get("tipo") or "hecho")
                    return "", False
                gone = self.memory.forget(args.get("texto"))
                if gone:
                    # The recent conversation still quotes the fact; keeping it would undo the forgetting.
                    self.history = []
                    self.forgot = True
                return ("", False) if gone else ("No tenía nada guardado sobre eso.", True)
            intents = to_intent(name, args, dict(ctx, order=self.order))
            outputs = []
            for intent in intents if isinstance(intents, list) else [intents]:
                if intent.get("do") == "goodnight" and intent.get("shutdown"):
                    pending["cancel"] = "cancelshutdown"
                if approved and intent.get("do") == "type":
                    intent = dict(intent, confirmed=True)
                token = None if approved else self.park(intent)
                if token:
                    pending["token"] = token
                    if intent.get("do") == "goodnight":
                        outputs.append("¿Apago el PC?")
                    elif intent.get("do") in ("event", "reply_mail", "send_mail"):
                        outputs.append(intent["confirm"])
                else:
                    out = self.run_intent(intent) or ""
                    # The on-screen agent may stop halfway to ask before a step it cannot undo.
                    if isinstance(out, dict):
                        if out.get("confirm"):
                            pending["token"] = out["confirm"]
                        out = out.get("reply") or ""
                    outputs.append(out)
            return " ".join(o for o in outputs if o), False
        except Exception as exc:
            self.log("claude: fallo en %s %s: %s" % (name, args, exc))
            if isinstance(exc, Missing) or isinstance(exc, ValueError) and name in FILE_TOOLS:
                return str(exc), True
            return "No he podido hacer %s." % (name or "eso").replace("_", " "), True


def situation_line(stats, playing, reminders, device_label, now=None, city=None, front=None):
    t = time.localtime(now)
    days = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
    parts = ["%s %02d:%02d" % (days[t.tm_wday], t.tm_hour, t.tm_min),
             "fecha %s" % time.strftime("%d/%m/%Y", t)]
    if playing:
        parts.append("suena: %s%s (%s)" % (playing.get("title", ""), " - " + playing["artist"] if playing.get("artist") else "",
                                           "sonando" if playing.get("status") == "Playing" else "en pausa"))
    else:
        parts.append("no suena nada")
    if stats.get("volume") is not None:
        parts.append("volumen %d%%%s" % (stats["volume"], " (silenciado)" if stats.get("muted") else ""))
    if device_label:
        parts.append("salida: %s" % device_label)
    parts.append("micro %s" % ("silenciado" if stats.get("mic_muted") else "activo"))
    if reminders:
        parts.append("%d recordatorio(s) pendiente(s)" % len(reminders))
    if city:
        parts.append("ciudad del usuario: %s" % city)
    if front:
        parts.append("ventana delante: %s" % front[:60])
    return "Contexto del PC: " + "; ".join(parts)


def _selftest():
    ctx = {"devices": [{"id": "x", "label": "HyperX"}], "apps": [{"app": "discord.exe", "name": "Discord"}],
           "games": [{"appid": "epic:Sugar", "name": "Rocket League"}], "actions": [{"id": "lock", "label": "Bloquear"}]}
    schema = build_schema(ctx)
    json.dumps(schema)
    build_system(ctx)
    assert to_intent("volumen_general", {"nivel": 30, "cambio": None, "silenciar": None}, ctx) == {"do": "volume", "level": 30}
    assert to_intent("volumen_app", {"app": "Discord", "nivel": None, "cambio": -20, "silenciar": None}, ctx)["delta"] == -20
    assert to_intent("lanzar_juego", {"juego": "Rocket League"}, ctx)["appid"] == "epic:Sugar"
    assert to_intent("salida_audio", {"dispositivo": "HyperX"}, ctx) == {"do": "device", "id": "x"}
    return len(schema["properties"]["acciones"]["items"]["properties"]["herramienta"]["enum"])


if __name__ == "__main__":
    print("herramientas:", _selftest())
