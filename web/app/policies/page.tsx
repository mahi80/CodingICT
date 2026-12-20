"use client";

// Payer policy rules: write a rule, send it for review, approve and publish it, and later revise or retire it.
// The API (ml/codingict/policies_api.py) keeps the lifecycle and its rules: each step is recorded with the signed-in
// person, and the reviewer and approver cannot be the author. This page only shows the rules and offers the steps
// that a rule's status allows; whatever the API refuses is shown as its own message.
import { useCallback, useEffect, useState } from "react";
import { api, type PolicyRule } from "@/lib/api";

const STEP: Record<string, { label: string; action: string }[]> = {
  draft: [{ label: "Mark reviewed (a person other than the author)", action: "submit-review" }],
  review: [{ label: "Approve (a person other than the author)", action: "approve" }],
  approved: [{ label: "Publish", action: "publish" }],
  published: [{ label: "Start a new version", action: "revise" }, { label: "Retire", action: "retire" }],
};
const STATUS_LABEL: Record<string, string> = {
  draft: "Draft", review: "In review", approved: "Approved", published: "Published", superseded: "Replaced", retired: "Retired",
};
const TEMPLATE = {
  id: "demo-payer-modifier-rule",
  market: "US",
  title: "Demo payer requires a modifier (fictional)",
  kind: "claim_edit",
  source: "Demo Payer companion guide, section 4.2 (fictional)",
  licence: "internal-reviewed",
  effective_from: new Date(Date.now() + 86400000).toISOString().slice(0, 10),
  effective_to: null,
  content: { severity: "review", rule: "modifier required" },
};
const EDITABLE = ["market", "title", "kind", "source", "licence", "effective_from", "effective_to", "content", "metadata"];

export default function Policies() {
  const [rules, setRules] = useState<PolicyRule[]>([]);
  const [market, setMarket] = useState("");
  const [sel, setSel] = useState<PolicyRule | null>(null);
  const [text, setText] = useState(JSON.stringify(TEMPLATE, null, 2));
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [why, setWhy] = useState("");

  const load = useCallback(async () => {
    try { setRules(await api.policyRules(market || undefined)); setErr(""); }
    catch (e) { setErr(String((e as Error).message || e)); }
  }, [market]);
  useEffect(() => { load(); }, [load]);

  const pick = (r: PolicyRule | null) => {
    setSel(r); setMsg(""); setErr("");
    setText(JSON.stringify(r ? Object.fromEntries(["id", ...EDITABLE].map((k) => [k, (r as Record<string, unknown>)[k] ?? null])) : TEMPLATE, null, 2));
  };

  const run = async (fn: () => Promise<PolicyRule>, done: string) => {
    setBusy(true); setErr(""); setMsg("");
    try { const r = await fn(); await load(); pick(r); setMsg(done); }
    catch (e) { setErr(String((e as Error).message || e)); }
    finally { setBusy(false); }
  };
  const parsed = (): Record<string, unknown> | null => {
    try { const v = JSON.parse(text); if (v && typeof v === "object" && !Array.isArray(v)) return v; } catch { /* below */ }
    setErr("The rule is not valid JSON: check the commas and quotes."); return null;
  };
  const saveDraft = () => {
    const v = parsed(); if (!v) return;
    if (sel?.status === "draft") {
      const changes = Object.fromEntries(Object.entries(v).filter(([k]) => EDITABLE.includes(k)));
      run(() => api.policyUpdateDraft(sel.record_id, changes), "Draft saved.");
    } else {
      run(() => api.policyCreateDraft(v), "Draft created.");
    }
  };
  const step = (action: string) => {
    if (!sel) return;
    if (action === "retire" && why.trim().length < 3) { setErr("Say why the rule is retired."); return; }
    if (action === "revise") { const v = parsed(); if (!v) return;
      const rule = Object.fromEntries(Object.entries(v).filter(([k]) => EDITABLE.includes(k)));
      return run(() => api.policyStep(sel.record_id, "revise", { rule }), "New version started as a draft.");
    }
    run(() => api.policyStep(sel.record_id, action, action === "retire" ? { reason: why } : {}),
      { "submit-review": "Marked reviewed.", approve: "Approved.", publish: "Published: in force from its start date.", retire: "Retired." }[action] ?? "Done.");
  };

  return (
    <>
      <h1>Payer policy rules</h1>
      <p className="muted" style={{ maxWidth: 820 }}>
        Rules your organisation adds for its payers: claim edits and policy terms, each with its source, dates and version.
        A rule goes draft → reviewed → approved → published. The author writes the draft; another person marks it
        reviewed, and a person other than the author approves it; then it is published. A published rule is never edited: start a new version, or retire it. Admins only.
      </p>
      {err && <div className="err" role="alert">{err}</div>}
      {msg && <div className="small" role="status" style={{ color: "#1f7a4d", marginBottom: 8 }}>{msg}</div>}
      <div className="grid" style={{ gridTemplateColumns: "minmax(320px, 1fr) minmax(360px, 1.2fr)", gap: 16, alignItems: "start" }}>
        <div className="card">
          <div className="row" style={{ gap: 8, marginBottom: 8 }}>
            <select value={market} onChange={(e) => setMarket(e.target.value)} aria-label="Market">
              <option value="">All markets</option><option value="US">United States</option><option value="IN">India</option>
            </select>
            <button className="ghost" onClick={() => pick(null)}>New rule</button>
          </div>
          <table>
            <thead><tr><th>Rule</th><th>Version</th><th>Status</th><th>From</th></tr></thead>
            <tbody>
              {rules.map((r) => (
                <tr key={r.record_id} onClick={() => pick(r)} style={{ cursor: "pointer", background: sel?.record_id === r.record_id ? "var(--surface-2, #eef4f2)" : undefined }}>
                  <td><div>{r.title}</div><div className="muted small">{r.id} · {r.market}</div></td>
                  <td>{r.version}</td>
                  <td>{STATUS_LABEL[r.status] ?? r.status}</td>
                  <td className="small">{r.effective_from}{r.effective_to ? ` to ${r.effective_to}` : ""}</td>
                </tr>
              ))}
              {!rules.length && <tr><td colSpan={4} className="muted">No rules yet. Start with “New rule”.</td></tr>}
            </tbody>
          </table>
        </div>
        <div className="card">
          <h2 style={{ marginTop: 0 }}>{sel ? `${sel.title} · version ${sel.version} · ${STATUS_LABEL[sel.status] ?? sel.status}` : "New rule"}</h2>
          {sel && (
            <p className="small muted">
              Written by {sel.author}{sel.reviewer ? `, reviewed by ${sel.reviewer}` : ""}{sel.approver ? `, approved by ${sel.approver}` : ""}
              {sel.supersedes ? `; replaces ${sel.supersedes}` : ""}.
            </p>
          )}
          <textarea value={text} onChange={(e) => setText(e.target.value)} rows={18} spellCheck={false}
                    aria-label="The rule as JSON" style={{ width: "100%", fontFamily: "var(--mono, monospace)", fontSize: 13 }}
                    readOnly={!!sel && !["draft", "published"].includes(sel.status)} />
          <div className="row" style={{ gap: 8, marginTop: 8, flexWrap: "wrap" }}>
            {(!sel || sel.status === "draft") && <button className="primary" disabled={busy} onClick={saveDraft}>{sel ? "Save draft" : "Create draft"}</button>}
            {sel && (STEP[sel.status] ?? []).map((s) => (
              <button key={s.action} className={s.action === "retire" ? "ghost" : "primary"} disabled={busy} onClick={() => step(s.action)}>{s.label}</button>
            ))}
            {sel?.status === "published" && (
              <input placeholder="Why it is retired" value={why} onChange={(e) => setWhy(e.target.value)} aria-label="Reason for retiring the rule" style={{ flex: 1, minWidth: 160 }} />
            )}
          </div>
          {sel?.status === "published" && <p className="small muted">“Start a new version” uses the text above as the new draft.</p>}
        </div>
      </div>
    </>
  );
}
