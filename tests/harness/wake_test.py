import os
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sys, wave, time, threading
sys.path.insert(0, ROOT)
from sereno.voz import escucha
from sereno.voz import microfono
w = wave.open(sys.argv[1]); pcm = w.readframes(w.getnframes())
silence = b"\0" * (16000 * 2 * 3)
pcm = silence + pcm + silence * 4
class FakeMic:
    pos = 0
    def __init__(self, index=None): pass
    def read(self, timeout=2):
        if self.pos >= len(pcm): time.sleep(0.2); raise OSError("fin")
        d = pcm[self.pos:self.pos + microfono.CHUNK]; self.pos += microfono.CHUNK; return d
    def close(self): pass
microfono.Microphone = FakeMic
microfono.pick_microphone = lambda name=None: (0, "prueba")
WAKE = os.path.join(ROOT, "models", "wake", "oye_jarvis.onnx")
out = []
done = threading.Event()
l = escucha.Listener(
    lambda f: out.append("WAKE"), lambda t: (out.append(t), done.set()), lambda f: (out.append("IDLE"), done.set()),
    detector=lambda: escucha.WakeDetector(WAKE if os.path.exists(WAKE) else "hey_jarvis", threshold=0.7))
done.wait(25)
print(out, l.status)
