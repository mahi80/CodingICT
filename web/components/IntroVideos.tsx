"use client";

import { useEffect, useRef, useState } from "react";

// Two walkthroughs side by side, one per market, each filmed from a production build of the app on synthetic data
// (scripts/walkthrough/README.md), with captions burned in and a voice-over track. Only one plays at a time: the India
// film starts muted so the browser lets it autoplay, unless the visitor's clock is in the Americas; pressing play on
// the other one, or its voice button, hands over.
const FILMS = [
  { id: "in", title: "India", about: "Documents, bill and policy, the cashless desk, your systems connected.",
    src: "/walkthrough.mp4", poster: "/walkthrough-poster.jpg" },
  { id: "us", title: "United States", about: "Coding with evidence, the 837P claim, denials, your systems connected.",
    src: "/walkthrough-us.mp4", poster: "/walkthrough-us-poster.jpg" },
] as const;

export default function IntroVideos() {
  const refs = useRef<(HTMLVideoElement | null)[]>([]);
  const [voice, setVoice] = useState<string | null>(null);

  function only(i: number) {
    refs.current.forEach((v, k) => { if (v && k !== i && !v.paused) v.pause(); });
  }
  useEffect(() => {
    let first = 0;
    try { if (Intl.DateTimeFormat().resolvedOptions().timeZone.startsWith("America/")) first = 1; } catch { /* keep India */ }
    const v = refs.current[first];
    if (first !== 0) refs.current[0]?.pause();
    v?.play().catch(() => {}); // autoplay can be blocked (e.g. data saver); controls remain
  }, []);

  function toggle(i: number) {
    const v = refs.current[i];
    if (!v) return;
    const on = voice !== FILMS[i].id;
    refs.current.forEach((x) => { if (x) x.muted = true; });
    v.muted = !on;
    if (on) { only(i); v.currentTime = 0; v.play().catch(() => {}); }
    setVoice(on ? FILMS[i].id : null);
  }

  return (
    <div className="films">
      {FILMS.map((f, i) => (
        <figure className="intro-video" key={f.id}>
          <figcaption>
            <strong>{f.title}</strong>
            <span>{f.about}</span>
          </figcaption>
          <video ref={(el) => { refs.current[i] = el; }} controls autoPlay={i === 0} muted loop playsInline
                 preload={i === 0 ? "auto" : "metadata"} poster={f.poster} aria-label={`Walkthrough for ${f.title}`}
                 onPlay={() => only(i)}
                 onVolumeChange={(e) => setVoice((cur) => (e.currentTarget.muted ? (cur === f.id ? null : cur) : f.id))}>
            <source src={f.src} type="video/mp4" />
          </video>
          <button type="button" className="voice" aria-pressed={voice === f.id} onClick={() => toggle(i)}>
            {voice === f.id ? "Voice on" : "Play with voice"}
          </button>
        </figure>
      ))}
    </div>
  );
}
