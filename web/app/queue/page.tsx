"use client";

import { useSearchParams } from "next/navigation";
import { shortReason } from "@/lib/reasons";
import { Suspense, useCallback, useEffect, useState } from "react";
import ClaimExport from "@/components/ClaimExport";
import Guidance from "@/components/Guidance";
import QueryThread from "@/components/QueryThread";
import ResultView from "@/components/ResultView";
import SecondLook from "@/components/SecondLook";
import { api, LEVEL_NAME, levelOfQueue, pct, type AuditEvent, type EncounterRow, type EncounterView, type Ladder, type ReviewAction, type ConfidenceSet } from "@/lib/api";

type Catalog = Awaited<ReturnType<typeof api.catalog>>;

// How the case got to where it waits: who passed it up or sent it back, and what they wrote for the next person.
// The confidence set: codes the model cannot rule out at the calibrated coverage. A reason to look, never a decision.
function ConfidenceSetLine({ id }: { id: string }) {
  const [cs, setCs] = useState<ConfidenceSet | null>(null);
  useEffect(() => { api.confidenceSet(id).then(setCs).catch(() => setCs(null)); }, [id]);
  if (!cs || !cs.calibrated || !cs.codes) return null;
  return (
    <div className="small" style={{ margin: "6px 0" }}>
      <span className="muted">Model cannot rule out ({Math.round((cs.coverage ?? 0.9) * 100)}% coverage, {cs.source === "synthetic" ? "calibrated on synthetic notes" : "calibrated on coders' decisions"}): </span>
      {cs.codes.length ? cs.codes.map((c, i) => (
        <span key={c.code} title={c.title}>{i > 0 && ", "}{c.code}{c.proposed ? "" : <em className="muted"> (not proposed: check; a rule may have removed it)</em>}</span>
      )) : <span>nothing</span>}
    </div>
  );
}

function Trail({ view }: { view: EncounterView }) {
  const passed = view.pending?.passed ?? [];
  if (!passed.length) return null;
  return (
    <div className="small" style={{ marginBottom: 10 }}>
      <div className="muted">How it got here:</div>
      <ul className="reasons">{passed.map((h, i) => {
        const up = levelOfQueue(h.to) > levelOfQueue(h.from), down = levelOfQueue(h.to) < levelOfQueue(h.from);
        const what = up ? `passed it up to a ${LEVEL_NAME[levelOfQueue(h.to)]}` : down ? (levelOfQueue(h.from) === 3 ? "answered and sent it back" : `sent it back to a ${LEVEL_NAME[levelOfQueue(h.to)]}`) : `moved it to the queue “${h.to}”`;
        return <li key={i}><strong>{h.by ?? "Someone"}</strong> {what}{h.at ? ` on ${new Date(h.at * 1000).toLocaleString()}` : ""}{h.note ? <>: “{h.note}”</> : null}</li>;
      })}</ul>
    </div>
  );
}

function ReviewPanel({ view, catalog, ladder, onDone, onSelect, draft }: { view: EncounterView; catalog: Catalog | null; ladder: Ladder | null; onDone: (v: EncounterView) => void; onSelect?: (codes: string[], em: string | null) => void; draft?: { text: string; n: number } | null }) {
  const level = view.pending?.level ?? levelOfQueue(view.pending?.queue);
  const mine = ladder?.you.levels ?? [1, 2, 3];
  const here = mine.includes(level);                       // the server decides; this only saves a refused click
  const proposed = view.pending?.proposed_codes ?? [];
  const [codes, setCodes] = useState<string[]>(proposed);
  const [em, setEm] = useState<string | null>(view.pending?.proposed_em ?? null);
  const [add, setAdd] = useState("");
  const [note, setNote] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState("");
  const [reasons, setReasons] = useState<{ reasons: Record<string, string>; trainable: string[] } | null>(null);
  useEffect(() => { api.reviewReasons().then(setReasons).catch(() => null); }, []);
  useEffect(() => { setCodes(view.pending?.proposed_codes ?? []); setEm(view.pending?.proposed_em ?? null); setNote(""); setReason(""); setErr(null); }, [view.encounter_id, view.pending]);

  useEffect(() => { onSelect?.(codes, em); }, [codes, em]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (draft?.text) setNote(draft.text); }, [draft?.n]); // eslint-disable-line react-hooks/exhaustive-deps

  const changed = JSON.stringify([...codes].sort()) !== JSON.stringify([...proposed].sort()) || em !== (view.pending?.proposed_em ?? null);

  async function submit(action: ReviewAction) {
    setBusy(true); setErr(null);
    try {
      const body = action === "edit" ? { action, codes, em, note, reason } : { action, note, reason: reason || undefined };
      onDone(await api.review(view.encounter_id, body));
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  async function draftQuery() {
    setBusy(true); setErr(null);
    try {
      const q = await api.draftQuery(view.encounter_id);
      setNote(q.query);
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  // Level 3: a physician answers what was asked and sends the case back. The codes stay with the coding team.
  if (level === 3) {
    const asked = [...(view.pending?.passed ?? [])].reverse().find((h) => h.to === "physician");
    return (
      <div className="card" style={{ borderColor: "var(--warning)" }}>
        <h2>With a physician · level 3 of 3</h2>
        <Trail view={view} />
        {asked?.note && <div className="small" style={{ marginBottom: 8 }}><span className="muted">The question:</span> <strong>{asked.note}</strong></div>}
        <div className="small muted">Proposed codes: {proposed.join(", ") || "none"}{view.pending?.proposed_em ? ` · visit ${view.pending.proposed_em}` : ""}. A physician does not change them.</div>
        <label className="field" style={{ marginTop: 10 }}><span>The physician’s answer (required)</span>
          <textarea rows={3} value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Chronic; no acute episode is documented for this visit" disabled={!here} />
        </label>
        {err && <div className="err">{err}</div>}
        <div className="row" style={{ marginTop: 8 }}>
          <button className="primary" disabled={busy || !here || note.trim().length < 3} onClick={() => submit("return")}>Send the answer back to the team lead</button>
        </div>
        {!here && <div className="small muted" style={{ marginTop: 6 }}>Waiting for a physician’s answer. It comes back to the team lead with the answer.</div>}
      </div>
    );
  }

  return (
    <div className="card" style={{ borderColor: "var(--warning)" }}>
      <h2>{level === 2 ? "Team lead review" : "Coder review"} · level {level} of 3 · queue “{view.pending?.queue}”</h2>
      <Trail view={view} />
      <ConfidenceSetLine id={view.encounter_id} />
      {!here && <div className="err" role="status">This case is with a {LEVEL_NAME[level]}. Your role does not decide it at this level.</div>}
      <div className="small muted" style={{ marginBottom: 8 }}>Why it’s here:</div>
      <ul className="reasons small">{(view.pending?.reasons ?? []).map((r, i) => <li key={i}>{shortReason(r)}</li>)}</ul>
      <div style={{ marginTop: 12 }}>
        <div className="small muted">ICD-10-CM codes (click × to remove)</div>
        <div className="row" style={{ marginTop: 6 }}>
          {codes.map((c) => (
            <span key={c} className="badge" title={catalog?.icd10.find((x) => x.code === c)?.title}>
              {c} <a href="#" onClick={(e) => { e.preventDefault(); setCodes(codes.filter((x) => x !== c)); }}>×</a>
            </span>
          ))}
          <input list="icd" value={add} onChange={(e) => setAdd(e.target.value.toUpperCase())} placeholder="add code…" style={{ width: 140 }}
                 onKeyDown={(e) => { if (e.key === "Enter" && add) { setCodes([...new Set([...codes, add.split(" ")[0]])]); setAdd(""); } }} />
          <button onClick={() => { if (add) { setCodes([...new Set([...codes, add.split(" ")[0]])]); setAdd(""); } }}>Add</button>
          <datalist id="icd">{catalog?.icd10.map((c) => <option key={c.code} value={c.code}>{c.title}</option>)}</datalist>
        </div>
      </div>
      <div className="grid g2" style={{ marginTop: 12 }}>
        <label className="field"><span>E/M level</span>
          <select value={em ?? ""} onChange={(e) => setEm(e.target.value || null)}>
            <option value="">None (preventive / not billable)</option>
            {catalog?.em.map((x) => <option key={x.code} value={x.code}>{x.code} · {x.title}</option>)}
          </select>
        </label>
        <label className="field"><span>Reason for the change {changed ? "(required)" : "(optional)"}</span>
          <select value={reason} onChange={(e) => setReason(e.target.value)}>
            <option value="">—</option>
            {reasons && Object.entries(reasons.reasons).map(([k, v]) => (
              <option key={k} value={k}>{v}{reasons.trainable.includes(k) ? " · teaches the model" : ""}</option>
            ))}
          </select>
        </label>
      </div>
      <label className="field"><span>Note: to the provider for a query, or to the next person when you pass the case up or send it back (required for those)</span>
        <div className="row" style={{ flexWrap: "nowrap" }}>
          <textarea rows={note.includes("\n") ? 6 : 1} value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Please document laterality of knee osteoarthritis" />
          <button disabled={busy} onClick={draftQuery} title="Draft a compliant, non-leading provider query with the configured LLM">Draft query</button>
        </div>
      </label>
      {err && <div className="err">{err}</div>}
      <div className="row" style={{ marginTop: 8 }}>
        <button className="primary" disabled={busy || !here || changed} onClick={() => submit("approve")} title={changed ? "You changed the codes - submit corrections instead" : ""}>Approve as proposed</button>
        <button disabled={busy || !here || !changed || !reason} onClick={() => submit("edit")} title={!reason ? "Pick a reason" : ""}>Submit corrections</button>
        <button disabled={busy || !here || !note} onClick={() => submit("reject")} title="No claim; sends the note above as a provider query">Reject · query provider</button>
        <button disabled={busy || !here || note.trim().length < 3} onClick={() => submit("escalate")} title="Write in the note why it needs the next level">Pass up to a {LEVEL_NAME[level + 1]}</button>
        {level === 2 && <button disabled={busy || !here || note.trim().length < 3} onClick={() => submit("return")} title="Write in the note why it goes back">Send back to the coder</button>}
      </div>
      <div className="small muted" style={{ marginTop: 6 }}>
        Resumes the paused LangGraph thread. Only approvals and corrections marked as system errors are used for learning.
      </div>
    </div>
  );
}

function AuditTrail({ id }: { id: string }) {
  const [events, setEvents] = useState<AuditEvent[]>([]);
  useEffect(() => { api.audit(id).then(setEvents).catch(() => setEvents([])); }, [id]);
  if (!events.length) return null;
  return (
    <div className="card">
      <h3>Audit trail</h3>
      <table className="t"><tbody>
        {events.map((e) => (
          <tr key={e.event_id}>
            <td className="small">{new Date(e.occurred_at * 1000).toLocaleString()}</td>
            <td className="mono small">{e.event_type}</td>
            <td className="small">{e.actor ?? "system"}</td>
            <td className="small muted">
              {[e.payload.action, e.payload.reason, e.payload.decision, e.payload.queue, e.payload.to_queue].filter(Boolean).join(" · ")}
              {e.versions.model_version ? ` · model ${e.versions.model_version}` : ""}
            </td>
          </tr>
        ))}
      </tbody></table>
    </div>
  );
}

function Queue() {
  const params = useSearchParams();
  const [tab, setTab] = useState<"pending_review" | "finalized" | "query_sent" | "">("pending_review");
  const [rows, setRows] = useState<EncounterRow[]>([]);
  const [stats, setStats] = useState<Record<string, number>>({});
  const [sel, setSel] = useState<string | null>(params.get("id"));
  const [view, setView] = useState<EncounterView | null>(null);
  const [pick, setPick] = useState<{ id: string; codes: string[]; em: string | null } | null>(null);
  const [draft, setDraft] = useState<{ id: string; text: string; n: number } | null>(null);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [ladder, setLadder] = useState<Ladder | null>(null);
  const [only, setOnly] = useState(0);                      // show the cases of one level; 0 shows every level

  const load = useCallback(() => api.encounters(tab || undefined).then((r) => { setRows(r.items); setStats(r.stats); }), [tab]);
  useEffect(() => { load(); api.catalog().then(setCatalog); api.reviewLadder().then(setLadder).catch(() => null); }, [load]);
  const waiting = (r: EncounterRow) => r.status === "pending_review";
  const shown = only ? rows.filter((r) => !waiting(r) || levelOfQueue(r.queue) === only) : rows;
  useEffect(() => { if (sel) api.encounter(sel).then(setView).catch(() => setView(null)); else setView(null); }, [sel]);

  return (
    <>
      <div className="header">
        <div>
          <h1>Review queue</h1>
          <div className="muted">Encounters paused at a <i>Human coder review</i> node. Approve or correct the codes, and the flow continues to the claim.</div>
        </div>
        <div className="row">
          <span className="badge warn">{stats.pending_review ?? 0} waiting</span>
          <span className="badge good">{stats.finalized ?? 0} finalized</span>
          {(stats.query_sent ?? 0) > 0 && <span className="badge info">{stats.query_sent} provider queries</span>}
        </div>
      </div>
      <div className="row" style={{ marginBottom: 12 }}>
        {([["pending_review", "Waiting"], ["query_sent", "Queries"], ["finalized", "Finalized"], ["", "All"]] as const).map(([k, l]) => (
          <button key={k} className={tab === k ? "primary" : ""} onClick={() => setTab(k)}>{l}</button>
        ))}
        <button onClick={load}>Refresh</button>
        {tab === "pending_review" && (
          <label className="small muted" style={{ marginLeft: 8 }}>Level{" "}
            <select value={only} onChange={(e) => setOnly(Number(e.target.value))} aria-label="Show the cases of one level">
              <option value={0}>All</option>
              {[1, 2, 3].map((n) => <option key={n} value={n}>{n} · {LEVEL_NAME[n]} ({rows.filter((r) => waiting(r) && levelOfQueue(r.queue) === n).length})</option>)}
            </select>
          </label>
        )}
        {ladder?.you.signed_in && <span className="small muted">You work {ladder.you.levels.length ? `level ${ladder.you.levels.join(" and ")}` : "no level"}{ladder.you.role ? ` (${ladder.you.role === "supervisor" ? "team lead" : ladder.you.role.replace("_", " ")})` : ""}.</span>}
        {ladder && <span className="small" style={{ marginLeft: 12 }}>Waiting: {ladder.levels.map((l, k) => <span key={l.level} style={{ fontWeight: ladder.you.levels.includes(l.level) ? 700 : 400 }}>{k > 0 && " · "}{l.waiting ?? 0} with a {l.name}</span>)}{ladder.time_limit_hours ? <span className="muted"> · a coder's case moves up after {ladder.time_limit_hours < 1 ? `${Math.round(ladder.time_limit_hours * 60)} min` : `${ladder.time_limit_hours} h`}</span> : null}</span>}
      </div>
      <div className="grid" style={{ gridTemplateColumns: "minmax(320px, 420px) 1fr", alignItems: "start" }}>
        <div className="card" style={{ padding: 0, overflow: "hidden" }}>
          <table className="t">
            <thead><tr><th>Encounter</th><th>Specialty</th><th className="num">Router</th><th>Queue</th></tr></thead>
            <tbody>
              {shown.length === 0 && <tr><td colSpan={4} className="muted">{rows.length ? "No case is waiting at this level." : "Nothing here. Run notes from the Workbench."}</td></tr>}
              {shown.map((r) => (
                <tr key={r.encounter_id} className={`click ${sel === r.encounter_id ? "sel" : ""}`} onClick={() => setSel(r.encounter_id)}>
                  <td><div className="mono small">{r.encounter_id}</div><div className="small muted">{r.flow_id}</div></td>
                  <td className="small">{r.specialty}</td>
                  <td className="num small">{r.router_score == null ? "–" : pct(r.router_score, 0)}</td>
                  <td className="small">{r.status === "finalized" ? <span className="badge good">done</span> : r.status === "query_sent" ? <span className="badge info">query</span> : levelOfQueue(r.queue) > 1 ? <span className="badge warn">{LEVEL_NAME[levelOfQueue(r.queue)]}</span> : r.queue}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="stack">
          {!view && <div className="card muted">Select an encounter.</div>}
          {view && view.status === "pending_review" && (
            <ReviewPanel view={view} catalog={catalog} ladder={ladder} draft={draft?.id === view.encounter_id ? draft : null} onDone={(v) => { setView(v); load(); }} onSelect={(c, e) => setPick({ id: view.encounter_id, codes: c, em: e })} />
          )}
          {view && <SecondLook id={view.encounter_id} key={`look-${view.encounter_id}`}
            onUseQuery={view.status === "pending_review" ? (text) => setDraft((d) => ({ id: view.encounter_id, text, n: (d?.n ?? 0) + 1 })) : undefined} />}
          {view && <QueryThread id={view.encounter_id} status={view.status} onOpen={(id) => { setSel(id); load(); }} />}
          {view && <Guidance view={view} codes={view.status === "pending_review" && pick?.id === view.encounter_id ? pick.codes : undefined} em={view.status === "pending_review" && pick?.id === view.encounter_id ? pick.em : undefined} />}
          {view && <ResultView view={view} />}
          {view && <ClaimExport view={view} />}
          {view && <AuditTrail id={view.encounter_id} key={`${view.encounter_id}-${view.status}`} />}
        </div>
      </div>
    </>
  );
}

export default function QueuePage() {
  return <Suspense fallback={<div className="card">Loading…</div>}><Queue /></Suspense>;
}
