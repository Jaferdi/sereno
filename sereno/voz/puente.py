"""Bridges the PC-side wake word listener, the brain and the voices (the PC's and the phone's)."""
import collections
import os
import queue
import re
import threading
import time
import traceback

from sereno import app, config, rutas, traza
from sereno.acciones import web
from sereno.asistente import cerebro, laboratorio, nombres, ordenes, reglas
from sereno.servicios import juegos
from sereno.windows import archivos, audio, ventanas


# The lab: phrases per round, and seconds between rounds (so at most ~120 phrases an hour while away).
LAB_ROUND, LAB_EVERY = 10, 300


def lab_volume(level):
    """The lab's one real action: sets the volume, reads it back, and always puts it back as it was."""
    old = app.STATS.audio.get("volume")
    if old is None:
        return False
    try:
        audio.set_volume(level)
        app.STATS.refresh_audio()
        now = app.STATS.audio.get("volume")
        return now is not None and abs(round(now) - level) <= 2
    finally:
        audio.set_volume(old)
        app.STATS.refresh_audio()


WAKE_MODEL = os.path.join(rutas.ROOT, "models", "wake", "oye_jarvis.onnx")
VERIFIER = os.path.join(rutas.DATA, "verificador.pkl")

# Seconds after a quiet move during which the next one needs no wake word.
NAV_WINDOW = 8
REPEAT_NAV = re.compile(r"^(?:y )?(?:mas|otra vez|otra|sigue|mas todavia)$")
# A letter Spanish never writes: Parakeet turns room noise heard without the wake word into a word of another
# language («tři»), and as a follow-up it reached Claude, who asked what it meant.
FOREIGN = re.compile(r"[^\W\d_a-zñáéíóúü]", re.I)

CHIMES = {"wake": ((784, 0.0), (1175, 0.07)), "miss": ((587, 0.0), (440, 0.09)), "ok": ((988, 0.0),),
          "alarm": ((659, 0.0), (880, 0.12), (1319, 0.24))}


def ring_alarm(item):
    """A timer or alarm also sounds on the PC: the phone that speaks it may be locked or in another room."""
    import winsound

    def ring():
        try:
            path = chime_file("alarm")
            for _ in range(4):
                winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_NODEFAULT)
                time.sleep(0.35)
        except (OSError, RuntimeError) as exc:
            app.VOICE._log("alarma: %s" % exc)
    threading.Thread(target=ring, daemon=True).start()


def chime_file(kind):
    """Renders (once) a soft two-note chime: sine tones with a fast attack and exponential decay, quiet."""
    import wave
    import numpy as np
    path = os.path.join(rutas.DATA, "chime-%s-v1.wav" % kind)
    if os.path.exists(path):
        return path
    rate, length = 44100, 0.45
    t = np.arange(int(rate * length)) / rate
    out = np.zeros_like(t)
    for freq, start in CHIMES[kind]:
        local = np.clip(t - start, 0, None)
        env = np.where(t >= start, (1 - np.exp(-local * 400)) * np.exp(-local * 9), 0)
        out += env * (np.sin(2 * np.pi * freq * local) + 0.15 * np.sin(4 * np.pi * freq * local))
    out *= 0.22 / max(1e-9, np.abs(out).max())
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # Written aside and renamed: a second thread must never find, or play, half a file.
    tmp = "%s.%d.tmp" % (path, threading.get_ident())
    with wave.open(tmp, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((out * 32767).astype("<i2").tobytes())
    os.replace(tmp, path)
    return path


def remainder(reply, spoken):
    """What is left of the reply after the part already spoken while it was written ("" if they do not match)."""
    reply, spoken = " ".join(reply.split()), " ".join(spoken.split())
    return reply[len(spoken):].strip() if reply.startswith(spoken) else ""


class SpokenStream:
    """Says a reply on the PC's voice sentence by sentence as the brain writes it (asistente/flujo.py), so the first
    sentence of a long answer is heard while the model is still writing the rest. Same pacing and the same cut as
    Voice.say: each piece waits for the one playing, and the wake word or a new reply stops what is left."""

    def __init__(self, voice):
        self.voice, self.queue = voice, queue.Queue()
        with voice.lock:
            voice.reply_turn += 1
            self.turn, self.hush = voice.reply_turn, voice.hush
        self.free_at, self.pending, self.started = time.time(), 0, False
        threading.Thread(target=self._run, daemon=True).start()

    def feed(self, sentence):
        self.pending += len(sentence)
        self.queue.put(sentence)

    def close(self):
        """No more sentences; returns about how long the reply still takes to say (Kokoro reads ~16 characters/s)."""
        self.queue.put(None)
        return round(max(0.0, self.free_at - time.time()) + self.pending / 16.0, 1)

    def _run(self):
        from sereno.voz import habla
        while True:
            sentence = self.queue.get()
            if sentence is None:
                return
            for part in habla.sentences(sentence):
                made = self.voice._speak(part)
                self.pending = max(0, self.pending - len(part) - 1)
                if not made:
                    continue
                if not self.started:
                    self.voice.headset = self.voice._headset()
                    self.started = True
                time.sleep(max(0.0, self.free_at - time.time()))
                with self.voice.lock:
                    if (self.voice.reply_turn, self.voice.hush) != (self.turn, self.hush):
                        return
                try:
                    self.voice._play(made[0])
                except (OSError, RuntimeError) as exc:
                    self.voice._log("voz en el PC: %s" % exc)
                    return
                self.free_at = time.time() + made[1]
                with self.voice.lock:
                    # So talking over Jarvis can cut him while the reply is still being written.
                    self.voice.speak_until = max(self.voice.speak_until, self.free_at + 1.5)


# Outputs the microphone can't hear: on them, talking over Jarvis can cut him off.
HEADSET = re.compile(r"auricular|headset|headphone|cascos|hyperx|arctis|buds|airpods", re.I)


class Voice:
    """Bridges the PC-side wake word listener and the phone, which polls /api/state and speaks the reply."""

    def __init__(self):
        self.lock = threading.Lock()
        self.listening = False
        self.event = None
        self.seq = 0
        self.listener = None
        self.whisper = None
        self.stt = None
        self.names = None
        self.speaker = None
        self.thinking = False
        self.conv_until = 0.0
        self.speak_until = 0.0
        self.stt_secs = 0.0
        self.hush = 0  # bumped when the wake word cuts a reply short; the phone stops talking when it changes
        self.clips = collections.OrderedDict()
        self.pc_turn = 0
        # Bumped by each PC reply; the sentences left of an older one are dropped. Not called "talk": that attribute
        # used to hide the push-to-talk method talk(), so POST /api/talk always failed.
        self.reply_turn = 0
        self.headset = False  # whether the reply being spoken goes to a headset; checked once per reply
        self.nav_turn = False  # the turn being heard was opened by a quiet move: only moves count in it
        self.last_nav = ""  # what "más" repeats

    def conversing(self):
        return time.time() < self.conv_until

    def _prompt(self):
        try:
            games = ", ".join(g["name"] for g in juegos.steam_games()[:15])
        except Exception:
            games = ""
        return ("Jarvis, ¿qué hora es? Sube el volumen. Volumen al 30. Siguiente canción. Pon los auriculares. "
                "Abre Discord. Abre WhatsApp y mándale un mensaje. Juega al %s. Recuérdame en 10 minutos la pizza." % games)

    def start(self):
        from sereno.voz import escucha
        from sereno.voz import transcripcion
        from sereno.voz import habla
        self.stt = transcripcion.Parakeet(os.path.join(rutas.ROOT, "models", "parakeet"),
                                          precision=app.CONFIG.get("stt_precision", "auto"))
        # What each precision mishears is learnt apart: names learnt from an int8 model that wrote nonsense on this
        # CPU ("Rocket League" as "ross at least") would otherwise rename what the good model hears right.
        self.names = nombres.Names(os.path.join(
            rutas.DATA, "nombres.json" if self.stt.precision == "int8" else "nombres-fp32.json"))
        self.listener = escucha.Listener(
            self._wake, self._command, self._idle,
            wake_word=app.CONFIG.get("wake_word", "jarvis"),
            # models/wake/oye_jarvis.onnx is the trained Spanish "oye Jarvis"; without it, openWakeWord's bundled
            # English "hey_jarvis". wake_model may point to another one. data/verificador.pkl, if there, is the
            # check on the user's own voice.
            detector=lambda: escucha.WakeDetector(
                app.CONFIG.get("wake_model", WAKE_MODEL if os.path.exists(WAKE_MODEL) else "hey_jarvis"),
                verifier=VERIFIER if os.path.exists(VERIFIER) else None,
                threshold=app.CONFIG.get("wake_threshold", 0.7)),
            # The microphone also opens for a conversation started from the phone when the wake word is off.
            # Private mode wins over everything: the microphone device is closed, not just ignored.
            enabled=lambda: not app.CONFIG.get("private") and (app.CONFIG.get("voice", True) or self.conversing()),
            wake_enabled=lambda: app.CONFIG.get("voice", True),
            mic=lambda: app.CONFIG.get("mic"),
            debug_wav=os.path.join(rutas.DATA, "ultima-orden.wav"),
            transcribe=self._transcribe, before_wake=reglas.BEFORE_WAKE,
            on_reject=lambda text: self._log("falsa activación, no era para mí: %s" % text),
            vad=self._vad(transcripcion), speaking=self._can_be_cut, on_barge=self._barge, on_early=self._early)
        try:
            speed = float(app.CONFIG.get("tts_speed", 1.05))
        except (TypeError, ValueError):
            speed = 1.05
        self.speaker = habla.Speaker(os.path.join(rutas.ROOT, "models", "kokoro"),
                                     app.CONFIG.get("tts_voice", "em_alex"), speed=speed)
        threading.Thread(target=self._learn_names, daemon=True).start()
        threading.Thread(target=self._lab_loop, daemon=True).start()

    def _learn_names(self):
        """Teaches the recognizer this PC's programs, games and most visited sites with the synthetic voices; new ones
        every 30 min."""
        while True:
            if self.stt.model and self.speaker.tts:
                try:
                    try:
                        web.WEBS.update(ventanas.browser_sites())
                    except Exception as exc:
                        self._log("nombres: no he podido leer las webs del navegador (%s)" % exc)
                    names = [g["name"] for g in juegos.steam_games()] + list(archivos.programs()) + list(web.WEBS)
                    names = [n for n in dict.fromkeys(names) if nombres.worth(n)]
                    learnt = nombres.learn(names, self.names, self._synth, self.stt.text, busy=self._busy)
                    if learnt:
                        self._log("nombres: aprendidos %d programas, juegos y webs nuevos" % learnt)
                except Exception as exc:
                    self._log("nombres: no he podido aprender (%s)" % exc)
                time.sleep(1800)
            else:
                time.sleep(10)

    def _away(self):
        """The lab may run: the user has not touched the PC for a while, no game, and Jarvis is not busy."""
        return (app.CONFIG.get("lab", True) and not self._busy()
                and laboratorio.idle_seconds() >= app.CONFIG.get("lab_idle_min", 10) * 60)

    def _lab_loop(self):
        """Jarvis tests himself while the user is away: rounds of a few phrases, at most every 5 minutes."""
        lab = None
        while True:
            time.sleep(LAB_EVERY if lab else 60)
            try:
                if not (self.stt.model and self.speaker.tts and self._away()):
                    continue
                if lab is None:
                    brain = cerebro.Brain(app.CONFIG.get("claude_model", "claude-haiku-5-5"), None, lambda intent: None,
                                          lambda: "", lambda line: self._log(line.replace("claude:", "lab claude:")),
                                          os.path.join(rutas.DATA, "claude-cwd"),
                                          local_model=app.CONFIG.get("local_model", config.LOCAL_MODEL))
                    lab = laboratorio.Lab(os.path.join(rutas.DATA, "lab"), brain, self._synth, self.stt.text,
                                          self.names.correct, reglas.quick, self.names, self._log,
                                          budget=app.CONFIG.get("lab_tokens_dia", 100000), try_volume=lab_volume,
                                          per_day=app.CONFIG.get("lab_frases_dia", 60))
                lab.round(self._away, limit=LAB_ROUND)
            except Exception as exc:
                self._log("lab: %s" % exc)

    def _busy(self):
        return app.GAME.on or self.listening or self.thinking or time.time() < self.speak_until

    def _synth(self, text, voice, lang):
        import numpy
        with self.speaker.lock:
            samples, rate = self.speaker.tts.create(text, voice=voice, speed=1.05, lang=lang)
        idx = numpy.round(numpy.arange(0, len(samples), rate / 16000.0)).astype(int)
        quiet = numpy.zeros(4000, numpy.float32)  # 0.25 s at 16 kHz
        return numpy.concatenate([quiet, samples[idx[idx < len(samples)]].astype(numpy.float32), quiet])

    def talk(self, on):
        if not self.listener:
            raise RuntimeError("la escucha por voz no está disponible")
        if on and app.CONFIG.get("private"):
            raise RuntimeError("estás en modo privado; quítalo con el candado")
        with self.lock:
            if on:
                self.conv_until = time.time() + 30
                self.listening = True
                self.listener.listen_now(0, 8)
            else:
                self.conv_until = 0.0
                self.listening = False
                self.listener.cancel()

    def _transcribe(self, pcm):
        started = time.time()
        try:
            if self.stt.model:
                return self.names.correct(self.stt(pcm))
            # Whisper stands in when Parakeet cannot load, and also while its model downloads the first time.
            if self.stt.status.startswith(("no disponible", "descargando")) and not self.whisper:
                from sereno.voz import transcripcion
                self.whisper = transcripcion.Whisper(os.path.join(rutas.ROOT, "models", "whisper"))
            return self.names.correct(self.whisper(pcm, self._prompt())) if self.whisper else ""
        finally:
            self.stt_secs = time.time() - started

    def set_private(self, on):
        """Private mode: Jarvis closes the microphone and the Windows mic is muted too, so nothing hears the room.
        Only the panel can end it, since Jarvis can no longer hear."""
        with app.CONFIG_LOCK:
            if bool(app.CONFIG.get("private")) == on:
                return
            if on:
                app.CONFIG["private_mic_was_muted"] = bool(app.STATS.audio.get("mic_muted"))
            app.CONFIG["private"] = on
            config.save_live_config()
        with self.lock:
            self.conv_until, self.listening = 0.0, False
        if self.listener:
            self.listener.cancel()
        audio.set_mute(audio.CAPTURE, on or app.CONFIG.get("private_mic_was_muted", False))
        app.STATS.refresh_audio()
        self._log("modo privado %s" % ("activado" if on else "desactivado"))

    def _speak(self, text):
        try:
            return self.speaker(text) if self.speaker else None
        except Exception as exc:
            self._log("voz: %s" % exc)
            return None

    def clip(self, reply):
        """Speaks the reply with the PC's neural voice: {"audio": id, "dur": seconds}, or {} to let the phone use its own."""
        made = self._speak(reply)
        if not made:
            return {}
        with self.lock:
            self.seq += 1
            self.clips[self.seq] = made[0]
            while len(self.clips) > 6:
                self.clips.popitem(last=False)
            return {"audio": self.seq, "dur": round(made[1], 1)}

    def say(self, text):
        """Voice for a reply to the microphone. With pc_voice (default) the PC plays it on its own output (the
        headset) and the event carries no clip, so phone and tablet stay quiet; otherwise the phone fetches the clip.
        The PC voice goes sentence by sentence: Kokoro needs ~3.5 s for a briefing but ~0.3 s for its first sentence."""
        from sereno.voz import habla
        parts = habla.sentences(text)
        if not app.CONFIG.get("pc_voice", True) or not parts:
            return self.clip(text)
        first = self._speak(parts[0])
        if not first:
            return {}
        self.headset = self._headset()
        with self.lock:
            self.reply_turn += 1
            turn, hush = self.reply_turn, self.hush
        try:
            self._play(first[0])
        except (OSError, RuntimeError) as exc:
            self._log("voz en el PC: %s" % exc)
            return self.clip(text)
        if len(parts) > 1:
            threading.Thread(target=self._say_rest, args=(parts[1:], time.time() + first[1], turn, hush),
                             daemon=True).start()
        # Only the first sentence is measured. Scaling it overshot by 4 s on a briefing (a short first sentence carries
        # proportionally more silence), and the follow-up listening waits that long; Kokoro reads ~16 characters/s.
        return {"dur": round(first[1] + len(" ".join(parts[1:])) / 16.0, 1), "pc": True}

    def _say_rest(self, parts, free_at, turn, hush):
        for part in parts:
            made = self._speak(part)
            if not made:
                return
            time.sleep(max(0.0, free_at - time.time()))
            with self.lock:
                if (self.reply_turn, self.hush) != (turn, hush):
                    return
            try:
                self._play(made[0])
            except (OSError, RuntimeError) as exc:
                self._log("voz en el PC: %s" % exc)
                return
            free_at = time.time() + made[1]

    def _play(self, wav):
        import winsound
        # PlaySound can't play from memory asynchronously, and the file still playing can't be rewritten: alternate.
        with self.lock:
            self.pc_turn ^= 1
            path = os.path.join(rutas.DATA, "voz-pc-%d.wav" % self.pc_turn)
            # Still under the lock: a third reply would otherwise rewrite this file before it starts playing.
            with open(path, "wb") as f:
                f.write(wav)
            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)

    def _beep(self, kind):
        # winsound.Beep is a harsh square wave; a soft pre-rendered chime played async costs nothing.
        import winsound
        if not app.CONFIG.get("wake_sound", True):
            return
        try:
            path = chime_file(kind)
            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except (OSError, RuntimeError) as exc:
            self._log("sonido: %s" % exc)

    def _vad(self, transcripcion):
        try:
            return transcripcion.Vad()
        except Exception as exc:
            self._log("silero no disponible: %s" % exc)
            return None

    def _cut(self, why):
        with self.lock:
            cut = time.time() < self.speak_until
            if cut:
                self.hush += 1
                self.speak_until = 0.0
                self._log(why)
        if cut and app.CONFIG.get("pc_voice", True):
            import winsound
            winsound.PlaySound(None, 0)

    def _barge(self):
        self._cut("interrumpido al hablarle")

    def _headset(self):
        try:
            out = next((d["label"] for d in audio.output_devices() if d.get("default")), "")
        except Exception:
            return False
        return bool(HEADSET.search(out))

    def _can_be_cut(self):
        """Talking over Jarvis cuts him off only if the microphone can't hear him: a reply on speakers would cut itself."""
        if time.time() >= self.speak_until or not app.CONFIG.get("pc_voice", True):
            return False
        # Off unless asked for: with friends on Discord, talking to them cut every reply.
        forced = app.CONFIG.get("cortar_hablando", False)
        return self.headset if forced == "auto" else bool(forced)

    def _wake(self, followup):
        if not followup:
            self._cut("interrumpido mientras hablaba")
            self._beep("wake")
        if app.CONFIG.get("claude", True):
            app.BRAIN.warm(ordenes.assistant_context)
        with self.lock:
            self.listening = True
            self.conv_until = max(self.conv_until, time.time() + 30)

    def _early(self, text):
        # In the turn after a quiet move only moves count, and the rules know them.
        if text and app.BRAIN and app.CONFIG.get("claude", True) and not self.nav_turn:
            ordenes.think_ahead(text, act=not self.listener.followup)

    def _idle(self, followup):
        with self.lock:
            self.listening, self.nav_turn = False, False
            # Silence ends the conversation, like hanging up; only a wake word that led nowhere deserves the beep.
            self.conv_until = 0.0
            if followup:
                # Logged so a "sí" that never reached the brain (after «¿Lo hago?») shows up in voz.log.
                self._log("seguimiento: no oí nada")
                return
        self._log("activado pero no entendí nada")
        traza.TRACE.ignored("", "voice", (), "activado pero no entendí nada")
        self._beep("miss")

    def _log(self, line):
        path = os.path.join(rutas.DATA, "voz.log")
        try:
            if os.path.exists(path) and os.path.getsize(path) > 200000:
                os.replace(path, path + ".1")
            with open(path, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
        except OSError:
            pass

    def _command(self, texts):
        if app.BRAIN and app.CONFIG.get("claude", True):
            text = texts[0]
        else:
            ctx = ordenes.assistant_context()
            text = next((t for t in texts if reglas.interpret(t, ctx).get("do")), texts[0])
        nav_turn, self.nav_turn = self.nav_turn, False
        if not getattr(self.listener, "woke", True) and FOREIGN.search(text):
            self._log("seguimiento: ignoro «%s»" % text)
            traza.TRACE.ignored(text, "voice", texts, "seguimiento sin «Jarvis» en otro idioma")
            with self.lock:
                self.listening, self.conv_until = False, 0.0
            return
        if nav_turn and not getattr(self.listener, "woke", True):
            said = reglas.clean(text)
            if REPEAT_NAV.match(said) and self.last_nav:
                text = self.last_nav
            elif not reglas.nav(said):
                # Opened without the wake word: friends' chat or a video must not become an order.
                self._log("navegación: ignoro «%s»" % text)
                traza.TRACE.ignored(text, "voice", texts, "seguimiento sin «Jarvis» que no era un movimiento")
                with self.lock:
                    self.listening, self.conv_until = False, 0.0
                return
        with self.lock:
            self.listening, self.thinking = False, True
        order = traza.TRACE.start(text, "voice", heard=texts)
        started = time.time()
        # With the PC's voice, a reply with no actions is spoken while the brain is still writing it.
        live = SpokenStream(self) if app.CONFIG.get("pc_voice", True) and getattr(self.speaker, "tts", None) else None
        try:
            result = ordenes.ask(text, alts=texts[1:], on_sentence=live.feed if live else None)
        except Exception as exc:
            result = {"reply": "No he podido hacerlo: %s" % exc}
            traza.TRACE.add("error", "No he podido hacerlo: %s" % exc)
            frames = traceback.format_exc(limit=3).strip().splitlines()
            self._log("error: %s | %s" % (exc, " <- ".join(f.strip() for f in frames[-3:])))
        reply = result.get("reply", "")
        self._log("oído=%s | elegido=%s | respuesta=%s" % (" / ".join(texts), text, reply))
        thought = time.time()
        if live and result.get("spoken"):
            rest = remainder(reply, result["spoken"])
            if rest:
                live.feed(rest)
            voice = {"dur": live.close(), "pc": True}
            self._log("voz: empezó a hablar mientras el cerebro escribía")
        else:
            if live:
                live.close()
            voice = self.say(reply) if reply else {}
        self._log("tiempos: transcripción %.1f s, cerebro y acción %.1f s, voz %.1f s" % (
            self.stt_secs, thought - started, time.time() - thought))
        traza.TRACE.finish(reply, order=order, ok=result.get("ok") is not False, confirm=bool(result.get("confirm")),
                           times={"transcripcion": self.stt_secs, "cerebro_y_accion": thought - started,
                                  "voz": time.time() - thought})
        # The phone polls every second and then fetches the audio; without the PC voice it reads ~14 characters/s.
        speaking = voice.get("dur", len(reply) / 14.0) + 1.5
        with self.lock:
            self.thinking = False
            self.seq += 1
            self.event = dict({"id": self.seq, "heard": text, "reply": reply, "confirm": result.get("confirm"),
                               "cancel": result.get("cancel"), "at": time.time()}, **voice)
            self.speak_until = time.time() + speaking
            # Only a question opens a turn without the wake word: after any reply it took friends' chat as orders.
            asks = result.get("confirm") or reply.rstrip().endswith("?")
            if self.conversing() and asks:
                self.conv_until = time.time() + speaking + 10
                self.listener.listen_now(speaking, 6, followup=True)
            elif self.conversing() and result.get("quiet") and not app.GAME.on:
                # Seen on screen, so no words: a chime, then the next short move ("baja", "más") needs no wake word.
                if reglas.nav(reglas.clean(text)):
                    self.last_nav = text
                self.nav_turn = True
                self.conv_until = time.time() + NAV_WINDOW + 2
                self.listener.listen_now(0.2, NAV_WINDOW, followup=True, eager=ordenes.is_move)
        if result.get("quiet"):
            self._beep("ok")
        elif result.get("nothing"):
            self._beep("miss")

    def announce(self, text, confirm=None):
        """Jarvis speaks on his own (game summary, an on-screen task that ended): same path as a reply, so the phone
        plays it. confirm: token of what waits for a yes; the user can then answer without the wake word."""
        traza.TRACE.add("say", text)
        voice = self.say(text)
        with self.lock:
            self.seq += 1
            self.event = dict({"id": self.seq, "heard": "", "reply": text, "confirm": confirm, "at": time.time()},
                              **voice)
            speaking = voice.get("dur", len(text) / 14.0) + 1.5
            self.speak_until = time.time() + speaking
            if confirm:
                self.conv_until = time.time() + speaking + 10
                self.listener.listen_now(speaking, 6, followup=True)

    def snapshot(self):
        with self.lock:
            event = self.event if self.event and time.time() - self.event["at"] < 30 else None
            return {"voice": {"on": app.CONFIG.get("voice", True), "listening": self.listening, "event": event,
                              "hush": self.hush, "private": bool(app.CONFIG.get("private")),
                              "thinking": self.thinking, "conv": self.conversing(),
                              "status": ("%s · transcripción %s · voz %s" % (self.listener.status, self.stt.status,
                                                                       self.speaker.status))
                              if self.listener else "no disponible"}}
