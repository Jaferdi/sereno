import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import wave
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.voz import escucha  # noqa: E402
from sereno.voz import microfono  # noqa: E402
from sereno.voz import transcripcion  # noqa: E402

LOUD = b"\x00\x40" * (microfono.CHUNK // 2)
QUIET = b"\0" * microfono.CHUNK


class FakeDetector:
    """Hears the wake word in every chunk that starts with b"J"."""

    def __init__(self):
        self.resets = 0

    def heard(self, pcm):
        return pcm[:1] == b"J"

    def reset(self):
        self.resets += 1


class FakeMic:
    def __init__(self, chunks):
        self.chunks = list(chunks)

    def read(self):
        return self.chunks.pop(0) if self.chunks else b"\0\0"


def run_loop(listener, chunks, detector=None):
    mic = FakeMic(chunks)
    reads = iter(range(len(chunks) + 2))
    listener.enabled = lambda: next(reads, None) is not None
    listener._loop(detector or FakeDetector(), mic)


class InterruptTest(unittest.TestCase):
    def test_wake_word_cuts_a_reply_being_spoken(self):
        woke = []
        listener = escucha.Listener(woke.append, lambda t: None, lambda f: None)
        listener.listen_now(delay=60, timeout=6, followup=True)  # Jarvis is still talking for a minute
        run_loop(listener, [b"\0\0", b"JARVIS"])
        self.assertEqual(woke, [False])
        self.assertIsNone(listener.armed)


class OrderTextTest(unittest.TestCase):
    """What Parakeet writes becomes the order: the wake word is cut off its start, and nothing is discarded for
    not having it."""

    def finish(self, heard, via_wake=True, followup=False, vad=None):
        calls = {"command": [], "reject": [], "idle": []}
        listener = escucha.Listener(lambda f: None, calls["command"].append, calls["idle"].append,
                                   transcribe=lambda pcm: heard, on_reject=calls["reject"].append, vad=vad)
        listener.audio, listener.via_wake, listener.followup = [b"ORDER"], via_wake, followup
        listener._finish()
        return calls, listener

    def test_the_wake_word_is_cut_off_the_start(self):
        for heard, order in (("Jarvis, pon la música.", "pon la música."), ("Yarvis sube el volumen", "sube el volumen"),
                             ("Oye, Járvis, pon la música", "pon la música"), ("Harvey, abre YouTube.", "abre YouTube."),
                             ("vis, pon la música", "pon la música"), ("Bis. Sube el volumen", "Sube el volumen")):
            calls, _ = self.finish(heard)
            self.assertEqual(calls["command"], [[order]], heard)

    def test_a_missing_wake_word_does_not_drop_the_order(self):
        calls, _ = self.finish("Pon la música.")
        self.assertEqual(calls["command"], [["Pon la música."]])
        self.assertEqual(calls["reject"], [])

    def test_a_word_that_only_looks_like_the_leftover_of_the_wake_word_stays(self):
        calls, _ = self.finish("vi la película")
        self.assertEqual(calls["command"], [["vi la película"]])

    def test_follow_up_turn_records_whether_it_started_with_the_wake_word(self):
        calls, listener = self.finish("Harvey, abre YouTube.", via_wake=False)
        self.assertEqual((listener.woke, calls["command"]), (True, [["abre YouTube."]]))
        calls, listener = self.finish("Baja un poco.", via_wake=False)
        self.assertEqual((listener.woke, calls["command"]), (False, [["Baja un poco."]]))

    def test_an_order_after_the_wake_word_counts_as_woken(self):
        _, listener = self.finish("pon música")
        self.assertTrue(listener.woke)

    def test_nothing_heard_is_not_understood(self):
        calls, _ = self.finish("")
        self.assertEqual((calls["command"], calls["idle"]), ([], [False]))

    def test_wake_spellings(self):
        match = escucha.wake_pattern("jarvis").search
        for word in ("Jarvis", "jarvis", "Yarvis", "Harvis", "Charvis", "Jarbis", "Jervis", "Járvis", "Harvies", "Jarvies", "Carvis", "Karvis",
                     "Harvey", "Harveys", "Arvis", "Sarvis", "Farvis", "Hazarvis", "Jatarvis", "Hafarby", "Tarby's",
                     "Tarbiz", "Farbees"):  # Parakeet's spellings
            self.assertTrue(match("oye %s pon" % word), word)
        # "Javi" is what people call the user: only with the final "s" may it be a "Jarvis" that lost its "r".
        self.assertTrue(match("oye Javis pon"))
        for text in ("la", "Travis", "Davis", "harvest", "jardín", "chaval", "cervezas", "carbón", "Kevin", "Javi",
                     "Javier", "derbi", "derby", "servicio", "nervios"):
            self.assertFalse(match(text), text)
        self.assertTrue(escucha.wake_pattern("viernes").search("Viernes, pon música"))

    def test_jarvis_still_counts_with_another_word_in_the_settings(self):
        # The word in Ajustes does not change the detector, which keeps waiting for "oye Jarvis".
        self.assertTrue(escucha.wake_pattern("viernes").search("Oye, Harvis."))


class WakeCheckTest(unittest.TestCase):
    """The detector scores "oye, ya has visto" like "oye Jarvis", so Parakeet has to hear the wake word too. Until then
    nothing happens: no chime, no listening, no reply cut short."""

    WAKE = b"J" * microfono.CHUNK

    def run_listener(self, looks, chunks, listening=False, vad=None):
        """looks: what Parakeet writes each time, the last one repeated for the order."""
        calls, heard = {"wake": [], "command": [], "idle": [], "reject": []}, []

        def transcribe(pcm):
            heard.append(pcm)
            return looks[min(len(heard), len(looks)) - 1]

        listener = escucha.Listener(calls["wake"].append, calls["command"].append, calls["idle"].append,
                                   transcribe=transcribe, on_reject=calls["reject"].append, vad=vad)
        if listening:
            listener.listen_now(delay=60, timeout=6, followup=True)
        run_loop(listener, chunks)
        return calls, heard, listener

    def test_a_false_alarm_does_nothing(self):
        calls, _, _ = self.run_listener(["Oye, ya has visto eso."], [self.WAKE] + [LOUD] * 5 + [QUIET] * 10)
        self.assertEqual(calls, {"wake": [], "command": [], "idle": [], "reject": ["Oye, ya has visto eso."]})

    def test_a_false_alarm_does_not_cut_a_reply_being_spoken(self):
        calls, _, listener = self.run_listener(["Oye, ya avisas."], [self.WAKE] + [LOUD] * 5, listening=True)
        self.assertEqual(calls["wake"], [])
        self.assertIsNotNone(listener.armed)  # the turn after the reply still opens

    def test_a_word_cut_short_gets_a_second_look(self):
        calls, _, listener = self.run_listener(["Oye, ya.", "Oye, Jarvis.", "Jarvis, pon música."],
                                               [self.WAKE] + [LOUD] * 5 + [QUIET] * 10)
        self.assertEqual((calls["wake"], calls["command"], calls["reject"]), ([False], [["pon música."]], []))
        # What was said while waiting for that look is part of the order.
        self.assertTrue(b"".join(listener.audio).startswith(self.WAKE + LOUD * 3))

    def test_a_longer_stretch_is_the_last_resort(self):
        # One second first: with more of a video before it, Parakeet writes the video and drops the "oye Jarvis".
        calls, heard, _ = self.run_listener(["Oyejar misericordia.", "Oyejar mis pon.", "Oye, Harvis, pon."],
                                            [LOUD] * 50 + [self.WAKE] + [LOUD] * 5 + [QUIET] * 10)
        self.assertEqual([len(pcm) / microfono.CHUNK for pcm in heard[:3]], [10, 13, 23])
        self.assertEqual((calls["wake"], calls["reject"]), ([False], []))

    def test_calling_again_right_after_a_refusal_always_works(self):
        # Whatever Parakeet makes of someone's "Jarvis", they are never left without an answer.
        for ago, woken in ((1, False), (3, True), (10, False)):
            woke = []
            listener = escucha.Listener(woke.append, lambda t: None, lambda f: None,
                                        transcribe=lambda pcm: "Oye, Star B.")
            run_loop(listener, [self.WAKE] + [LOUD] * 5)
            self.assertEqual(woke, [])
            listener.refused -= ago
            run_loop(listener, [self.WAKE] + [LOUD] * 5)
            self.assertEqual(bool(woke), woken, ago)  # sooner than a person could, it is the same talk going on

    def test_the_second_look_does_not_turn_the_same_talk_into_insisting(self):
        now = [1000.0]
        woke = []
        listener = escucha.Listener(woke.append, lambda t: None, lambda f: None, transcribe=lambda pcm: "Oye, ya.")
        listener.refused = now[0] - 1.4
        mic = FakeMic([self.WAKE] + [LOUD] * 5)
        reads = iter(range(6))
        listener.enabled = lambda: next(reads, None) is not None

        def read(chunk=mic.read):
            now[0] += 0.1
            return chunk()
        mic.read = read
        with mock.patch.object(escucha.time, "time", lambda: now[0]):
            listener._loop(FakeDetector(), mic)
        self.assertEqual(woke, [])

    def test_a_noise_twice_in_a_row_is_not_insisting(self):
        calls, _, _ = self.run_listener([""], ([self.WAKE] + [LOUD] * 5) * 2, vad=FakeVad())
        self.assertEqual((calls["wake"], len(calls["reject"])), ([], 2))

    def test_a_voice_with_nothing_transcribed_is_trusted(self):
        # Parakeet is still loading, or downloading the first time.
        for vad in (None, FakeVad()):
            calls, _, _ = self.run_listener([""], [self.WAKE] + [b"VOICE1"] * 5 + [QUIET] * 10, vad=vad)
            self.assertEqual((calls["wake"], calls["reject"]), ([False], []))

    def test_a_noise_without_words_is_dropped(self):
        # 41 on 22-12: each one chimed and got a Claude process ready.
        calls, _, _ = self.run_listener([""], [self.WAKE] + [LOUD] * 5 + [QUIET] * 10, vad=FakeVad())
        self.assertEqual((calls["wake"], calls["idle"], len(calls["reject"])), ([], [], 1))

    def test_cancelling_drops_a_look_still_to_come(self):
        looks = []
        listener = escucha.Listener(lambda f: None, lambda t: None, lambda f: None,
                                   transcribe=lambda pcm: looks.append(pcm) or listener.cancel() or "Oye, ya.")
        run_loop(listener, [self.WAKE] + [LOUD] * 5)
        self.assertEqual(len(looks), 1)


class TrailingWakeTest(unittest.TestCase):
    BEFORE = r"(buenos d[ií]as|qu[eé] (tengo|me toca)( hoy)?)\W*$"

    def run_listener(self, said):
        calls, heard = {"command": [], "idle": []}, []

        def transcribe(pcm):
            heard.append(pcm)
            return said

        listener = escucha.Listener(lambda f: None, calls["command"].append, calls["idle"].append,
                                   transcribe=transcribe, before_wake=self.BEFORE)
        run_loop(listener, [b"P" * microfono.CHUNK] * 10 + [b"J" * microfono.CHUNK] + [QUIET] * 30)
        return calls, heard

    def test_greeting_before_the_wake_word_is_the_order(self):
        calls, heard = self.run_listener("Buenos días, Jarvis.")
        self.assertEqual(calls["command"], [["Buenos días"]])
        self.assertTrue(any(pcm.startswith(b"P") for pcm in heard))  # Parakeet got what was said before "Jarvis"

    def test_question_before_the_wake_word(self):
        calls, _ = self.run_listener("¿Qué tengo hoy, Yarvis?")
        self.assertEqual(calls["command"], [["¿Qué tengo hoy"]])

    def test_other_talk_ending_in_jarvis_is_not_an_order(self):
        calls, _ = self.run_listener("y entonces se lo dije a Jarvis")
        self.assertEqual(calls["command"], [])


class OrderLoopTest(unittest.TestCase):
    def run_listener(self, chunks, said="Jarvis, abre el navegador y busca dune tres"):
        calls = {"wake": [], "command": [], "idle": []}
        listener = escucha.Listener(calls["wake"].append, calls["command"].append, calls["idle"].append,
                                   transcribe=lambda pcm: said)
        detector = FakeDetector()
        run_loop(listener, chunks, detector)
        return calls, detector

    def test_the_order_ends_at_a_long_enough_silence(self):
        calls, detector = self.run_listener([b"J" * microfono.CHUNK] + [LOUD] * 5 + [QUIET] * 10)
        self.assertEqual(calls["wake"], [False])
        self.assertEqual(calls["command"], [["abre el navegador y busca dune tres"]])
        self.assertGreaterEqual(detector.resets, 2)  # on the wake word, and when the order ends

    def test_a_breath_in_the_middle_does_not_end_it(self):
        # The pause is shorter than ORDER_PAUSE_CHUNKS: "abre el navegador, ... y busca Dune 3" is one order.
        heard = []
        listener = escucha.Listener(lambda f: None, lambda t: None, lambda f: None,
                                   transcribe=lambda pcm: heard.append(pcm) or "Jarvis, x")
        chunks = [b"J" * microfono.CHUNK] + [LOUD] * 3 + [QUIET] * 4 + [LOUD] * 3 + [QUIET] * 10
        run_loop(listener, chunks)
        self.assertGreaterEqual(len(heard[-1]), microfono.CHUNK * 10)  # both stretches in what was transcribed

    def test_silence_after_the_wake_word_waits_for_the_order(self):
        calls, _ = self.run_listener([b"J" * microfono.CHUNK] + [QUIET] * 20)
        self.assertEqual((calls["command"], calls["idle"]), ([], []))


class WhisperFilterTest(unittest.TestCase):
    def seg(self, text, no_speech=0.1, logprob=-0.3, ratio=1.2):
        return types.SimpleNamespace(text=text, no_speech_prob=no_speech, avg_logprob=logprob, compression_ratio=ratio)

    def test_real_orders_pass(self):
        self.assertTrue(transcripcion.is_speech(self.seg(" sube el volumen")))
        # Unsure but speech-like: still kept, the brain copes with ASR slips.
        self.assertTrue(transcripcion.is_speech(self.seg("pon la musica", no_speech=0.7, logprob=-0.5)))

    def test_noise_and_subtitle_hallucinations_are_dropped(self):
        self.assertFalse(transcripcion.is_speech(self.seg("Gracias.", no_speech=0.8, logprob=-1.3)))
        self.assertFalse(transcripcion.is_speech(self.seg("Subtítulos realizados por la comunidad de Amara.org")))
        self.assertFalse(transcripcion.is_speech(self.seg("sí sí sí sí sí sí sí sí sí sí", ratio=3.1)))


class DetectorRetryTest(unittest.TestCase):
    def test_a_detector_that_failed_to_load_is_tried_again(self):
        tries, loaded = [], threading.Event()

        def make():
            tries.append(1)
            if len(tries) < 2:
                raise OSError("sin internet")
            loaded.set()
            return FakeDetector()

        with mock.patch.object(escucha, "DETECTOR_RETRY", 0.01, create=True):
            escucha.Listener(lambda f: None, lambda t: None, lambda f: None, enabled=lambda: False, detector=make)
            self.assertTrue(loaded.wait(2))


class OtherMicrophoneTest(unittest.TestCase):
    """The microphone was picked only when opening one. With the good one plugged in later, he went on listening to a
    headset that was off."""

    HEADSET, FIFINE = "Microphone (2- HyperX Cloud Sti", "Microphone (fifine Microphone)"

    def listen(self, before, after, wanted=lambda: None):
        """Someone who only the fifine hears calls him, with the microphones going from `before` to `after` once he
        listens. Returns the microphones he opened and whether he heard it."""
        now, opened, read, woke, done = [before], [], [], threading.Event(), threading.Event()

        class Mic:
            def __init__(self, index, buffers):
                self.name = now[0][index]
                opened.append(self.name)

            def read(self):
                now[0] = after
                read.append(1)
                if len(read) == 200:
                    done.set()
                return (b"J" if self.name == OtherMicrophoneTest.FIFINE else b"\0") * microfono.CHUNK

            def close(self):
                pass

        with mock.patch.object(microfono, "Microphone", Mic), \
                mock.patch.object(microfono, "microphones", lambda: list(enumerate(now[0]))):
            listener = escucha.Listener(lambda followup: woke.set(), lambda t: None, lambda f: None, mic=wanted,
                                        enabled=lambda: not done.is_set(), detector=FakeDetector)
            self.assertTrue(done.wait(5))
            while listener.status != "apagado":
                time.sleep(0.01)
        return opened, woke.is_set()

    def test_a_better_one_plugged_in_later_is_used(self):
        self.assertEqual(self.listen([self.HEADSET], [self.FIFINE, self.HEADSET]), ([self.HEADSET, self.FIFINE], True))

    def test_another_one_chosen_in_the_settings_is_used(self):
        both, chosen = [self.FIFINE, self.HEADSET], iter(["hyperx"])
        self.assertEqual(self.listen(both, both, wanted=lambda: next(chosen, "fifine")),
                         ([self.HEADSET, self.FIFINE], True))

    def test_the_one_in_use_stays_when_others_come(self):
        with mock.patch.object(FakeDetector, "heard", lambda self, pcm: False):
            self.assertEqual(self.listen([self.FIFINE], [self.HEADSET, self.FIFINE]), ([self.FIFINE], False))

    def test_neither_a_call_nor_its_order_is_cut(self):
        """The call is understood at the second look, with the first check for another microphone in between."""
        got = []
        listener = escucha.Listener(
            lambda f: None, got.append, lambda f: None, detector=FakeDetector, enabled=lambda: False,
            transcribe=lambda pcm: "Jarvis, abre Steam" if len(pcm) > 10 * microfono.CHUNK else "")
        chunks = [QUIET] * (escucha.MIC_CHECK_CHUNKS - 2) + [b"J" * microfono.CHUNK] + [LOUD] * 40 + [QUIET] * 10
        reads = iter(range(len(chunks)))
        listener.enabled = lambda: next(reads, None) is not None
        with mock.patch.object(microfono, "microphones", lambda: [(0, self.FIFINE), (1, self.HEADSET)]):
            listener._loop(FakeDetector(), FakeMic(chunks), self.HEADSET)
        self.assertEqual(got, [["abre Steam"]])


class BundledModelTest(unittest.TestCase):
    def test_a_missing_custom_model_downloads_by_name_not_by_path(self):
        asked = []

        def model(**args):
            raise ValueError("no está")

        fake = types.ModuleType("openwakeword")
        fake.utils = types.SimpleNamespace(download_models=asked.extend)
        fake.model = types.SimpleNamespace(Model=model)
        with mock.patch.dict(sys.modules, {"openwakeword": fake, "openwakeword.model": fake.model}):
            with self.assertRaises(ValueError):
                escucha.WakeDetector("no/existe/oye.onnx")
        self.assertEqual(asked, ["hey_jarvis"])


if __name__ == "__main__":
    unittest.main()



class FakeVad:
    """Speech is whatever chunk says VOICE."""

    def has_speech(self, pcm, frames=6):
        return b"VOICE" in pcm


class BargeTest(unittest.TestCase):
    """Talking over Jarvis (with a headset, so he can't hear himself) cuts him off without the wake word."""

    def run_listener(self, chunks, speaking=True, followup=True):
        events = {"barge": 0, "wake": []}
        listener = escucha.Listener(events["wake"].append, lambda t: None, lambda f: None, vad=FakeVad(),
                                   speaking=lambda: speaking, on_barge=lambda: events.__setitem__("barge", events["barge"] + 1))
        if followup:
            listener.listen_now(delay=60, timeout=6, followup=True)  # the reply still has a minute to go
        run_loop(listener, chunks)
        return events, listener

    def test_sustained_voice_cuts_and_listens_with_what_was_said(self):
        events, listener = self.run_listener([b"\0\0", b"VOICE1", b"VOICE2", b"VOICE3", b"VOICE4", b"VOICE5"])
        self.assertEqual(events["barge"], 1)
        self.assertEqual(events["wake"], [True])  # the follow-up turn opened now, not when the reply would end
        self.assertIn(b"VOICE1VOICE2VOICE3VOICE4", b"".join(listener.audio))  # the start of what was said is not lost

    def test_a_short_sound_does_not_cut(self):
        events, _ = self.run_listener([b"VOICE1", b"VOICE2", b"\0\0", b"VOICE3", b"\0\0"])
        self.assertEqual(events["barge"], 0)

    def test_only_while_jarvis_speaks(self):
        events, _ = self.run_listener([b"VOICE%d" % i for i in range(6)], speaking=False)
        self.assertEqual(events["barge"], 0)

    def test_without_a_conversation_it_only_cuts(self):
        events, listener = self.run_listener([b"VOICE%d" % i for i in range(6)], followup=False)
        self.assertEqual(events["barge"], 1)
        self.assertEqual(events["wake"], [])


class SileroCheckTest(unittest.TestCase):
    """A wake-word hit followed by noise and no words is a false alarm: dropped without a "didn't understand" beep."""

    def finish(self, speech):
        calls = {"command": [], "idle": [], "reject": []}

        class Vad:
            def has_speech(self, pcm, frames=6):
                return speech

        listener = escucha.Listener(lambda f: None, calls["command"].append, calls["idle"].append,
                                   transcribe=lambda pcm: "", vad=Vad(), on_reject=calls["reject"].append)
        listener.audio, listener.via_wake = [b"ORDER"], True
        listener._finish()
        return calls

    def test_noise_is_dropped_silently(self):
        calls = self.finish(False)
        self.assertEqual((calls["command"], calls["idle"]), ([], [True]))
        self.assertEqual(len(calls["reject"]), 1)

    def test_a_voice_nobody_understood_is_not_silent(self):
        calls = self.finish(True)
        self.assertEqual((calls["command"], calls["idle"], calls["reject"]), ([], [False], []))


SPEAK = """Add-Type -AssemblyName System.Speech
$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, 'Sixteen', 'Mono')
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.SetOutputToWaveFile($env:VOZ, $f)
$s.Speak('Pon música y sube el volumen al cuarenta por ciento')
$s.Dispose()"""


def spoken_order():
    """An order said by the Windows voice, so no recording of anyone is needed. None where it cannot speak."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "voz.wav")
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command", SPEAK], env=dict(os.environ, VOZ=path),
                           check=True, capture_output=True, timeout=60)
            with wave.open(path) as w:
                return w.readframes(w.getnframes())
        except (OSError, subprocess.SubprocessError, wave.Error, EOFError):
            return None


class RealVadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import numpy
        cls.vad = transcripcion.Vad()
        rng = numpy.random.default_rng(0)
        cls.noise = (rng.normal(0, 3000, microfono.RATE * 2)).astype("<i2").tobytes()
        t = numpy.arange(microfono.RATE * 2) / microfono.RATE
        cls.tones = (8000 * numpy.sin(2 * numpy.pi * 440 * t) * (numpy.sin(2 * numpy.pi * 2 * t) > 0)).astype("<i2").tobytes()

    def test_a_spoken_order_is_speech(self):
        voice = spoken_order()
        if voice is None:
            self.skipTest("Windows no puede sintetizar voz aquí")
        self.assertTrue(self.vad.has_speech(voice))

    def test_noise_silence_and_beeps_are_not(self):
        for name, pcm in (("ruido", self.noise), ("silencio", b"\0\0" * microfono.RATE), ("pitidos", self.tones)):
            with self.subTest(name):
                self.assertFalse(self.vad.has_speech(pcm))


def tone(db, chunks=1):
    import numpy
    amp = 10 ** (db / 20) * 32767 * 2 ** 0.5
    t = numpy.arange(microfono.CHUNK // 2 * chunks) / microfono.RATE
    return (amp * numpy.sin(2 * numpy.pi * 220 * t)).astype("<i2").tobytes()


class EarlyTest(unittest.TestCase):
    """The transcription starts in the pause at the end of the order instead of after the listener closes it."""

    def setUp(self):
        self.calls = []

    def transcribe(self, pcm):
        self.calls.append(len(pcm))
        return "pon música"

    def feed(self, early, *chunks):
        audio = b""
        for chunk in chunks:
            for i in range(0, len(chunk), microfono.CHUNK):
                audio += chunk[i:i + microfono.CHUNK]
                early.feed(chunk[i:i + microfono.CHUNK], lambda: audio)
        return audio

    def test_a_pause_after_speaking_starts_whisper_and_its_text_is_used(self):
        early = transcripcion.Early(self.transcribe, room_db=-70)
        audio = self.feed(early, tone(-20, 10), tone(-80, 10))
        self.assertEqual(early.take(), "pon música")
        self.assertEqual(len(self.calls), 1)
        self.assertLess(self.calls[0], len(audio))

    def test_talking_again_drops_it(self):
        early = transcripcion.Early(self.transcribe, room_db=-70)
        self.feed(early, tone(-20, 10), tone(-80, 4), tone(-40, 2), tone(-80, 1))
        self.assertIsNone(early.take())

    def test_a_soft_last_word_also_drops_it(self):
        early = transcripcion.Early(self.transcribe, room_db=-70)
        self.feed(early, tone(-20, 10), tone(-80, 4), tone(-58, 3))
        self.assertIsNone(early.take())

    def test_nothing_said_starts_nothing(self):
        early = transcripcion.Early(self.transcribe, room_db=-70)
        self.feed(early, tone(-80, 20))
        self.assertIsNone(early.take())
        self.assertEqual(self.calls, [])

    def test_a_fan_in_the_room_is_quiet(self):
        early = transcripcion.Early(self.transcribe, room_db=-42)
        self.feed(early, tone(-15, 10), tone(-42, 10))
        self.assertEqual(early.take(), "pon música")

