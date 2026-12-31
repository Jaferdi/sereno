"""Speech to text for the few seconds after the wake word (Parakeet, Whisper as fallback), the voice detector and
the early transcription that starts in the pause at the end of an order."""
import re
import threading

from sereno.voz import microfono


class Whisper:
    """Fallback transcription of the few seconds after the wake word, while Parakeet cannot load or is still
    downloading. Too heavy to listen all day, so it only runs on demand."""

    def __init__(self, root, size="small"):
        self.model = None
        self.status = "cargando"
        threading.Thread(target=self._load, args=(root, size), daemon=True).start()

    def _load(self, root, size):
        try:
            from faster_whisper import WhisperModel
            self.model = WhisperModel(size, device="cpu", compute_type="int8", cpu_threads=4, download_root=root)
            self.status = "listo"
        except Exception as exc:
            self.status = "no disponible: %s" % exc

    def __call__(self, pcm, prompt=None):
        if not self.model:
            return ""
        import numpy
        audio = numpy.frombuffer(pcm, dtype=numpy.int16).astype(numpy.float32) / 32768.0
        segments, _ = self.model.transcribe(audio, language="es", beam_size=3, initial_prompt=prompt, vad_filter=True,
                                            condition_on_previous_text=False, without_timestamps=True)
        return " ".join(s.text.strip() for s in segments if is_speech(s)).strip()


def int8_is_safe():
    """Whether this CPU runs the quantized (int8) speech model correctly: only with VNNI instructions.

    Without them (AVX2 only: Ryzen up to the 5000 series, Intel up to the 10th generation) onnxruntime multiplies
    8-bit values with an instruction that saturates, and the int8 Parakeet writes nonsense: on a Ryzen 5 5600X, a
    clean "Jarvis, ¿qué hora es?" came out as "How to be able to do that?" and real orders as nothing at all, so
    no order got through. The full-precision model on the same PC got it right."""
    try:
        from numpy._core._multiarray_umath import __cpu_features__ as features
    except Exception:
        return False
    return any(features.get(name) for name in ("AVX512VNNI", "AVX512_CLX", "AVX512_ICL", "AVX512_SPR", "AVXVNNI"))


class Parakeet:
    """NVIDIA's Parakeet TDT 0.6B v3 through onnx-asr, on the CPU: 0.1 s an order against Whisper small's 1.2 s on a
    Ryzen 5 7600X, as good on everyday Spanish. It takes no prompt; installed names are fixed afterwards by nombres.py
    (.local/sereno-stt/parakeet_vs_whisper.py).

    precision: "int8" (~670 MB, in `root`), "fp32" (full precision, ~2.5 GB, in `root`-fp32; 0.2-0.6 s an order on a
    Ryzen 5 5600X) or "auto", which takes int8 only where int8_is_safe(). Downloaded the first time."""

    def __init__(self, root, threads=4, precision="auto"):
        self.model = None
        self.precision = precision if precision in ("int8", "fp32") else ("int8" if int8_is_safe() else "fp32")
        self.status = "cargando"
        threading.Thread(target=self._load, args=(root, threads), daemon=True).start()

    def _load(self, root, threads):
        try:
            import os

            import onnx_asr
            import onnxruntime
            # Capped like Whisper's, so an order spoken mid-game doesn't take every core from the game.
            opts = onnxruntime.SessionOptions()
            opts.intra_op_num_threads = threads
            int8 = self.precision == "int8"
            # Each precision in its own folder: onnx-asr takes an existing folder as complete and downloads nothing.
            folder = root if int8 else root + "-fp32"
            if not os.path.isdir(folder):
                self.status = "descargando el modelo (%s)" % ("670 MB" if int8 else "2,5 GB")
            self.model = onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v3", folder, quantization="int8" if int8 else None,
                                             sess_options=opts)
            self.status = "listo" if int8 else "listo (precisión completa)"
        except Exception as exc:
            self.status = "no disponible: %s" % exc

    def text(self, audio):
        """`audio`: float32 samples at 16 kHz."""
        return self.model.recognize(audio, sample_rate=microfono.RATE).strip() if self.model else ""

    def __call__(self, pcm):
        import numpy
        return self.text(numpy.frombuffer(pcm, dtype=numpy.int16).astype(numpy.float32) / 32768.0)


# What Whisper writes over noise or silence, learnt from subtitled videos; never a real order.
HALLUCINATION = re.compile(r"amara\.org|subt[ií]tulos (realizados|por)|gracias por ver|suscr[ií]bete", re.I)


def is_speech(segment):
    """Whisper's own thresholds for "this was noise": no speech and low confidence, or a looping repetition.
    Dropping a segment is safe: with nothing left the order is empty and the listener treats it as silence."""
    if segment.no_speech_prob > 0.6 and segment.avg_logprob < -1.0:
        return False
    return segment.compression_ratio <= 2.4 and not HALLUCINATION.search(segment.text)


class Vad:
    """Silero, the voice detector faster-whisper already ships (Whisper runs it inside): is someone talking?"""
    FRAME = 512  # 32 ms

    def __init__(self):
        from faster_whisper.vad import get_vad_model
        self.model = get_vad_model()

    def has_speech(self, pcm, frames=6):
        """At least `frames` frames (6 is ~0.2 s) that Silero rates as speech."""
        import numpy
        audio = numpy.frombuffer(pcm, dtype=numpy.int16).astype(numpy.float32) / 32768.0
        usable = len(audio) // self.FRAME * self.FRAME
        if usable < self.FRAME * frames:
            return False
        return int((self.model(audio[:usable]) > 0.5).sum()) >= frames


class Early:
    """Idea from Freefall (audio/early.py): Whisper starts in the pause at the end of the order. The listener closes it
    after ~0.7 s of silence (escucha.ORDER_PAUSE_CHUNKS) and the early transcription is already done by then.
    Talking again after the pause, even softly, drops the early text and the whole order is transcribed as before.
    on_text(text): the text as soon as it is ready, for the model to start on it (cerebro.think_ahead)."""
    PAUSE_CHUNKS = 2  # with 3 every order was 0.1 s later, and a breath that starts it too soon only drops the text

    def __init__(self, transcribe, room_db=-60.0, on_text=lambda text: None):
        self.transcribe, self.room, self.heard, self.quiet, self.job = transcribe, room_db, False, 0, None
        self.on_text = on_text

    def feed(self, chunk, audio):
        """`audio` returns the order so far; it is only copied when Whisper starts."""
        db = microfono.rms_db(chunk)
        if db > max(-45.0, self.room + 12):
            level = "voice"
        elif db > max(-62.0, self.room + 6):
            level = "sound"
        else:
            level = "quiet"
        # Before any voice the room level follows whatever is there (a fan); after it only quiet moves it, so a soft
        # last word can't raise the room over itself.
        if not self.heard or level == "quiet":
            self.room = 0.85 * self.room + 0.15 * db
        self.heard = self.heard or level == "voice"
        if level == "quiet" or not self.heard:
            self.quiet += 1
        else:
            self.quiet = 0
            if self.job:
                self.job["valid"] = False
        if self.heard and self.quiet >= self.PAUSE_CHUNKS and not (self.job and self.job["valid"]):
            if self.job and not self.job["done"].is_set():
                return  # one Whisper at a time; the next pause retries
            job = {"valid": True, "text": "", "done": threading.Event(), "pcm": audio()}
            threading.Thread(target=self._run, args=(job,), daemon=True).start()
            self.job = job

    def _run(self, job):
        try:
            job["text"] = self.transcribe(job["pcm"])
            if job["valid"] and job["text"]:
                self.on_text(job["text"])
        except Exception:
            job["text"] = ""
        finally:
            job["done"].set()  # after on_text(): the order cannot be carried out there and in the pause at once

    def ready(self):
        """The early text if it is done and still covers everything said, without waiting; else None."""
        job = self.job
        return job["text"] if job and job["done"].is_set() and job["valid"] else None

    def take(self):
        """The early text if it covers everything said, else None (the caller transcribes the whole order)."""
        job, self.job = self.job, None
        if not job:
            return None
        # Also when it was dropped: the full transcription would only queue behind it.
        if not job["done"].wait(10):
            return None
        return (job["text"] or None) if job["valid"] else None
