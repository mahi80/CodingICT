"use client";

import { useCallback, useEffect, useRef, useState } from "react";

// End-to-end walkthrough filmed from the real app (scripts/walkthrough/record.py), no captions. The film has no audio track; the optional voice is the
// viewer's own browser speech, cued by the video clock, so it stays in step when seeking or looping.
const CUES: [number, string][] = [
  [1.9, "Drop in a scan, a PDF or a CSV of notes. It reads the document, and a traffic light says how far to trust the reading."],
  [12.2, "Pick a note and run the flow. You get the codes with a confidence for each, the visit level, and the exact words in the note that support every code. The path shows each step it took."],
  [29.6, "In the flow builder, a test run lights up every step. Green means working, amber needs a person, red means broken. Coders can change a flow without writing code."],
  [51.0, "Anything the system is unsure about waits here. A coder approves or corrects the codes, and every decision is recorded and feeds learning."],
  [61.4, "Nuclei, the built-in assistant, looks up codes and answers from live data, and asks before it changes anything."],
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
