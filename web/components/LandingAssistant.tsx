"use client";

import { useEffect, useRef, useState } from "react";

// Public product guide for signed-out visitors. It answers from fixed text only: no server calls and
// no patient data. After sign-in, the full Nuclei (live data, code lookup, runs) takes over.
type Msg = { role: "bot" | "user"; text: string };

const FAQ: { keys: RegExp; a: string }[] = [
  { keys: /access|sign.?in|log.?in|approve|approval|account|join/, a: "Sign in with Google or Microsoft. Your first sign-in sends a request to the administrator, and you get in once it is approved." },
  { keys: /private|privacy|phi|hipaa|secure|security|data|real patient/, a: "Demo models are trained on synthetic notes only. Do not paste real patient information into a deployment that is not covered by your compliance program. The LLM can run locally with Ollama, and only approved people can sign in." },
  { keys: /accura|precision|how good|benchmark|optum|beat/, a: "Reported accuracy here is on synthetic data, so it says nothing about real-world accuracy. It depends on your own labeled notes, and the router only auto-codes where it can meet the precision target you set." },
  { keys: /upload|pdf|scan|csv|word|docx|document|image|ocr/, a: "You can bring a PDF, a scan (PNG, JPG, TIFF), a Word file, plain text, or a CSV with one note per row. A traffic light shows how far to trust the reading." },
  { keys: /code|icd|cpt|snomed|e\/m|level|em /, a: "It produces ICD-10-CM diagnosis codes and the E/M visit level, with the sentence behind every code. The full ICD-10-CM set is searchable after sign-in." },
  { keys: /review|human|coder|unsure|safe/, a: "When the system is unsure, conflicting or flagged, the claim waits in a review queue for a coder to approve or correct. Nothing goes to a payer without passing its checks." },
  { keys: /flow|workflow|builder|drag|langgraph|custom/, a: "The flow builder lets you drag, connect and change steps without writing code. A test run lights each step green, amber or red." },
  { keys: /learn|train|model|reinforce|grpo|automl/, a: "Every approval or correction is a reward. A new model goes live only if it beats the current one on held-out data. You can also upload labeled notes as CSV or JSON and train." },
  { keys: /video|demo|show|see it|walkthrough/, a: "The two videos above are screen recordings of the app itself, running on synthetic data: one for India, one for the United States. Press Play with voice under either to hear it narrated." },
  { keys: /nuclei|assistant|chat|bot/, a: "I'm Nuclei. Here I only explain the product. Once you sign in, I can look up codes, summarise the review queue, explain how an encounter was coded and run a note for you, and I ask before I change anything." },
  { keys: /what|do|does|about|explain|^hi|hello|hey/, a: "CodingICT reads a clinical note and produces the claim: ICD-10-CM diagnoses and the E/M level. Every code shows its evidence, and a person decides whenever the system is unsure." },
];
const START = ["What does it do?", "How do I get access?", "Is my data private?", "What can I upload?"];
const HELLO: Msg = { role: "bot", text: "Hi, I'm Nuclei. Ask me anything about CodingICT." };

export default function LandingAssistant() {
  const [open, setOpen] = useState(false);
  const [msgs, setMsgs] = useState<Msg[]>([HELLO]);
  const [text, setText] = useState("");
  const log = useRef<HTMLDivElement>(null);

  useEffect(() => { log.current?.scrollTo({ top: 1e6 }); }, [msgs, open]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); if (e.ctrlKey && e.key === "/") setOpen((o) => !o); };
    addEventListener("keydown", k);
    return () => removeEventListener("keydown", k);
  }, []);

  function send(q: string) {
    const t = q.trim();
    if (!t) return;
    const hit = FAQ.find((f) => f.keys.test(t.toLowerCase()));
    const a = hit?.a ?? "I can explain what CodingICT does, how to get access, privacy, what you can upload, review and the flow builder. Sign in to ask about your own data.";
    setMsgs((m) => [...m, { role: "user", text: t }, { role: "bot", text: a }]);
    setText("");
  }

  if (!open)
    return (
      <button className="asst-fab" onClick={() => setOpen(true)} aria-label="Ask Nuclei about CodingICT (Ctrl+/)">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src="/nuclei.png" alt="" width={30} height={30} style={{ borderRadius: 8 }} />
        Ask
      </button>
    );
  return (
    <section className="asst" aria-label="Nuclei product guide">
      <header>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src="/nuclei.png" alt="" width={26} height={26} style={{ borderRadius: 7 }} />
        <b>Nuclei</b>
        <span className="small muted">Product guide</span>
        <span className="spacer" />
        <button className="icon" onClick={() => setOpen(false)} aria-label="Close">×</button>
      </header>
      <div className="asst-log" ref={log} aria-live="polite">
        {msgs.map((m, i) => (<div key={i} className={`asst-msg ${m.role}`}><div className="bubble">{m.text}</div></div>))}
      </div>
      {msgs.length < 3 && <div className="asst-chips">{START.map((c) => <button key={c} onClick={() => send(c)}>{c}</button>)}</div>}
      <form onSubmit={(e) => { e.preventDefault(); send(text); }}>
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Ask about CodingICT" aria-label="Your question" style={{ flex: 1 }} />
        <button className="primary" type="submit" disabled={!text.trim()}>Send</button>
      </form>
    </section>
  );
}
