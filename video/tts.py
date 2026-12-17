"""Narrate video/script.json with a text-to-speech model on OpenRouter (openai/gpt-audio).

    OPENROUTER_API_KEY=... python video/tts.py --out build/

Each line is checked against the returned transcript and retried if the model ad-libs.
"""
import argparse
import base64
import json
import os
import re
import urllib.request
import wave
from pathlib import Path

HERE = Path(__file__).parent
SYSTEM = ("You are a text-to-speech engine for a product video. Speak the text inside <read> tags exactly, "
          "word for word, in a warm, confident, unhurried narrator voice. Say nothing else: no greeting, "
          "no acknowledgement, no extra words. Pronounce 'ICD-10' as 'I C D ten', 'E/M' as 'E and M', "
          "'AutoML' as 'auto M L', 'LLM' as 'L L M', 'CodingICT' as 'Coding I C T', 'LangGraph' as 'Lang Graph'.")


def norm(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", s.lower().replace("i c d", "icd").replace("e and m", "e m"))


def speak(text: str, voice: str) -> tuple[bytes, str]:
    body = {"model": "openai/gpt-audio", "modalities": ["text", "audio"], "stream": True,
            "audio": {"voice": voice, "format": "pcm16"}, "temperature": 0.2,
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": f"<read>{text}</read>"}]}
    req = urllib.request.Request("https://openrouter.ai/api/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}",
                                          "Content-Type": "application/json"})
    pcm, transcript = b"", ""
    with urllib.request.urlopen(req, timeout=180) as r:
        for raw in r:
            line = raw.decode().strip()
            if not line.startswith("data: ") or line.endswith("[DONE]"):
                continue
            for ch in json.loads(line[6:]).get("choices", []):
                a = (ch.get("delta") or {}).get("audio") or {}
                pcm += base64.b64decode(a["data"]) if a.get("data") else b""
                transcript += a.get("transcript", "")
    return pcm, transcript


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=HERE / "build")
    ap.add_argument("--voice", default="alloy")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for s in json.loads((HERE / "script.json").read_text()):
        dest = args.out / f"{s['id']}.wav"
        if dest.exists():
            continue
        want = norm(s["text"])
        for attempt in range(4):
            pcm, said = speak(s["text"], args.voice)
            got = norm(said)
            extra = len(got) - len(want)
            overlap = len(set(got) & set(want)) / max(1, len(set(want)))
            secs, expect = len(pcm) / 48000, len(want) / 2.5  # ~150 words per minute
            if abs(extra) <= 3 and overlap > 0.9 and 0.6 * expect < secs < 1.5 * expect:
                break
            print(f"  {s['id']} attempt {attempt + 1}: {secs:.1f}s for ~{expect:.0f}s of text, retrying")
            print(f"  {s['id']} attempt {attempt + 1} drifted: {said!r}")
        with wave.open(str(dest), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(24000), w.writeframes(pcm)
        print(f"{s['id']}: {len(pcm) / 48000:.1f}s  {said}")


if __name__ == "__main__":
    main()
