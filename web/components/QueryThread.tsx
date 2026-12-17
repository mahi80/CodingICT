"use client";

// Provider (documentation) query thread for one encounter. After a coder rejects a note with a question, the answer comes
// back here: it is attached as a dated addendum and the note is coded again as a new, linked encounter. The first note
// is never edited.
import { useCallback, useEffect, useState } from "react";

type Thread = {
  encounter_id: string; state: "none" | "open" | "answered"; question: string | null; answered_at: number | null;
  answered_by?: string | null; follow_up: string | null; follow_up_of: string | null;
};

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, { cache: "no-store", ...init });
  if (!res.ok) {
    let d: unknown = res.statusText;
    try { d = (await res.json()).detail; } catch { /* not JSON */ }
    throw new Error(typeof d === "string" ? d : "The request failed.");
  }
  return res.json() as Promise<T>;
}

export default function QueryThread({ id, status, onOpen }: { id: string; status: string; onOpen: (id: string) => void }) {
  const [t, setT] = useState<Thread | null>(null);
  const [reply, setReply] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(() => {
    call<Thread>(`/encounters/${id}/query-thread`).then(setT).catch(() => setT(null));
  }, [id]);
  useEffect(() => { setReply(""); setErr(null); load(); }, [load, status]);

  async function send() {
    setBusy(true); setErr(null);
    try {
      const r = await call<{ follow_up: string }>(`/encounters/${id}/query/answer`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reply }),
      });
      setReply(""); load(); onOpen(r.follow_up);
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  if (!t || (t.state === "none" && !t.follow_up_of)) return null;
  return (
    <div className="card" role="region" aria-label="Provider query">
      <h3>Provider query</h3>
      {t.follow_up_of && (
        <p style={{ marginTop: 0 }}>This is the follow-up to <button className="ghost" onClick={() => onOpen(t.follow_up_of!)}><span className="mono">{t.follow_up_of}</span></button>.
          The provider&apos;s reply is attached below the original note as an addendum.</p>
      )}
      {t.question && (
        <div>
          <div className="small muted">Question sent to the provider</div>
          <div style={{ whiteSpace: "pre-wrap" }}>{t.question}</div>
        </div>
      )}
      {t.state === "open" && status === "query_sent" && (
        <>
          <label className="field" style={{ marginTop: 10 }}><span>Provider&apos;s reply (copied from their answer or addendum)</span>
            <textarea rows={4} value={reply} maxLength={4000} onChange={(e) => setReply(e.target.value)}
              placeholder="e.g. Type 2 diabetes mellitus, without complications." />
          </label>
          {err && <div className="err" role="alert">{err}</div>}
          <div className="row" style={{ marginTop: 8 }}>
            <button className="primary" disabled={busy || reply.trim().length < 5} onClick={send}>Add reply and code again</button>
            <span className="small muted">Creates a new encounter with the reply attached. The original note stays as it was.</span>
          </div>
        </>
      )}
      {t.state === "answered" && t.follow_up && (
        <p style={{ marginBottom: 0 }}>Answered{t.answered_by ? ` (recorded by ${t.answered_by})` : ""}. Coded again as{" "}
          <button className="ghost" onClick={() => onOpen(t.follow_up!)}><span className="mono">{t.follow_up}</span></button>.</p>
      )}
    </div>
  );
}
