"use client";

import { useEffect, useRef, useState } from "react";

// Starts playing on its own (browsers only allow that muted, so captions are on),
// with one click to restart it from the beginning with the narration.
export default function IntroVideo() {
  const ref = useRef<HTMLVideoElement>(null);
  const [muted, setMuted] = useState(true);

  useEffect(() => {
    const v = ref.current;
    if (!v) return;
    const sync = () => setMuted(v.muted || v.volume === 0);
    v.addEventListener("volumechange", sync);
    v.play().catch(() => {}); // autoplay can still be blocked (e.g. data saver); controls remain
    return () => v.removeEventListener("volumechange", sync);
  }, []);

  function withSound() {
    const v = ref.current;
    if (!v) return;
    v.muted = false;
    v.volume = 1;
    v.currentTime = 0;
    v.play().catch(() => {});
  }

  return (
    <div className="intro-video">
      <video ref={ref} controls autoPlay muted playsInline preload="auto" poster="/intro-poster.jpg">
        <source src="/intro.mp4" type="video/mp4" />
        <track kind="captions" src="/intro.vtt" srcLang="en" label="English" default />
      </video>
      {muted && (
        <button className="primary sound" onClick={withSound}>▶ Play with sound</button>
      )}
    </div>
  );
}
