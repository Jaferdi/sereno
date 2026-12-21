import os
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sys, wave, time, threading
sys.path.insert(0, ROOT)
from sereno.voz import escucha
from sereno.voz import microfono
def load(p):
    w = wave.open(p); return w.readframes(w.getnframes())
sil = b"\0" * (16000 * 2)
cmd = load(ROOT + r"\data\ultima-orden.wav")
wake = load("wake.wav")
# wake word said while the wake word is off must be ignored; then button command; then silence ends the follow-up
pcm = sil + wake + sil * 2 + cmd + sil * 14
class FakeMic:
    def __init__(self, index=None): self.pos = 0
    def read(self, timeout=2):
        time.sleep(0.1)
        if self.pos >= len(pcm): raise OSError("fin")
        d = pcm[self.pos:self.pos + microfono.CHUNK]; self.pos += microfono.CHUNK; return d
    def close(self): pass
microfono.Microphone = FakeMic
microfono.pick_microphone = lambda name=None: (0, "prueba")
WAKE = os.path.join(ROOT, "models", "wake", "oye_jarvis.onnx")
t0 = time.time(); out = []; done = threading.Event()
def stamp(x): out.append("%.1f %s" % (time.time() - t0, x))
def on_cmd(texts):
    stamp("CMD %s" % texts[:2]); l.listen_now(0.5, 3, followup=True)
def on_idle(f):
    stamp("IDLE followup=%s" % f); done.set()
l = escucha.Listener(
    lambda f: stamp("WAKE followup=%s" % f), on_cmd, on_idle, wake_enabled=lambda: False,
    detector=lambda: escucha.WakeDetector(WAKE if os.path.exists(WAKE) else "hey_jarvis", threshold=0.7))
time.sleep(1.0 + len(wake) / 32000.0 + 2.0)  # press the button just before the command starts
stamp("button"); l.listen_now(0, 8)
done.wait(40)
print("\n".join(out)); print(l.status)
