"""Assemble the landing-page video from frames (video/frames.js) and narration (video/tts.py).

    node video/frames.js build/frames && python video/tts.py --out build/vo
    python video/build.py --frames build/frames --vo build/vo --out web/public

Writes intro.mp4 (1080p H.264 + AAC), intro.vtt (captions) and intro-poster.jpg.
"""
import argparse
import json
import subprocess
import wave
from pathlib import Path

HERE = Path(__file__).parent
FPS, PAD, FADE = 30, 0.7, 0.35


def dur(wav: Path) -> float:
    with wave.open(str(wav)) as w:
        return w.getnframes() / w.getframerate()


def ts(t: float) -> str:
    h, r = divmod(t, 3600)
    m, s = divmod(r, 60)
    return f"{int(h):02d}:{int(m):02d}:{s:06.3f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", type=Path, required=True)
    ap.add_argument("--vo", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    tmp = args.out / ".video-tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    scenes = json.loads((HERE / "script.json").read_text())
    segs, cues, t = [], ["WEBVTT", ""], 0.0
    for i, s in enumerate(scenes):
        kind, name = s["visual"].split(":")
        img = args.frames / f"{'slide' if kind == 'slide' else 'shot'}_{name}.png"
        wav = args.vo / f"{s['id']}.wav"
        lead = 0.4
        d = dur(wav) + lead + PAD
        n = int(d * FPS)
        zoom = "min(1+0.00035*on,1.06)" if kind == "shot" else "min(1+0.00018*on,1.03)"
        seg = tmp / f"{i:02d}.mp4"
        vf = (f"scale=3840:-2,zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={n}:s=1920x1080:fps={FPS},"
              f"fade=t=in:st=0:d={FADE},fade=t=out:st={d - FADE:.3f}:d={FADE},format=yuv420p")
        af = f"adelay={int(lead * 1000)}:all=1,apad=whole_dur={d:.3f},afade=t=out:st={d - 0.2:.3f}:d=0.2"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-framerate", str(FPS), "-i", str(img),
                        "-i", str(wav), "-filter_complex", f"[0:v]{vf}[v];[1:a]{af},aresample=48000[a]",
                        "-map", "[v]", "-map", "[a]", "-t", f"{d:.3f}", "-c:v", "libx264", "-preset", "medium",
                        "-crf", "26", "-tune", "stillimage", "-c:a", "aac", "-b:a", "128k", "-ac", "1", str(seg)],
                       check=True)
        segs.append(seg)
        # captions: split long lines into sentence-sized cues spread over the narration time
        parts = [p.strip() + "." for p in s["text"].replace("?", "?.").split(". ") if p.strip()]
        parts = [p.replace("?..", "?").replace("..", ".") for p in parts]
        total = sum(len(p) for p in parts)
        c = t + lead
        for p in parts:
            span = dur(wav) * len(p) / total
            cues += [f"{ts(c)} --> {ts(c + span)}", p, ""]
            c += span
        t += d
        print(f"{s['id']}: {d:.1f}s")
    lst = tmp / "list.txt"
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in segs))
    out = args.out / "intro.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c", "copy", "-movflags", "+faststart", str(out)], check=True)
    (args.out / "intro.vtt").write_text("\n".join(cues))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(args.frames / "slide_title.png"),
                    "-vf", "scale=1280:-2", "-q:v", "4", str(args.out / "intro-poster.jpg")], check=True)
    for p in tmp.iterdir():
        p.unlink()
    tmp.rmdir()
    print(f"{out}: {t:.1f}s, {out.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
