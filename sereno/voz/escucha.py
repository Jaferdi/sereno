"""Always-on wake word for the panel: listens to the PC's microphone with openWakeWord, fully offline.

A tiny model (only the wake phrase, 1.6 ms per 80 ms of audio) runs all the time; the transcription
(Parakeet) only runs for the few seconds of an order after it.
"""
import collections
import os
import re
import threading
import time

from sereno.voz import microfono, transcripcion


# 100 ms chunks of voice in a row that cut Jarvis off: long enough that a cough or a click doesn't.
BARGE_CHUNKS = 4

# Seconds before loading the wake model again: the first run downloads it, and there may be no network yet.
DETECTOR_RETRY = 30

# The order ends after this much silence once it has begun (100 ms chunks): long enough that a breath
# doesn't close it, since "abre el navegador, ... y busca Dune 3" is one order.
ORDER_PAUSE_CHUNKS = 7

# When Parakeet checks the wake word (100 ms chunks since the detector fired) and how many chunks before that it takes.
# It looks again 0.3 s later because the detector may fire before the word is over. One second first: after more of a
# video it writes the video and drops the "oye Jarvis" at the end; two as a last resort, which a quiet room needs.
WAKE_LOOKS = {0: (10,), 3: (10, 20)}
# Called again this many seconds after a refusal, it is someone insisting, however Parakeet spells their "Jarvis".
# Sooner than anyone can notice and say it again, it is the same talk going on.
INSIST_SECS = (1.5, 6)

# Between orders, how often it looks for another microphone to use (100 ms chunks): 0.4 ms each time.
MIC_CHECK_CHUNKS = 20

NO_VOICE = "(Silero no oye a nadie hablando)"

# How the recognizer may spell "Jarvis" in Spanish: Jarvis, Yarvis, Harvis, Charvis, Carvis, Jarbis, Jervis...
# Parakeet writes "Harvey" or "Harveys" more often than not, "Arvis", "Sarvis" or "Farvis" when the "J" is clipped, and
# "Hazarvis" or "Tarby's" when it runs into the "oye". Without the "r" it needs the final "s": "oye, Javi" is someone
# calling the user.
JARVIS_LIKE = (r"(?:(?:j|y|ll|h|ch|sh|g|dj|c|k)[aáeé][vb][ií]e?s|"
               r"(?!derb)\w*[aáeé]r{1,2}[vb](?:[iíy]e?|e[eiy])['’]?[sz]?)")


def wake_pattern(wake_word):
    # "Jarvis" counts whatever the word in Ajustes is: that setting does not change what the detector waits for.
    word = JARVIS_LIKE if wake_word == "jarvis" else r"(?:%s|%s)" % (re.escape(wake_word), JARVIS_LIKE)
    return re.compile(r"\b%s\b" % word, re.I)


class WakeDetector:
    """openWakeWord on the CPU: a small model that scores every 80 ms of audio for one wake phrase (1.6 ms of work).
    `model` is the name of a bundled model ("hey_jarvis") or the path of a trained .onnx; `verifier` is an optional
    .pkl trained on the user's own voice with openwakeword.train_custom_verifier, whose score replaces the model's."""

    def __init__(self, model="hey_jarvis", verifier=None, threshold=0.5, vad_threshold=0.0):
        import openwakeword
        from openwakeword.model import Model
        self.threshold = threshold
        # download_models takes names: a custom .onnx only needs the feature models that come with any of them.
        bundled = "hey_jarvis" if model.endswith((".onnx", ".tflite")) else model

        def build():
            args = {"vad_threshold": vad_threshold}
            if verifier:
                args["custom_verifier_models"] = {os.path.splitext(os.path.basename(model))[0]: verifier}
            return Model(wakeword_models=[model], inference_framework="onnx", **args)

        try:
            self.model = build()
        except Exception:
            # First run: the feature models (and a bundled wake model) are downloaded once, ~5 MB.
            openwakeword.utils.download_models([bundled])
            self.model = build()

    def heard(self, pcm):
        import numpy
        scores = self.model.predict(numpy.frombuffer(pcm, dtype=numpy.int16))
        return max(scores.values(), default=0.0) >= self.threshold

    def reset(self):
        """Forget the audio so far: otherwise the same phrase fires again on the next chunks."""
        self.model.reset()


# What the order may start with after the wake word: "oye", then Jarvis or the tail of it if the model fired late.
WAKE_LEAD = r"(?:oye\W+)?"
WAKE_TAIL = r"(?:[vb][ií]e?s\b)"


class Listener:
    """Runs in a background thread. on_wake() fires when the wake word is heard, on_command(texts) with what followed
    (Parakeet's text), on_reject(text) when a wake-word hit turned out to be something else or noise. on_early(text)
    gives the order before the pause that closes it is over: it may still go on.

    The wake word is openWakeWord's and Parakeet confirms it, the end of the order is a pause that Silero hears, and the
    words are Parakeet's.
    """

    def __init__(self, on_wake, on_command, on_idle, wake_word="jarvis", enabled=lambda: True, debug_wav=None,
                 transcribe=None, wake_enabled=lambda: True, mic=lambda: None, on_reject=lambda text: None,
                 before_wake=None, vad=None, speaking=lambda: False, on_barge=lambda: None, detector=None,
                 on_early=lambda text: None):
        self.make_detector, self.wake_word, self.debug_wav, self.audio = detector, wake_word, debug_wav, []
        # speaking() is only true when Jarvis can't hear himself (headset): then talking over him cuts him off.
        self.vad, self.speaking, self.on_barge, self.replay = vad, speaking, on_barge, b""
        self.transcribe, self.wake_enabled, self.mic = transcribe, wake_enabled, mic
        self.on_reject, self.via_wake, self.wake_re = on_reject, False, wake_pattern(wake_word)
        self.lead_re = re.compile(r"^\W*%s(?:%s)?\W*" % (WAKE_LEAD, self.wake_re.pattern), re.I)
        # Orders that may come before the wake word ("Buenos días, Jarvis"); anything else ending in it is ignored.
        self.before_wake, self.pre_audio = re.compile(before_wake, re.I) if before_wake else None, b""
        self.armed, self.followup, self.cancelled, self.eager = None, False, False, None
        # Whether the last order began with the wake word: in a turn opened without it, that marks a new order.
        self.woke = False
        self.refused = 0.0  # when Parakeet last heard words that were not the wake word
        self.early, self.room_db = None, -60.0
        self.on_wake, self.on_command, self.on_idle, self.enabled = on_wake, on_command, on_idle, enabled
        self.on_early = on_early
        self.status = "arrancando"
        threading.Thread(target=self._run, daemon=True).start()

    def listen_now(self, delay=0.0, timeout=7.0, followup=False, eager=None):
        """Captures a command without the wake word: a button press, or the next turn of a conversation once the
        reply has been spoken (delay) so the microphone doesn't hear Jarvis himself.
        eager(text): true for an order complete as heard so far; it then ends as soon as the text is ready."""
        self.cancelled = False
        self.armed = (time.time() + delay, timeout, followup, eager)

    def cancel(self):
        self.armed, self.cancelled = None, True

    def _run(self):
        while True:
            try:
                detector = self.make_detector()
                break
            except Exception as exc:
                self.status = "la palabra de activación no se pudo cargar: %s" % exc
                time.sleep(DETECTOR_RETRY)
        while True:
            if not self.enabled():
                self.status = "apagado"
                time.sleep(0.3)
                continue
            mic = None
            try:
                index, name = microfono.pick_microphone(self.mic())
                # 2 s of them: nobody reads the microphone while the wake word is checked, and the order comes right
                # after.
                mic = microfono.Microphone(index, buffers=20)
                self.status = "escuchando (%s)" % name
                self._loop(detector, mic, name)
            except Exception as exc:
                self.status = "error: %s" % exc
                time.sleep(3)
            finally:
                if mic:
                    mic.close()

    def _voice(self, chunk):
        if self.vad:
            return self.vad.has_speech(chunk, frames=2)
        return microfono.rms_db(chunk) > max(-45.0, self.room_db + 12)

    def _begin_order(self, via_wake):
        self.audio, self.pre_audio, self.via_wake = [], b"", via_wake
        self.early = transcripcion.Early(self.transcribe, self.room_db, lambda text: self.on_early(
            self._strip_wake(text))) if self.transcribe else None

    def _loop(self, detector, mic, name=None):
        """Until it is switched off or, between orders, `name` is no longer the microphone to use."""
        fed = waiting = 0
        recent = collections.deque()  # (byte offset, chunk) for the last few seconds
        ordering, cmd_until, voiced, paused, spoke = False, 0.0, 0, 0, False
        fired = None  # chunks since the detector fired, until Parakeet settles whether it was the wake word
        while self.enabled():
            data = mic.read()
            if self.cancelled:
                # Cleared even with no order under way: a cancel() while idle (entering or leaving private mode)
                # used to stay set and throw away the next "Jarvis, ..." as soon as it started.
                self.cancelled, fired = False, None
                if ordering:
                    ordering, fed = False, 0
                    detector.reset()
                    recent.clear()
                    continue
            if not ordering:
                armed = self.armed
                if armed and time.time() >= armed[0]:
                    self.armed, self.followup, self.eager = None, armed[2], armed[3]
                    self.on_wake(armed[2])
                    self._begin_order(via_wake=False)
                    ordering, cmd_until, paused, fired = True, time.time() + armed[1], 0, None
                    # What was said over Jarvis (barge-in) is the start of the turn, so there is voice already.
                    spoke = bool(self.replay)
                    if self.replay:
                        replay, self.replay = self.replay + data, b""
                        self._heard(replay)
                    continue
                # Unplugged to free its port and plugged in again, the good one came back to a Jarvis listening to a
                # headset that was off, until he was restarted.
                waiting += 1
                if name and fired is None and waiting % MIC_CHECK_CHUNKS == 0 \
                        and microfono.pick_microphone(self.mic())[1] != name:
                    return
                # While a reply is being spoken (armed, not yet due) the wake word still counts: it cuts Jarvis off.
                if not self.wake_enabled():
                    continue
                recent.append((fed, data))
                fed += len(data)
                # The room's level while waiting for the wake word: falls at once, rises 1 dB a second.
                self.room_db = min(microfono.rms_db(data), self.room_db + 0.1)
                while recent and recent[0][0] < fed - microfono.RATE * 2 * 8:
                    recent.popleft()
                voiced = voiced + 1 if self.vad and self.speaking() and self.vad.has_speech(data, frames=2) else 0
                if voiced >= BARGE_CHUNKS:
                    voiced = 0
                    self.on_barge()
                    if self.armed:
                        # The conversation's next turn opens now, starting with what was already said over him.
                        self.armed = (time.time(),) + self.armed[1:]
                        self.replay = b"".join(chunk for _, chunk in list(recent)[-(BARGE_CHUNKS + 2):])
                        continue
                if detector.heard(data):
                    detector.reset()
                    fired = 0
                elif fired is not None:
                    fired += 1
                if fired not in WAKE_LOOKS:
                    continue
                chunks = [chunk for _, chunk in recent]
                looks = [b"".join(chunks[-(before + fired):]) for before in WAKE_LOOKS[fired]]
                if not self._called(looks, last=fired > 0):
                    if fired:
                        fired = None
                    continue
                self.armed, self.followup, self.eager = None, False, None
                self.on_wake(False)
                self._begin_order(via_wake=True)
                # The model fires at the end of the phrase, a little late: the chunk it fired on may already hold the
                # first word of the order, and WAKE_TAIL strips what is left of "Jarvis" in it.
                for chunk in chunks[-(fired + 1):]:
                    self._heard(chunk)
                if self.before_wake:
                    self.pre_audio = b"".join(chunks)[-microfono.RATE * 2 * 4:]
                ordering, cmd_until, paused, spoke, fired = True, time.time() + 7, 0, False, None
                recent.clear()
                fed = 0
                continue
            self._heard(data)
            talking = self._voice(data)
            if talking:
                spoke, paused = True, 0
            elif spoke:
                paused += 1
            finished = spoke and paused >= ORDER_PAUSE_CHUNKS and self._finish()
            if not finished and self.eager and self.early:
                early = self.early.ready()
                if early and self.eager(self._strip_wake(early)):
                    finished = self._finish()
            # 1.2 s of nothing after "Jarvis" is enough to look at what came before it.
            if not finished and self.pre_audio and not spoke and sum(map(len, self.audio)) >= microfono.RATE * 2 * 1.2 \
                    and not talking:
                finished = self._before_wake()
            # Someone still mid-sentence at the deadline gets more time instead of being cut off (long chained orders).
            if not finished and time.time() > cmd_until and not (time.time() < cmd_until + 13 and talking):
                self._finish()
                finished = True
            if finished:
                ordering, fed = False, 0
                detector.reset()
                recent.clear()

    def _called(self, looks, last):
        """Whether Parakeet hears the wake word too: the detector alone scores "oye, ya has visto" like "oye Jarvis".
        A voice it writes nothing for is trusted in the end: no model may be loaded yet."""
        insisting = not last and INSIST_SECS[0] < time.time() - self.refused < INSIST_SECS[1]
        if insisting or not self.transcribe:
            return True
        said = ""
        for audio in looks:
            try:
                said = self.transcribe(audio) or said
            except Exception:
                pass
            if self.wake_re.search(said):
                return True
        if not last:
            return False
        if said:
            self.refused = time.time()
        elif not self.vad or self.vad.has_speech(audio):
            return True
        self.on_reject(said or NO_VOICE)
        return False

    def _heard(self, data):
        self.audio.append(data)
        if self.early:
            self.early.feed(data, lambda: b"".join(self.audio))

    def _strip_wake(self, text):
        text = self.lead_re.sub("", text, count=1)
        return re.sub(r"^\W*%s\W*" % WAKE_TAIL, "", text, count=1, flags=re.I).strip() if self.via_wake else text.strip()

    def _before_wake(self):
        """Nothing followed the wake word: it may have closed the order ("¿Qué tengo hoy, Jarvis?")."""
        pre, self.pre_audio = self.pre_audio, b""
        if not self.transcribe:
            return False
        try:
            said = self.transcribe(pre)
        except Exception:
            return False
        wakes = list(self.wake_re.finditer(said))
        if not wakes:
            return False
        before = said[:wakes[-1].start()].rstrip(" ,.;:!?¡¿")
        if not self.before_wake.search(before):
            return False
        self._save_audio()
        self.on_command([before])
        return True

    def _finish(self):
        """The order is over: Parakeet's text for it goes to on_command, or to on_idle if nobody said anything."""
        audio = b"".join(self.audio)
        try:
            heard = (self.early and self.early.take()) or (self.transcribe(audio) if self.transcribe else "")
        except Exception:
            heard = ""
        text = self._strip_wake(heard)
        if not text:
            if self.via_wake and self.vad and not self.vad.has_speech(audio):
                self.on_reject(NO_VOICE)
                self.on_idle(True)
            else:
                # An empty follow-up turn (the move window) would overwrite the last real order's recording.
                if not self.followup:
                    self._save_audio()
                self.on_idle(self.followup)
            return True
        self._save_audio()
        self.woke = self.via_wake or bool(re.match(r"^\W*(%s)" % self.wake_re.pattern, heard, re.I))
        self.on_command([text])
        return True

    def _save_audio(self):
        if not self.debug_wav:
            return
        try:
            import wave
            with wave.open(self.debug_wav, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(microfono.RATE)
                w.writeframes(b"".join(self.audio))
        except OSError:
            pass
