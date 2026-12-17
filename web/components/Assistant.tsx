"use client";

// Floating assistant. It answers from live data on the server and proposes actions. Navigation
// runs at once; anything that changes data (running a note) waits for a button press here.
import { useEffect, useRef, useState } from "react";
import Avatar from "@/components/Avatar";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api";

type Action = { kind: "go"; label: string; path: string; auto?: boolean } | { kind: "run_note"; label: string; text: string };
type Msg = { role: "user" | "bot"; text: string; actions?: Action[]; done?: boolean };
type Reply = { text: string; actions: Action[]; chips: string[] };

const KEY = "codingict.assistant";
const HELLO: Msg = { role: "bot", text: "Hi, I'm Ira. I can check the review queue, explain how an encounter was coded, run a note you paste, or take you to a screen. What do you need?" };
const START = ["What is waiting for review?", "Summarise today", "List my flows", "How do I upload a scan?"];

export default function Assistant() {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  useEffect(() => { window.dispatchEvent(new CustomEvent("codingict:assistant-open", { detail: open })); }, [open]);
  const [msgs, setMsgs] = useState<Msg[]>([HELLO]);
  const [chips, setChips] = useState<string[]>(START);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    try { const s = sessionStorage.getItem(KEY); if (s) setMsgs(JSON.parse(s)); } catch { /* storage unavailable */ }
  }, []);
  useEffect(() => {
    try { sessionStorage.setItem(KEY, JSON.stringify(msgs.slice(-40))); } catch { /* storage unavailable */ }
    end.current?.scrollIntoView({ block: "end" });
  }, [msgs, open]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
      if ((e.ctrlKey || e.metaKey) && e.key === "/") { e.preventDefault(); setOpen((o) => !o); }
    };
    window.addEventListener("keydown", k);
    const toggle = () => setOpen((o) => !o);   // Ira (IraDock) opens the assistant
    window.addEventListener("codingict:assistant", toggle);
    return () => { window.removeEventListener("keydown", k); window.removeEventListener("codingict:assistant", toggle); };
  }, []);

  async function send(raw: string) {
    const message = raw.trim();
    if (!message || busy) return;
    setText(""); setBusy(true); setChips([]);
    setMsgs((m) => [...m, { role: "user", text: message.length > 400 ? `${message.slice(0, 400)}…` : message }]);
    try {
      const r = await fetch("/api/assistant/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message }), cache: "no-store" });
      if (!r.ok) throw new Error(r.status === 401 || r.status === 403 ? "Your session has ended. Sign in again." : "The assistant could not answer. Try again.");
      const out = (await r.json()) as Reply;
      setMsgs((m) => [...m, { role: "bot", text: out.text, actions: out.actions }]);
      setChips(out.chips ?? []);
      const auto = out.actions.find((a) => a.kind === "go" && a.auto);
      if (auto && auto.kind === "go") router.push(auto.path);
    } catch (e) {
      setMsgs((m) => [...m, { role: "bot", text: (e as Error).message }]);
    } finally { setBusy(false); }
  }

  async function act(i: number, a: Action) {
    if (a.kind === "go") { router.push(a.path); return; }
    setMsgs((m) => m.map((x, j) => (j === i ? { ...x, done: true } : x)));
    setBusy(true);
    try {
      const v = await api.run(a.text, "autonomous-coding");
      const codes = v.result?.codes.map((c) => c.code).join(", ");
      const wait = v.status === "pending_review";
      setMsgs((m) => [...m, {
        role: "bot",
        text: wait
          ? `Done. ${v.encounter_id} needs a coder${v.pending?.reasons?.length ? `: ${v.pending.reasons.join("; ")}` : ""}.`
          : `Done. ${v.encounter_id} was coded automatically: ${codes || "no codes"}${v.result?.em?.code ? `, E/M ${v.result.em.code}` : ""}.`,
        actions: [wait ? { kind: "go", label: "Open the review queue", path: "/queue" } : { kind: "go", label: "Open the workbench", path: "/" }],
      }]);
      setChips([`Why was ${v.encounter_id} ${wait ? "sent to a coder" : "coded this way"}?`]);
    } catch (e) {
      setMsgs((m) => [...m, { role: "bot", text: `The run failed: ${(e as Error).message}` }]);
    } finally { setBusy(false); }
  }

  return (
    <>
      {!open && (
        <button className="asst-fab" onClick={() => setOpen(true)} aria-label="Open Nuclei assistant (Ctrl+/)">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src="/nuclei.png" alt="" width={26} height={26} />
          Ask
        </button>
      )}
      {open && (
        <section className="asst" aria-label="Ira, the assistant">
          <header>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <Avatar mood="idle" size={26} label="Ira" />
            <strong>Ira</strong>
            <span className="small muted">Answers from your live data</span>
            <span className="spacer" />
            <button className="icon" onClick={() => { setMsgs([HELLO]); setChips(START); }} title="Clear conversation">Clear</button>
            <button className="icon" onClick={() => setOpen(false)} aria-label="Close">×</button>
          </header>
          <div className="asst-log" aria-live="polite">
            {msgs.map((m, i) => (
              <div key={i} className={`asst-msg ${m.role}`}>
                <div className="bubble">{m.text}</div>
                {m.actions?.map((a, k) => (
                  <button key={k} className={a.kind === "run_note" ? "primary asst-act" : "asst-act"} disabled={busy || m.done} onClick={() => act(i, a)}>
                    {m.done ? "Started" : a.label}
                  </button>
                ))}
              </div>
            ))}
            {busy && <div className="asst-msg bot"><div className="bubble muted">Working…</div></div>}
            <div ref={end} />
          </div>
          {chips.length > 0 && <div className="asst-chips">{chips.map((c) => <button key={c} onClick={() => send(c)} disabled={busy}>{c}</button>)}</div>}
          <form onSubmit={(e) => { e.preventDefault(); void send(text); }}>
            <textarea rows={2} value={text} placeholder="Ask, or paste a note to run" onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void send(text); } }} />
            <button className="primary" type="submit" disabled={busy || !text.trim()}>Send</button>
          </form>
        </section>
      )}
    </>
  );
}
