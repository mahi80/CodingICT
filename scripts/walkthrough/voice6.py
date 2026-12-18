"""Voice-over for the walkthrough (see record6.py): one WAV per scene from the narration lines, and the length of
each. Needs kokoro-onnx and its model files (kokoro.onnx, voices.bin) under /tmp/tts. Works in /tmp/film6: copy
narration6.json there as lines.json first. A line already spoken with the same words is not spoken again."""
import json
import os
import wave

import numpy as np
from kokoro_onnx import Kokoro

LINES = json.load(open("/tmp/film6/lines.json"))
k = Kokoro("/tmp/tts/kokoro.onnx", "/tmp/tts/voices.bin")
DONE = json.load(open("/tmp/film6/lines.done.json")) if os.path.exists("/tmp/film6/lines.done.json") else {}
out = json.load(open("/tmp/film6/voice/durations.json")) if os.path.exists("/tmp/film6/voice/durations.json") else {}
out = {k: v for k, v in out.items() if k in LINES}
for name, text in LINES.items():
    if DONE.get(name) == text and name in out and os.path.exists(f"/tmp/film6/voice/{name}.wav"):
        continue                                     # this line was already spoken with exactly these words
    a, sr = k.create(text, voice="af_heart", speed=1.05, lang="en-us")
    w = wave.open(f"/tmp/film6/voice/{name}.wav.partial", "wb")
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
    w.writeframes((np.clip(a, -1, 1) * 32767).astype("<i2").tobytes()); w.close()
    os.replace(f"/tmp/film6/voice/{name}.wav.partial", f"/tmp/film6/voice/{name}.wav")
    out[name] = round(len(a) / sr, 2)
json.dump(out, open("/tmp/film6/voice/durations.json", "w"))
json.dump(LINES, open("/tmp/film6/lines.done.json", "w"))
print(out, "total", round(sum(out.values()), 1))
