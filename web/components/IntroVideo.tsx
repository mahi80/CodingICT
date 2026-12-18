"use client";

import { useEffect, useRef, useState } from "react";

// Walkthrough filmed from a production build of the app on synthetic data (scripts/walkthrough/record6.py), with
// captions burned in and a voice-over track. It starts muted so the browser lets it autoplay; the button turns the voice on.
export default function IntroVideo() {
  const ref = useRef<HTMLVideoElement>(null);
  const [voice, setVoice] = useState(false);

  useEffect(() => {
    ref.current?.play().catch(() => {}); // autoplay can be blocked (e.g. data saver); controls remain
  }, []);

  function toggle() {
    const v = ref.current;
    if (!v) return;
    const on = !voice;
    v.muted = !on;
    if (on) { v.currentTime = 0; v.play().catch(() => {}); }
    setVoice(on);
  }

  return (
    <div className="intro-video">
      <video ref={ref} controls autoPlay muted loop playsInline preload="auto" poster="/walkthrough-poster.jpg"
             onVolumeChange={(e) => setVoice(!e.currentTarget.muted)}>
        <source src="/walkthrough.mp4" type="video/mp4" />
      </video>
      <button type="button" className="voice" aria-pressed={voice} onClick={toggle}>
        {voice ? "Voice on" : "Play with voice"}
      </button>
    </div>
  );
}
