"use client";

// A read-only second look at one encounter: each check the system ran, what it found, the decision state, and
// provider-query drafts for documentation gaps. It is a recommendation, not a decision: nothing here changes the
// encounter, and a coder still approves, corrects or sends a query.
import { useState } from "react";
import { api, type SecondLook as Look } from "@/lib/api";

const LABEL: Record<string, [string, string]> = {
  READY_FOR_AUTHORIZED_WORKFLOW: ["Ready for billing", "good"],
  APPROVED_FOR_CODER_REVIEW: ["Checks pass; a coder confirms", "good"],
  NEEDS_DOCUMENTATION: ["Needs documentation", "warn"],
  NEEDS_CLINICAL_CLARIFICATION: ["Needs clinical clarification", "warn"],
  NEEDS_POLICY_REVIEW: ["Needs policy review", "warn"],
  NEEDS_HUMAN_APPROVAL: ["A person decides", "warn"],
  INSUFFICIENT_EVIDENCE: ["Not enough evidence", "bad"],
  REJECTED_BY_VALIDATION: ["Fails validation", "bad"],
};
const TOOL: Record<string, string> = {
  code_validity: "Code valid on the date", evidence_check: "Note text supports the code",
  documentation_gap_detector: "Documentation gaps", llm_objection_verifier: "AI objections checked by rules",
};

export default function SecondLook({ id, onUseQuery }: { id: string; onUseQuery?: (text: string) => void }) {
  const [dos, setDos] = useState("");
  const [look, setLook] = useState<Look | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  async function run() {
    setBusy(true); setErr("");
    try { setLook(await api.secondLook(id, dos || undefined)); } catch (e) { setErr(String((e as Error).message || e)); }
    setBusy(false);
  }
  const gaps = (look?.trace.steps.find((s) => s.tool === "documentation_gap_detector")?.output?.gaps ?? []) as
    { kind: string; code: string; severity: string; detail: string; query: string }[];
  const [label, tone] = look ? LABEL[look.decision] ?? [look.decision, "info"] : ["", ""];
  return (
    <section className="card grid">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h2 style={{ margin: 0 }}>Second look</h2>
        <span className="muted small">Recommendation only; it changes nothing</span>
      </div>
      <div className="row">
        <label className="small" title="Leave empty to use the date recorded on the encounter">Date of service (optional) <input type="date" value={dos} onChange={(e) => setDos(e.target.value)} /></label>
        <button className="primary" onClick={run} disabled={busy}>{busy ? "Checking…" : look ? "Check again" : "Run the checks"}</button>
      </div>
      {err && <div className="err">{err}</div>}
      {look && (
        <>
          <div><span className={`badge ${tone}`}>{label}</span></div>
          <p className="small muted" style={{ margin: 0 }}>
            {look.date_of_service ? `Date of service ${look.date_of_service} (from the ${look.date_of_service_source}).` : "No date of service: code validity by edition was not checked."}
            {look.context?.payer ? ` Payer ${look.context.payer}.` : ""}
            {look.context?.prior_decisions?.length ? ` ${look.context.prior_decisions.length} earlier review(s).` : ""}
          </p>
          <ul className="small" style={{ margin: 0 }}>{look.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>
          <details>
            <summary className="small">What was checked ({look.trace.steps.length} steps)</summary>
            {look.planner && (
              <p className="small muted" style={{ margin: "4px 0" }}>
                {look.planner.mode === "llm"
                  ? `Planned by the AI (${look.planner.model ?? "LLM"}) on top of the required checks${look.planner.intent ? `: ${look.planner.intent}` : ""}.`
                  : look.planner.fallback ? `Fixed plan used (AI planner unavailable: ${look.planner.fallback}).` : "Fixed plan."}
                {look.planner.notes?.length ? ` ${look.planner.notes.length} adjustment(s): ${look.planner.notes.join("; ")}.` : ""}
              </p>
            )}
            <ul className="small">
              {look.trace.steps.map((s, i) => (
                <li key={i}>{TOOL[s.tool] ?? s.tool}{s.output?.code ? `: ${s.output.code}` : ""}{" "}
                  {s.error ? <span className="badge bad">could not run</span>
                    : s.output?.verdict ? <span className="muted">({s.output.verdict})</span>
                    : s.output?.valid === false ? <span className="badge bad">not valid</span>
                    : s.output?.valid === true ? <span className="muted">(valid, {s.output.edition})</span>
                    : s.output && "valid" in s.output ? <span className="badge warn">code set not loaded</span>
                    : s.output?.gaps ? <span className="muted">({s.output.gaps.length} found)</span> : null}</li>
              ))}
            </ul>
          </details>
          {gaps.filter((g) => g.severity === "query").map((g, i) => (
            <details key={i}>
              <summary className="small"><strong>Query draft</strong> · {g.kind}: {g.detail}</summary>
              <pre className="small" style={{ whiteSpace: "pre-wrap" }}>{g.query}</pre>
              <div className="row">
                {onUseQuery && <button className="small" onClick={() => onUseQuery(g.query)} title="Puts this draft in the review panel's note; you send it with Reject · query provider">Use as the query</button>}
                <button className="ghost small" onClick={() => navigator.clipboard?.writeText(g.query)}>Copy</button>
              </div>
            </details>
          ))}
          {gaps.filter((g) => g.severity !== "query").length > 0 && (
            <p className="muted small" style={{ margin: 0 }}>Advice: {gaps.filter((g) => g.severity !== "query").map((g) => g.detail).join("; ")}</p>
          )}
        </>
      )}
    </section>
  );
}
