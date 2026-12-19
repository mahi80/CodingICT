"""Cut one take into scenes, burn each caption in, lay the narration under it. One encoded file per part of a scene,
all with the same settings, joined without re-encoding; the sound is added without touching the picture.

A scene may have several parts in marks.json (the recorder leaves waits out, see record7.py): they are joined under
one caption and one narration line. A take that ran slower than it was paced is sped up, never by more than FASTEST,
and never so much that the scene ends before its narration.

The film ends on a still, closing_card.png (drawn by card7.py), held under the "close" line: where the product stands.

A part is encoded again only when its cut, speed or caption changed since the last run in the same folder, so a
changed line or caption costs its own scene and not the whole film.

    python3 scripts/walkthrough/assemble7.py /tmp/film7/in /tmp/film7/voice IN /tmp/film7/walkthrough.mp4
"""
import glob
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

D, VOICE, MARKET, OUT = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
marks = json.load(open(f"{D}/marks.json"))
voice = json.load(open(f"{VOICE}/durations.json"))
raw = glob.glob(f"{D}/raw/*.webm")[0]
CAPTIONS = {
    "cases_in": "India, on synthetic data: every document filed with the right patient.",
    "bill": "Bill and policy: every deduction shows how it was worked out.",
    "india": "Cashless claims: IRDAI time limits, eligibility, payment.",
    "connect_in": "Your systems: the hospital's system sends a note with its own key.",
    "deliver_in": "A coder approves, and the claim goes to your billing system, signed.",
    "build_us": "United States, on synthetic data: build a flow and test it on the canvas.",
    "run": "Run notes: every code points to the words that support it.",
    "us": "US claims: the 837P, the payer's answers, denials and appeals.",
    "connect_us": "Your systems: the practice's EHR sends a note with its own key.",
    "deliver_us": "A coder approves, and the claim goes to your billing system, signed.",
    "checks": "Checks: a blind QA sample, and auto-coded claims checked again.",
    "smart1": "Three design choices.  1  Every code shows why it was chosen.",
    "smart2": "2  When the machine is unsure, a person decides.",
    "smart3": "3  The rules are yours to change.",
    "close": "CodingICT, as it stands on 19 December 2026.",
}
FASTEST = 1.75            # the take runs slower than it is paced, with the camera on; never faster than this
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
CARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "closing_card.png")
ENCODE = ["-c:v", "libx264", "-crf", "28", "-preset", "slow", "-tune", "animation", "-pix_fmt", "yuv420p",
          "-video_track_timescale", "15360"]      # the same for every part, or they cannot be joined without re-encoding
os.makedirs(f"{D}/scenes", exist_ok=True)


def bar(i: int) -> str:
    """The caption bar under the picture, with scene i's caption."""
    return (f"pad=1280:800:0:0:color=0x13262a,drawtext=fontfile={FONT}:textfile={D}/scenes/c{i}.txt:fontsize=25:"
            f"fontcolor=white:x=(w-text_w)/2:y=720+(80-text_h)/2")


def encode(out: str, before: list[str], vf: str, after: list[str], made_from: list) -> float:
    """Make one part, unless the same part was made before in this folder: same command, and the same caption and
    picture it was `made_from`. Returns its length in seconds."""
    args = ["ffmpeg", "-v", "error", "-y", *before, "-vf", vf, "-an", *after, *ENCODE]
    key = json.dumps([args, made_from])
    made = Path(out + ".key")
    if not (os.path.exists(out) and made.exists() and made.read_text() == key):
        subprocess.run([*args, out + ".tmp.mp4"], check=True)
        os.replace(out + ".tmp.mp4", out)
        made.write_text(key)
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", out],
                                capture_output=True, text=True).stdout)


TAKE = [os.path.getsize(raw), int(os.path.getmtime(raw))]      # a new take is a new picture, whatever its name
scenes = []                                    # [name, [(start, end), ...]] in the order filmed
for name, a, b in marks:
    if scenes and scenes[-1][0] == name:
        scenes[-1][1].append((a, b))
    else:
        scenes.append([name, [(a, b)]])

plan, files, at = [], [], 0.0
for i, (name, parts) in enumerate(scenes):
    took = sum(b - a for a, b in parts)
    length = max(voice[name] + 1.0, took / FASTEST)
    speed = took / length
    open(f"{D}/scenes/c{i}.txt", "w").write(CAPTIONS[name])
    real = 0.0
    for j, (a, b) in enumerate(parts):
        vf = f"setpts=PTS/{speed:.4f},fps=30," + bar(i) + (",fade=t=in:st=0:d=0.2" if i and j == 0 else "")
        out = f"{D}/scenes/s{i:02d}-{name}-{j}.mp4"
        real += encode(out, ["-ss", f"{a:.2f}", "-to", f"{b:.2f}", "-i", raw], vf, ["-t", f"{(b - a) / speed:.3f}"],
                       [CAPTIONS[name], TAKE])
        files.append(out)
    plan.append({"scene": name, "parts": len(parts), "starts": round(at, 3), "length": round(real, 3), "speed": round(speed, 2),
                 "voice": voice[name]})
    at += real

# The closing card: a still held for its line and a breath, under the same bar, encoded like every other part.
i = len(scenes)
hold = voice["close"] + 1.9
Path(f"{D}/scenes/c{i}.txt").write_text(CAPTIONS["close"])
out = f"{D}/scenes/s{i:02d}-close-0.mp4"
vf = (f"format=yuv420p,loop=-1:1,trim=duration={hold:.3f}," + bar(i) +
      f",fade=t=in:st=0:d=0.2,fade=t=out:st={hold - 0.6:.3f}:d=0.6")
real = encode(out, ["-framerate", "30", "-i", CARD], vf, [], [CAPTIONS["close"], hashlib.sha256(Path(CARD).read_bytes()).hexdigest()])
files.append(out)
plan.append({"scene": "close", "parts": 1, "starts": round(at, 3), "length": round(real, 3), "speed": 1.0, "voice": voice["close"]})
at += real
json.dump(plan, open(f"{D}/plan.json", "w"), indent=1)
open(f"{D}/scenes/list.txt", "w").write("".join(f"file '{f}'\n" for f in files))
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", f"{D}/scenes/list.txt", "-c", "copy",
                f"{D}/silent.tmp.mp4"], check=True)
os.replace(f"{D}/silent.tmp.mp4", f"{D}/silent.mp4")
total = at
inputs, mix = [], []
for i, p in enumerate(plan):
    inputs += ["-i", f"{VOICE}/{p['scene']}.wav"]
    ms = int((p["starts"] + 0.45) * 1000)
    mix.append(f"[{i + 1}:a]adelay={ms}|{ms}[a{i}]")
graph = ";".join(mix) + ";" + "".join(f"[a{i}]" for i in range(len(plan))) + \
    f"amix=inputs={len(plan)}:normalize=0,loudnorm=I=-16:TP=-1.5,apad=whole_dur={total:.3f}[aout]"
tmp = OUT + ".tmp.mp4"
subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", f"{D}/silent.mp4", *inputs, "-filter_complex", graph, "-map", "0:v",
                "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-ac", "1", "-ar", "48000", "-b:a", "64k", "-movflags", "+faststart",
                "-shortest", tmp], check=True)
os.replace(tmp, OUT)
for p in plan:
    late = p["voice"] + 0.45 > p["length"]
    print(f"{p['scene']:11} starts {p['starts']:6.1f}  length {p['length']:5.1f}  parts {p['parts']}  speed x{p['speed']:.2f}  "
          f"voice {p['voice']:5.1f}" + ("   <-- narration runs past the scene" if late else ""))
print(MARKET, "total", round(total, 1), "s |", round(os.path.getsize(OUT) / 1e6, 2), "MB ->", OUT)
