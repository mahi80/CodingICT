"use client";

import { useCallback, useEffect, useRef, useState } from "react";

// End-to-end walkthrough, no captions. The film has no audio track; the optional voice is the
// viewer's own browser speech, cued by the video clock, so it stays in step when seeking or looping.
const CUES: [number, string][] = [
  [0.8, "Bring in any document: PDF, scan, Word, text, or a CSV of notes. A traffic light shows how far to trust the reading."],
  [7.5, "The note is read and the supporting words are marked, so every finding points back to its evidence."],
  [14.5, "Coding guidelines turn the findings into final codes and the visit level."],
  [22.5, "Each step of the flow shows its health. Green passed, amber needs a look, and a red step would stop and say why."],
  [32.5, "When it is unsure, a person decides. The decision is recorded with their name and feeds learning."],
  [40.5, "Payer and date-of-service rules run before billing, and any past decision can be replayed."],
  [47.5, "Nuclei answers from live data and asks before it changes anything."],
  [53.5, "CodingICT: from any document to a reviewed, clean claim."],
];

function pickVoice(): SpeechSynthesisVoice | undefined {
  const vs = window.speechSynthesis.getVoices().filter((v) => v.lang.toLowerCase().startsWith("en"));
  const score = (v: SpeechSynthesisVoice) =>
    (/natural|neural|online|premium|enhanced/i.test(v.name) ? 4 : 0) +
    (/en-(in|gb|us)/i.test(v.lang) ? 1 : 0) +
    (v.localService ? 0 : 1);
  return vs.sort((a, b) => score(b) - score(a))[0];
}

export default function IntroVideo() {
  const ref = useRef<HTMLVideoElement>(null);
  const cue = useRef(-1);
  const [can, setCan] = useState(false);
  const [voice, setVoice] = useState(false);
  const voiceOn = useRef(false);

  const stop = useCallback(() => {
    cue.current = -1;
    if (typeof window !== "undefined" && "speechSynthesis" in window) window.speechSynthesis.cancel();
  }, []);

  useEffect(() => {
    ref.current?.play().catch(() => {}); // autoplay can be blocked (e.g. data saver); controls remain
    setCan("speechSynthesis" in window);
    return stop;
  }, [stop]);

  useEffect(() => {
    voiceOn.current = voice;
    if (!voice) stop();
  }, [voice, stop]);

  function onTime() {
    const v = ref.current;
    if (!v || !voiceOn.current || v.paused) return;
    let idx = -1;
    CUES.forEach(([t], n) => { if (v.currentTime >= t) idx = n; });
    if (idx === cue.current) return;
    window.speechSynthesis.cancel();
    cue.current = idx;
    if (idx < 0) return;
    const u = new SpeechSynthesisUtterance(CUES[idx][1]);
    const vc = pickVoice();
    if (vc) { u.voice = vc; u.lang = vc.lang; }
    u.rate = 1.02;
    window.speechSynthesis.speak(u);
  }

  return (
    <div className="intro-video">
      <video
        ref={ref} controls autoPlay muted loop playsInline preload="auto" poster="/walkthrough-poster.jpg"
        onTimeUpdate={onTime} onPause={stop} onSeeking={stop} onEnded={stop}
      >
        <source src="/walkthrough.mp4" type="video/mp4" />
      </video>
      {can && (
        <button type="button" className="voice" aria-pressed={voice} onClick={() => setVoice((x) => !x)}>
          {voice ? "Voice on" : "Play with voice"}
        </button>
      )}
    </div>
  );
}
