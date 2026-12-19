"""Voice-over for the walkthroughs (see record7.py): one WAV per narration line, and the length of each. Needs
kokoro-onnx and its model files (kokoro.onnx, voices.bin) under /tmp/tts. Works in a folder that holds lines.json (a
copy of narration7.json) and voice/. A line already spoken with the same words is not spoken again.

    mkdir -p /tmp/film7/voice && cp scripts/walkthrough/narration7.json /tmp/film7/lines.json
    python3 scripts/walkthrough/voice7.py /tmp/film7
"""
import json, os, sys, wave
import numpy as np
from kokoro_onnx import Kokoro
D = sys.argv[1] if len(sys.argv) > 1 else "/tmp/film7"
LINES = json.load(open(f"{D}/lines.json"))
k = Kokoro("/tmp/tts/kokoro.onnx", "/tmp/tts/voices.bin")
DONE = json.load(open(f"{D}/lines.done.json")) if os.path.exists(f"{D}/lines.done.json") else {}
out = json.load(open(f"{D}/voice/durations.json")) if os.path.exists(f"{D}/voice/durations.json") else {}
out = {n: v for n, v in out.items() if n in LINES}
for name, text in LINES.items():
    if DONE.get(name) == text and name in out and os.path.exists(f"{D}/voice/{name}.wav"):
        continue
    a, sr = k.create(text, voice="af_heart", speed=1.05, lang="en-us")
    w = wave.open(f"{D}/voice/{name}.wav.partial", "wb")
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
    w.writeframes((np.clip(a, -1, 1) * 32767).astype("<i2").tobytes()); w.close()
    os.replace(f"{D}/voice/{name}.wav.partial", f"{D}/voice/{name}.wav")
    out[name] = round(len(a) / sr, 2)
json.dump(out, open(f"{D}/voice/durations.json", "w"))
json.dump(LINES, open(f"{D}/lines.done.json", "w"))
IN = ["cases_in", "bill", "india", "connect_in", "deliver_in", "checks", "smart1", "smart2", "smart3", "close"]
US = ["build_us", "run", "us", "connect_us", "deliver_us", "checks", "smart1", "smart2", "smart3", "close"]
print(out)
print("India voice", round(sum(out[n] for n in IN), 1), "s | United States voice", round(sum(out[n] for n in US), 1), "s")
