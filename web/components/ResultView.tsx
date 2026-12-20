"use client";

import { useMemo, useState } from "react";
import { shortReason } from "@/lib/reasons";
import type { CodeItem, EditResult, EncounterView, Evidence } from "@/lib/api";
import { LEVEL_NAME, levelOfQueue, pct } from "@/lib/api";

function Highlighted({ text, spans, active }: { text: string; spans: Evidence[]; active: Evidence[] }) {
  const parts = useMemo(() => {
    const marks = [...spans].sort((a, b) => a.start - b.start);
    const merged: { start: number; end: number; on: boolean }[] = [];
    for (const m of marks) {
      const on = active.some((a) => a.start === m.start && a.end === m.end);
      const last = merged[merged.length - 1];
      if (last && m.start <= last.end) {
        last.end = Math.max(last.end, m.end);
        last.on = last.on || on;
      } else merged.push({ start: m.start, end: m.end, on });
    }
    const out: { t: string; mark: boolean; on: boolean }[] = [];
    let i = 0;
    for (const m of merged) {
      if (m.start > i) out.push({ t: text.slice(i, m.start), mark: false, on: false });
      out.push({ t: text.slice(m.start, m.end), mark: true, on: m.on });
      i = m.end;
    }
    out.push({ t: text.slice(i), mark: false, on: false });
    return out;
  }, [text, spans, active]);
  return (
    <div className="note-view">
      {parts.map((p, k) => (p.mark ? <mark key={k} className={p.on ? "on" : ""}>{p.t}</mark> : <span key={k}>{p.t}</span>))}
    </div>
  );
}

export function Decision({ view }: { view: EncounterView }) {
  const r = view.result;
  if (view.status === "finalized" && view.claim)
    return view.claim.source === "autonomous" ? (
      <span className="badge good">✓ Auto-coded</span>
    ) : (
      <span className="badge info">✓ Finalized by coder</span>
    );
  if (view.status === "pending_review")
    return <span className="badge warn">⏸ Waiting for a {LEVEL_NAME[levelOfQueue(view.pending?.queue)] ?? "coder"}{view.pending?.queue ? ` · ${view.pending.queue}` : ""}</span>;
  return <span className="badge">{r?.decision ?? view.status}</span>;
}

function CodeRow({ c, on, onClick }: { c: CodeItem; on: boolean; onClick: () => void }) {
  return (
    <div className={`code-card ${on ? "on" : ""}`} onClick={onClick} title="Click to highlight supporting text">
      <div className="row">
        <span className="c">{c.code}</span>
        {c.source === "rule" ? <span className="badge info">rule {c.rule}</span> : <span className="badge">model</span>}
        <span className="spacer" />
        <span className="small muted">{c.confidence == null ? "derived" : pct(c.confidence)}</span>
      </div>
      <div className="small" style={{ margin: "3px 0 6px" }}>{c.title}</div>
      {c.confidence != null && (
        <div className="bar" aria-label={`confidence ${pct(c.confidence)}`}>
          <div style={{ width: `${Math.max(2, c.confidence * 100)}%` }} />
        </div>
      )}
    </div>
  );
}

export default function ResultView({ view }: { view: EncounterView }) {
  const r = view.result;
  const [sel, setSel] = useState<string | null>(null);
  if (!r) return <div className="card muted">No result yet.</div>;
  const allSpans = r.codes.flatMap((c) => c.evidence);
  const active = sel ? r.codes.find((c) => c.code === sel)?.evidence ?? [] : [];
  const claim = view.claim;

  return (
    <div className="stack">
      <div className="card">
        <div className="row">
          <Decision view={view} />
          {r.router_score != null && (
            <span className="small muted">
              router P(correct) <b>{r.router_score.toFixed(3)}</b> · bar {r.router_threshold?.toFixed(3)}
            </span>
          )}
          <span className="spacer" />
          <span className="small muted">{r.specialty} · {view.flow_id}{view.latency_ms ? ` · ${view.latency_ms} ms` : ""}</span>
        </div>
        {r.reasons.length > 0 && (
          <ul className="reasons small">{r.reasons.map((x, i) => <li key={i}>{shortReason(x)}</li>)}</ul>
        )}
        {r.watch.length > 0 && (
          <div className="small muted" style={{ marginTop: 6 }}>
            Notes (did not block):
            <ul className="reasons small">{r.watch.map((x, i) => <li key={i}>{shortReason(x)}</li>)}</ul>
          </div>
        )}
        {view.trace.length > 0 && (
          <div className="trace" style={{ marginTop: 10 }}>
            <span className="muted">Path:</span>
            {view.trace.map((t, i) => (
              <span key={i} className="row" style={{ gap: 4 }}>
                {i > 0 && <span className="arrow">→</span>}
                <span className="step">{t.label}{t.port ? ` [${t.port}]` : ""} <span className="muted">{t.ms}ms</span></span>
              </span>
            ))}
            {view.waiting_on.length > 0 && <><span className="arrow">→</span><span className="step">⏸ {view.waiting_on.join(", ")}</span></>}
          </div>
        )}
      </div>

      <div className="grid g2">
        <div className="card">
          <h3>Note <span className="muted small">(highlighted text = attention evidence; click a code)</span></h3>
          <Highlighted text={view.text} spans={allSpans} active={active} />
        </div>
        <div className="stack">
          <div className="card">
            <h3>ICD-10-CM codes</h3>
            <div className="grid" style={{ gap: 8 }}>
              {r.codes.length === 0 && <div className="muted">No codes.</div>}
              {r.codes.map((c) => (
                <CodeRow key={c.code} c={c} on={sel === c.code} onClick={() => setSel(sel === c.code ? null : c.code)} />
              ))}
            </div>
          </div>
          <div className="card">
            <h3>E/M level</h3>
            <div className="row">
              <span className="mono" style={{ fontWeight: 700, fontSize: 16 }}>{r.em.code ?? "—"}</span>
              <span>{r.em.title}</span>
            </div>
            <table className="t" style={{ marginTop: 8 }}>
              <tbody>
                <tr><td>Problems</td><td>{r.em.mdm.problems}</td><td className="small muted">{r.em.detail.problems_addressed.join("; ") || "none"}</td></tr>
                <tr><td>Data</td><td>{r.em.mdm.data}</td><td className="small muted">{r.em.detail.data_items} item(s){r.em.detail.independent_historian ? ", independent historian" : ""}</td></tr>
                <tr><td>Risk</td><td>{r.em.mdm.risk}</td><td className="small muted">
                  {r.em.detail.hospitalization_discussed ? "hospitalization discussed" : r.em.detail.prescription_management ? "prescription drug management" : r.em.detail.otc_only ? "OTC only" : "minimal"}
                </td></tr>
                <tr><td><b>MDM</b></td><td><b>{r.em.mdm.level}</b></td><td className="small muted">2 of 3 elements</td></tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {((r.validation?.length ?? 0) > 0 || (r.assertions?.length ?? 0) > 0) && (
        <div className="grid g2">
          <div className="card">
            <h3>Validation</h3>
            {(r.validation ?? []).length === 0 ? (
              <div className="muted small">All checks passed.</div>
            ) : (
              <table className="t"><tbody>
                {r.validation!.map((f, i) => (
                  <tr key={i}>
                    <td><span className={`badge ${f.severity === "hard" ? "crit" : f.severity === "soft" ? "warn" : ""}`}>{f.severity === "hard" ? "■ blocks" : f.severity === "soft" ? "▲ check" : "info"}</span></td>
                    <td className="small">{f.message}</td>
                  </tr>
                ))}
              </tbody></table>
            )}
            <div className="small muted" style={{ marginTop: 6 }}>A score is not a guarantee: hard findings always go to a person.</div>
          </div>
          <div className="card">
            <h3>Clinical assertions <span className="muted small">(context of each model code&apos;s evidence)</span></h3>
            <table className="t"><tbody>
              {(r.assertions ?? []).map((a) => (
                <tr key={a.code}>
                  <td className="mono">{a.code}</td>
                  <td><span className={`badge ${a.status === "affirmed" ? "good" : "warn"}`}>{a.status}</span></td>
                  <td className="small muted">{a.spans[0]?.section || "—"}: “{a.spans[0]?.text.trim().slice(0, 50)}”</td>
                </tr>
              ))}
            </tbody></table>
          </div>
        </div>
      )}

      {r.edits && <EditsCard edits={r.edits} title="Pre-bill claim edits" />}

      {r.llm && (
        <div className="card">
          <h3>LLM second opinion</h3>
          <div className="row">
            <span className={`badge ${r.llm.agree ? "good" : "warn"}`}>{r.llm.agree ? "agrees" : "objects"}</span>
            <span className="small muted">{r.llm.provider}/{r.llm.model}</span>
          </div>
          <p className="small" style={{ marginBottom: 0 }}>{r.llm.rationale}</p>
          <div className="small muted">Advisory only: an LLM cannot add or approve a billing code.</div>
        </div>
      )}

      <div className="grid g2">
        <div className="card">
          <h3>Guideline audit trail</h3>
          {r.audit.length === 0 ? <div className="muted small">No rules fired.</div> : (
            <table className="t"><tbody>
              {r.audit.map((a, i) => (
                <tr key={i}><td className="mono">{a.rule}</td><td>{a.action}</td><td className="small muted">{a.detail}</td></tr>
              ))}
            </tbody></table>
          )}
        </div>
        <div className="card">
          <h3>Model candidates</h3>
          <table className="t"><tbody>
            {r.candidates.slice(0, 10).map((c) => (
              <tr key={c.code}><td className="mono">{c.code}</td><td className="small">{c.title}</td><td className="num">{pct(c.confidence)}</td></tr>
            ))}
          </tbody></table>
        </div>
      </div>

      {claim && (
        <div className="card">
          <h3>Final claim</h3>
          <div className="row">
            {claim.icd10.map((c) => <span key={c.code} className="badge" title={c.title}>{c.code}</span>)}
            {claim.em && <span className="badge info">{claim.em.code}</span>}
            <span className="spacer" />
            <span className="small muted">source: {claim.source}{claim.changed_from_proposal ? ` · coder changed ${claim.changed_from_proposal.join(", ")}` : ""}{claim.em_changed ? " · E/M changed" : ""}</span>
          </div>
          {claim.reviewer_note && <p className="small" style={{ marginTop: 8 }}>Coder note: {claim.reviewer_note}</p>}
          {claim.edits && (
            <div className="small" style={{ marginTop: 8 }}>
              <span className={`badge ${claim.edits.clean ? "good" : "crit"}`}>{claim.edits.clean ? "passes edits" : "would be denied as built"}</span>{" "}
              <span className="muted">{claim.edits.payer} · DOS {claim.edits.date_of_service}</span>
              {claim.edits.findings.map((f, i) => <div key={i} className="muted">{f.edit}: {f.message}</div>)}
            </div>
          )}
        </div>
      )}

      {r.provenance && (
        <div className="small muted">
          Decided with model <b>{r.provenance.model_version ?? "?"}</b> · {r.provenance.code_set.system} {r.provenance.code_set.release}
          {" "}· rules {r.provenance.rules_version} · safety {r.provenance.safety_version}
          {r.provenance.flow_id ? ` · flow ${r.provenance.flow_id}` : ""}
          {r.provenance.llm ? ` · LLM ${r.provenance.llm.provider}/${r.provenance.llm.model}` : ""}
          {r.provenance.edit_packs ? ` · edits ${Object.entries(r.provenance.edit_packs).map(([k, v]) => `${k}@${v}`).join(", ")}` : ""}
          {" "}· {new Date(r.provenance.decided_at * 1000).toLocaleString()}
        </div>
      )}
    </div>
  );
}

export function EditsCard({ edits, title }: { edits: EditResult; title: string }) {
  return (
    <div className="card">
      <div className="row">
        <h3 style={{ margin: 0 }}>{title}</h3>
        <span className={`badge ${edits.clean && edits.findings.length === 0 ? "good" : edits.clean ? "warn" : "crit"}`}>
          {edits.clean ? (edits.findings.length ? "▲ denial risk" : "✓ clean") : "■ would be denied"}
        </span>
        <span className="spacer" />
        <span className="small muted">payer {edits.payer} · DOS {edits.date_of_service} · {edits.edits_run} edits in force
          {edits.not_in_force.length ? ` · not in force: ${edits.not_in_force.join(", ")}` : ""}</span>
      </div>
      {edits.findings.length > 0 && (
        <table className="t" style={{ marginTop: 8 }}><tbody>
          {edits.findings.map((f, i) => (
            <tr key={i}>
              <td className="mono">{f.edit}</td>
              <td><span className={`badge ${f.severity === "deny" ? "crit" : "warn"}`}>{f.severity}</span></td>
              <td className="small">{f.message}<div className="muted">{f.source}</div></td>
            </tr>
          ))}
        </tbody></table>
      )}
      <div className="small muted" style={{ marginTop: 6 }}>
        Deterministic rules with effective dates and payer scope; packs {edits.packs.map((p) => `${p.id}@${p.version}`).join(", ")}. Same claim, same date, same answer.
      </div>
    </div>
  );
}
