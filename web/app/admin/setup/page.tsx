"use client";

// Customer setup (M15): the provider master, the payer master and coding conventions for this workspace.
// A record takes effect only after someone other than its author has reviewed and approved it. Published records
// never change; a change is a new version with its own start date.
import { useCallback, useEffect, useState } from "react";
import { api, type ConfigKind, type ConfigOverview, type ConfigRecord } from "@/lib/api";

// `us` is what the tab says when the workspace handles United States claims; without them the US-only part is left out.
const KIND: Record<ConfigKind, { tab: string; one: string; blurb: string; us?: string }> = {
  provider: { tab: "Providers", one: "provider", blurb: "The hospitals and providers this workspace works with.",
              us: "Billing and rendering providers. Once any provider is in force, a US claim whose billing NPI is not here stays incomplete." },
  payer: { tab: "Payers", one: "payer", blurb: "Insurers and administrators, with the names they go by in incoming documents.",
           us: "Payers with their clearinghouse ids, filing limit and the names they go by in incoming documents." },
  convention: { tab: "Conventions", one: "convention", blurb: "Rules for when a coder must see a claim. They apply to every coding flow, whatever its steps." },
};
const STATUS: Record<ConfigRecord["status"], [string, string]> = {
  draft: ["Draft: needs review", "warn"], review: ["Reviewed: needs approval", "warn"], approved: ["Approved: ready to publish", "info"],
  published: ["Published", "good"], superseded: ["Replaced by a newer version", ""], retired: ["Retired", ""],
};
const TYPE_LABEL: Record<string, string> = {
  never_auto_code: "Never finalize these codes without a coder",
  review_when_note_mentions: "A coder reviews notes that mention a phrase",
};
const list = (s: string) => s.split(/[,\n]/).map((x) => x.trim()).filter(Boolean);
const dotted = (p: string) => (p.length > 3 ? `${p.slice(0, 3)}.${p.slice(3)}` : p);   // stored without the dot
const EMPTY: Record<string, string> = { role: "both", type: "never_auto_code" };

function details(r: ConfigRecord): string {
  const c = r.content;
  if (r.kind === "provider") return [c.npi && `NPI ${c.npi}`, c.role && c.role !== "both" && `${c.role} only`, c.taxonomy, c.specialty, c.registration_no].filter(Boolean).join(", ");
  if (r.kind === "payer") return [c.payer_ids?.length && `ids ${c.payer_ids.join(", ")}`, c.timely_filing_days && `file within ${c.timely_filing_days} days`,
    c.edit_pack && `edits: ${c.edit_pack}`, c.aliases?.length && `also called ${c.aliases.join(", ")}`].filter(Boolean).join("; ");
  return c.type === "never_auto_code" ? `Codes starting ${c.code_prefixes.map(dotted).join(", ")}${c.queue ? `; queue ${c.queue}` : ""}`
    : `Notes mentioning ${c.phrases.map((p: string) => `"${p}"`).join(", ")}${c.queue ? `; queue ${c.queue}` : ""}`;
}

function content(kind: ConfigKind, market: string, f: Record<string, string>) {
  const t = (k: string) => f[k]?.trim() || undefined;
  if (kind === "provider") {
    if (market === "IN") return { name: t("name"), registration_no: t("registration_no"), specialty: t("specialty") };
    const address = t("line") || t("city") || t("state") || t("zip") ? { line: t("line"), city: t("city"), state: t("state"), zip: t("zip") } : undefined;
    return { name: t("name"), npi: t("npi"), role: f.role || "both", taxonomy: t("taxonomy"), tax_id: t("tax_id"), specialty: t("specialty"),
      credentials: t("credentials"), address, payer_enrolment: f.payer_enrolment ? list(f.payer_enrolment) : undefined };
  }
  if (kind === "payer") {
    const base = { name: t("name"), aliases: f.aliases ? list(f.aliases) : undefined, plan_types: f.plan_types ? list(f.plan_types) : undefined };
    return market === "IN" ? base : { ...base, payer_ids: f.payer_ids ? list(f.payer_ids) : undefined, edit_pack: t("edit_pack"),
      timely_filing_days: f.timely_filing_days ? Number(f.timely_filing_days) : undefined };
  }
  return f.type === "review_when_note_mentions"
    ? { type: f.type, phrases: list(f.phrases ?? ""), reason: t("reason"), queue: t("queue") }
    : { type: "never_auto_code", code_prefixes: list(f.code_prefixes ?? ""), reason: t("reason"), queue: t("queue") };
}

function prefill(r: ConfigRecord): Record<string, string> {
  const c = r.content, out: Record<string, string> = { source: r.source };
  for (const [k, v] of Object.entries(c)) {
    if (k === "address" && v) Object.assign(out, v);
    else out[k] = Array.isArray(v) ? v.map((x) => (k === "code_prefixes" ? dotted(String(x)) : x)).join(", ") : String(v ?? "");
  }
  return out;
}

const count = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

export default function Setup() {
  const [o, setO] = useState<ConfigOverview | null>(null);
  const [kind, setKind] = useState<ConfigKind>("provider");
  const [f, setF] = useState<Record<string, string>>(EMPTY);
  const [market, setMarket] = useState("");
  const [revising, setRevising] = useState<ConfigRecord | null>(null);
  const [retiring, setRetiring] = useState<{ ref: string; reason: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");

  const load = useCallback(() => api.customerConfig().then((x) => { setO(x); setMarket((m) => m || x.markets[0]); }).catch((e) => setErr(String(e.message || e))), []);
  useEffect(() => { load(); }, [load]);
  const set = (k: string) => (e: { target: { value: string } }) => setF((x) => ({ ...x, [k]: e.target.value }));
  async function run(what: string, fn: () => Promise<unknown>) {
    setBusy(true); setErr(""); setMsg("");
    try { await fn(); setMsg(what); await load(); } catch (e) { setErr(String((e as Error).message || e)); } finally { setBusy(false); }
  }
  function startOver(k: ConfigKind = kind) { setKind(k); setF(EMPTY); setRevising(null); setRetiring(null); }

  if (!o) return err ? <div className="err" role="alert">{err}</div> : <p className="muted">Loading…</p>;
  const mk = revising?.market ?? market;
  const rows = o.records.filter((r) => r.kind === kind);
  const today = new Date().toISOString().slice(0, 10);
  const input = (k: string, label: string, opts: { hint?: string; type?: string; wide?: boolean; width?: number } = {}) => (
    <label className="field" style={{ flex: opts.wide ? "1 1 100%" : `0 1 ${opts.width ?? 230}px`, marginBottom: 0 }}>
      <span>{label}</span>
      <input type={opts.type ?? "text"} value={f[k] ?? ""} onChange={set(k)} placeholder={opts.hint} />
    </label>
  );
  const save = () => {
    const c = content(kind, mk, f);
    if (revising) return run(`New version of ${revising.id} saved as a draft. Someone else reviews and approves it.`,
      () => api.configRevise(revising.record_id, { effective_from: f.effective_from, source: f.source, content: c }).then(() => startOver()));
    return run(`Draft saved. Someone else reviews and approves it before it takes effect.`,
      () => api.configDraft({ kind, market: mk, source: f.source, effective_from: f.effective_from, content: c }).then(() => startOver()));
  };

  return (
    <>
      <h1>Customer setup</h1>
      <p className="muted" style={{ maxWidth: 820 }}>
        The providers, payers and coding conventions this workspace works with. A record takes effect from its start date, and only after
        someone other than its author has reviewed and approved it. A published record never changes: a change is a new version.
      </p>
      <div className="card row" style={{ marginBottom: 16, justifyContent: "space-between" }}>
        <div>
          <strong>In force today:</strong> {count(o.in_force.counts.provider, "provider")}, {count(o.in_force.counts.payer, "payer")}, {count(o.in_force.counts.convention, "convention")}
          {o.in_force.fingerprint && <span className="muted small"> (version {o.in_force.fingerprint})</span>}
          <div className="muted small">
            Waiting: {o.waiting.draft} to review, {o.waiting.review} to approve, {o.waiting.approved} to publish. Every encounter{o.markets.includes("US") ? " and US claim" : ""} keeps the version it was decided under.
          </div>
        </div>
        <a className="small" href="/api/customer-config/export" target="_blank" rel="noreferrer">Open the audit export</a>
      </div>
      {err && <div className="err" role="alert" style={{ marginBottom: 12 }}>{err}</div>}
      {msg && <div className="card small" role="status" style={{ marginBottom: 12 }}>{msg}</div>}

      <div className="row" role="tablist" aria-label="Kind of record" style={{ marginBottom: 8 }}>
        {o.kinds.map((k) => (
          <button key={k} role="tab" aria-selected={k === kind} className={k === kind ? "primary" : ""} onClick={() => startOver(k)}>
            {KIND[k].tab} ({o.records.filter((r) => r.kind === k && r.status === "published").length})
          </button>
        ))}
      </div>
      <p className="muted small" style={{ marginTop: 0 }}>{(o.markets.includes("US") && KIND[kind].us) || KIND[kind].blurb}</p>

      <div className="card grid" style={{ marginBottom: 16 }}>
        <table className="t">
          <thead><tr><th>Record</th><th>Details</th><th>In force</th><th>Status</th><th>Written by</th><th></th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.record_id}>
                <td><strong>{r.title}</strong><div className="muted small mono">{r.id} v{r.version}{o.markets.length > 1 ? ` (${r.market})` : ""}</div></td>
                <td className="small">{details(r)}{r.kind === "convention" && <div className="muted">{r.content.reason}</div>}<div className="muted">Source: {r.source}</div></td>
                <td className="small">{r.effective_from}{r.effective_to ? ` to ${r.effective_to}` : " onwards"}</td>
                <td><span className={`badge ${STATUS[r.status][1]}`}>{r.status === "published" && r.effective_from > today ? `Published: starts ${r.effective_from}` : STATUS[r.status][0]}</span></td>
                <td className="small">{r.author}<br />{r.reviewer ? `reviewed: ${r.reviewer}` : "not reviewed yet"}<br />{r.approver ? `approved: ${r.approver}` : "not approved yet"}</td>
                <td>
                  <div className="row" style={{ justifyContent: "flex-end" }}>
                    {r.status === "draft" && <button disabled={busy} onClick={() => run(`${r.id} marked as reviewed.`, () => api.configStep(r.record_id, "submit-review"))}>I have reviewed it</button>}
                    {r.status === "review" && <button disabled={busy} onClick={() => run(`${r.id} approved.`, () => api.configStep(r.record_id, "approve"))}>Approve</button>}
                    {r.status === "approved" && <button className="primary" disabled={busy} onClick={() => run(`${r.id} published.`, () => api.configStep(r.record_id, "publish"))}>Publish</button>}
                    {r.status === "published" && <>
                      <button disabled={busy} onClick={() => { setRevising(r); setF({ ...EMPTY, ...prefill(r), effective_from: "" }); setRetiring(null); }}>New version</button>
                      <button disabled={busy} onClick={() => setRetiring({ ref: r.record_id, reason: "" })}>Retire</button>
                    </>}
                  </div>
                  {retiring?.ref === r.record_id && (
                    <div className="row small" style={{ marginTop: 6 }}>
                      <input autoFocus aria-label="Reason to retire" placeholder="Why it is retired" value={retiring.reason} onChange={(e) => setRetiring({ ref: r.record_id, reason: e.target.value })} />
                      <button disabled={busy || retiring.reason.trim().length < 3} onClick={() => run(`${r.id} retired. Today is its last day in force.`, () => api.configRetire(r.record_id, retiring.reason).then(() => setRetiring(null)))}>Retire after today</button>
                    </div>
                  )}
                </td>
              </tr>
            ))}
            {!rows.length && <tr><td colSpan={6} className="muted">No {KIND[kind].one} records yet. Add the first one below.</td></tr>}
          </tbody>
        </table>
      </div>

      <div className="card grid" style={{ gap: 12 }}>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <h2 style={{ margin: 0 }}>{revising ? `New version of ${revising.title}` : `Add a ${KIND[kind].one}`}</h2>
          {revising && <button className="ghost" onClick={() => startOver()}>Cancel</button>}
        </div>
        <div className="row" style={{ alignItems: "flex-end" }}>
          {!revising && o.markets.length > 1 && (
            <label className="field" style={{ marginBottom: 0 }}><span>Market</span>
              <select value={market} onChange={(e) => setMarket(e.target.value)}>{o.markets.map((m) => <option key={m} value={m}>{m === "IN" ? "India" : "United States"}</option>)}</select>
            </label>
          )}
          {kind !== "convention" && input("name", "Name", { width: 300 })}
          {kind === "provider" && mk === "US" && <>
            {input("npi", "NPI", { hint: "10 digits" })}
            <label className="field" style={{ marginBottom: 0 }}><span>Role</span>
              <select value={f.role ?? "both"} onChange={set("role")}><option value="both">Billing and rendering</option><option value="billing">Billing only</option><option value="rendering">Rendering only</option></select>
            </label>
            {input("taxonomy", "Taxonomy code", { hint: "10 characters ending in X" })}
            {input("tax_id", "Tax id", { hint: "9 digits" })}
            {input("specialty", "Specialty")}
            {input("credentials", "Credentials", { hint: "MD, NP…" })}
            {input("line", "Address line", { width: 300 })}{input("city", "City")}{input("state", "State", { hint: "TX", width: 90 })}{input("zip", "Zip", { width: 130 })}
            {input("payer_enrolment", "Enrolled with (payer record ids, comma separated)", { wide: true, hint: "blank = not checked" })}
          </>}
          {kind === "provider" && mk === "IN" && <>{input("registration_no", "Registration number")}{input("specialty", "Specialty")}</>}
          {kind === "payer" && <>
            {input("aliases", "Other names it goes by (comma separated)", { wide: true, hint: "as written in documents from the EHR" })}
            {mk === "US" && <>
              {input("payer_ids", "Clearinghouse payer ids (comma separated)")}
              {input("timely_filing_days", "File within (days)", { type: "number", hint: "30 to 1095" })}
              <label className="field" style={{ marginBottom: 0 }}><span>Claim edits to apply</span>
                <select value={f.edit_pack ?? ""} onChange={set("edit_pack")}><option value="">None</option>{o.edit_packs.filter((p) => p !== "none").map((p) => <option key={p} value={p}>{p}</option>)}</select>
              </label>
            </>}
            {input("plan_types", "Plan types (comma separated)")}
          </>}
          {kind === "convention" && <>
            <label className="field" style={{ marginBottom: 0, flex: "1 1 100%" }}><span>Rule</span>
              <select value={f.type ?? "never_auto_code"} onChange={set("type")}>{o.convention_types.map((t) => <option key={t} value={t}>{TYPE_LABEL[t] ?? t}</option>)}</select>
            </label>
            {f.type === "review_when_note_mentions"
              ? input("phrases", "Phrases (comma separated)", { wide: true, hint: "workers' compensation, motor vehicle accident" })
              : input("code_prefixes", "Codes starting with (comma separated)", { wide: true, hint: "F, or F10, or F10.2" })}
            {input("reason", "What the coder is told", { wide: true, hint: "Behavioural health is always reviewed by a coder" })}
            {input("queue", "Review queue (optional)", { hint: "blank = holds" })}
          </>}
          {input("source", "Where this comes from", { wide: true, hint: "Provider roster from the practice manager, January 2027" })}
          {input("effective_from", revising ? `Starts on (after ${revising.effective_from})` : "Starts on", { type: "date", width: 200 })}
        </div>
        <div className="row">
          <button className="primary" disabled={busy || !f.source?.trim() || !f.effective_from} onClick={save}>{revising ? "Save new version as a draft" : "Save as a draft"}</button>
          <span className="muted small">Nothing changes until a second person reviews and approves the draft and it is published.</span>
        </div>
      </div>
    </>
  );
}
