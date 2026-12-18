"""Cut the take into scenes, burn each caption in, lay the narration under it. One encoded file per scene, all with the
same settings, joined without re-encoding; the sound is added without touching the picture."""
import glob
import json
import os
import subprocess
import sys

D = sys.argv[1] if len(sys.argv) > 1 else "/tmp/film6"     # holds raw/*.webm, marks.json and voice/ from the earlier steps
marks = json.load(open(f"{D}/marks.json"))
voice = json.load(open(f"{D}/voice/durations.json"))
raw = glob.glob(f"{D}/raw/*.webm")[0]
CAPTIONS = {
    "build": "1  Build a flow: your coding policy. Test it on the canvas.",
    "run": "2  Run notes: every code points to the words that support it.",
    "review": "3  Review: a coder decides whenever the system is unsure.",
    "cases": "Cases: every document filed with the right patient.",
    "bill": "Bill and policy: every deduction shows how it was worked out.",
    "india": "Cashless claims: IRDAI time limits, eligibility, payment.",
    "checks": "Checks: a blind QA sample, and auto-coded claims checked again.",
    "improve": "4-5  Measure and improve. Synthetic data. Changes need a second person.",
}
FASTEST = 1.75            # the take ran slower than it was paced, with the camera on; never faster than this
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
os.makedirs(f"{D}/scenes", exist_ok=True)
plan, at = [], 0.0
for i, (name, a, b) in enumerate(marks):
    length = max(voice[name] + 1.0, (b - a) / FASTEST)
    speed = (b - a) / length
    open(f"{D}/scenes/c{i}.txt", "w").write(CAPTIONS[name])
    vf = (f"setpts=PTS/{speed:.4f},fps=30,pad=1280:800:0:0:color=0x13262a,"
          f"drawtext=fontfile={FONT}:textfile={D}/scenes/c{i}.txt:fontsize=25:fontcolor=white:x=(w-text_w)/2:y=720+(80-text_h)/2"
          + (",fade=t=in:st=0:d=0.2" if i else ""))
    out = f"{D}/scenes/s{i}-{name}.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{a:.2f}", "-to", f"{b:.2f}", "-i", raw, "-vf", vf, "-an",
                    "-t", f"{length:.3f}", "-c:v", "libx264", "-crf", "28", "-preset", "slow", "-tune", "animation", "-pix_fmt", "yuv420p",
                    "-video_track_timescale", "15360", out + ".tmp.mp4"], check=True)
    os.replace(out + ".tmp.mp4", out)
    real = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", out],
                                capture_output=True, text=True).stdout)
    plan.append({"scene": name, "file": out, "starts": round(at, 3), "length": round(real, 3), "speed": round(speed, 2),
                 "voice": voice[name]})
    at += real
json.dump(plan, open(f"{D}/plan.json", "w"), indent=1)
open(f"{D}/scenes/list.txt", "w").write("".join(f"file '{p['file']}'\n" for p in plan))
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", f"{D}/scenes/list.txt", "-c", "copy",
                f"{D}/silent.tmp.mp4"], check=True)
os.replace(f"{D}/silent.tmp.mp4", f"{D}/silent.mp4")
total = at
inputs, parts = [], []
for i, p in enumerate(plan):
    inputs += ["-i", f"{D}/voice/{p['scene']}.wav"]
    ms = int((p["starts"] + 0.45) * 1000)
    parts.append(f"[{i + 1}:a]adelay={ms}|{ms}[a{i}]")
mix = ";".join(parts) + ";" + "".join(f"[a{i}]" for i in range(len(plan))) + \
    f"amix=inputs={len(plan)}:normalize=0,loudnorm=I=-16:TP=-1.5,apad=whole_dur={total:.3f}[aout]"
subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", f"{D}/silent.mp4", *inputs, "-filter_complex", mix, "-map", "0:v",
                "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-ac", "1", "-ar", "48000", "-b:a", "64k", "-movflags", "+faststart", "-shortest",
                f"{D}/walkthrough.tmp.mp4"], check=True)
os.replace(f"{D}/walkthrough.tmp.mp4", f"{D}/walkthrough.mp4")
for p in plan:
    print(f"{p['scene']:8} starts {p['starts']:6.1f}  length {p['length']:5.1f}  speed x{p['speed']:.2f}  voice {p['voice']:5.1f}")
print("total", round(total, 1), "s |", round(os.path.getsize(f"{D}/walkthrough.mp4") / 1e6, 2), "MB")
