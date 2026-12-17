"use client";

import { useEffect, useRef } from "react";

// End-to-end walkthrough: upload, read, code, flow health, human review, claim, assistant.
// It has no narration, so it autoplays muted with captions on and standard controls.
export default function IntroVideo() {
  const ref = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    ref.current?.play().catch(() => {}); // autoplay can be blocked (e.g. data saver); controls remain
  }, []);

  return (
    <div className="intro-video">
      <video ref={ref} controls autoPlay muted loop playsInline preload="auto" poster="/walkthrough-poster.jpg">
        <source src="/walkthrough.mp4" type="video/mp4" />
        <track kind="captions" src="/walkthrough.vtt" srcLang="en" label="English" default />
      </video>
    </div>
  );
}
