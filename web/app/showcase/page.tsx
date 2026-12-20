"use client";

// The showcase: five synthetic cases in the order a demo tells them, each with what to do and say.
// "Reset showcase" runs them through the live flow again; nothing earlier is deleted.
import { useCallback, useEffect, useState } from "react";
import Avatar, { type Mood } from "@/components/Avatar";

type Case = {
  key: string; title: string; story: string; expect: string; encounter_id: string; got: string; ok: boolean; why?: { kind: string; text: string };
  status: string | null; reply?: string; payable?: number | null;
};
type Check = { check: string; level: "green" | "amber" | "red"; detail: string; ms: number };
type Preflight = { overall: "green" | "amber" | "red"; checks: Check[] };
const DOT: Record<string, string> = { green: "#1f7a4d", amber: "#c98a12", red: "#b42318" };
type ClaimCard = { key: string; title: string; story: string; link: string; state: string; ok: boolean; error?: string; pcn?: string; claim_id?: string; settled?: number };
type Showcase = { created: number | null; cases: Case[]; claims?: ClaimCard[]; all_as_expected?: boolean };

const DO: Record<string, (c: Case) => string> = {
  auto: () => "Open it. Click each code to highlight the words in the note that support it, then show the path it took and the audit trail.",
  review: () => "Open it in the review queue. Point at why it stopped, remove the unsupported code, and approve. Say: every correction is recorded and feeds learning.",
  query: (c) => `Open the Queries tab. Show the question sent to the provider, then paste the reply: "${c.reply ?? ""}" and answer. A dated addendum creates a linked follow-up encounter.`,
  e2e: (c) => c.payable != null
    ? "Open the End-to-end run page and show a finished run: codes, bill lines and the payable estimate. Then upload the synthetic scanned bill to show the scan being read."
    : "Open the End-to-end run page and show a finished run: the note coded straight through into a claim, with the evidence for each code.",
};
const BADGE: Record<string, [string, string]> = {
  finalized: ["Auto-coded", "#1f7a4d"], pending_review: ["Waiting for a coder", "#a86200"],
  query_sent: ["Query sent to provider", "#3b5bdb"],
};

// The claims shown follow the workspace's market, so the opening line names the ones that are actually there.
const CLAIM_NAMES: Record<string, string> = { "us-paid": "US paid", "us-denied": "US denied", "india-cashless": "India cashless" };
function claimsLine(claims?: ClaimCard[]): string {
  const names = (claims ?? []).map((c) => CLAIM_NAMES[c.key]).filter(Boolean);
  if (!names.length) return "";
  return `, then ${["", "one claim", "two claims", "three claims"][names.length] ?? `${names.length} claims`} (${names.join(", ")})`;
}

export default function ShowcasePage() {
  const [data, setData] = useState<Showcase | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [pre, setPre] = useState<Preflight | null>(null);
  const [checking, setChecking] = useState(false);

  async function checkAll() {
    setChecking(true); setErr(null);
    try {
      const r = await fetch("/api/preflight", { cache: "no-store" });
      if (!r.ok) throw new Error(`The check could not run (${r.status}).`);
      setPre(await r.json());
    } catch (e) { setErr((e as Error).message); setPre(null); }
    finally { setChecking(false); }
  }

  const load = useCallback(async () => {
    const r = await fetch("/api/showcase", { cache: "no-store" });
    if (r.ok) setData(await r.json()); else setErr(`The server answered ${r.status}.`);
  }, []);
  useEffect(() => { load(); }, [load]);

  async function reset() {
    setBusy(true); setErr(null);
    try {
      const r = await fetch("/api/showcase/reset", { method: "POST", cache: "no-store" });
      if (!r.ok) throw new Error((await r.json().catch(() => ({})))?.detail ?? `The server answered ${r.status}.`);
      setData(await r.json());
    } catch (e) { setErr((e as Error).message); }
    finally { setBusy(false); }
  }

  const open = (c: Case) => (c.expect === "e2e" ? "/run" : `/queue?id=${encodeURIComponent(c.encounter_id)}`);

  const mood: Mood = err || data?.all_as_expected === false || pre?.overall === "red" ? "angry" : busy || checking ? "thinking"
    : pre?.overall === "amber" ? "worried" : data?.cases.length ? "happy" : "idle";

  return (
    <div className="grid" style={{ maxWidth: 980 }}>
      <div className="row" style={{ alignItems: "center", gap: 18, flexWrap: "nowrap" }}>
        <Avatar mood={mood} size={92} />
        <div>
        <h1>Showcase</h1>
        <p className="muted">Five synthetic coding cases{claimsLine(data?.claims)}, in order, about fifteen minutes in all. Every note and bill here is invented; nothing is a real patient, and the numbers say nothing about accuracy on real charts.</p>
        </div>
      </div>
      {err && <div className="err" role="alert">{err}</div>}
      <div className="row">
        <button className="primary" disabled={busy} onClick={reset}>{busy ? "Preparing" : data?.cases.length ? "Reset showcase" : "Prepare showcase"}</button>
        <button disabled={checking} onClick={checkAll}>{checking ? "Checking" : "Check everything"}</button>
        <a href="/demo/synthetic-scanned-bill.png" download>Download the synthetic scanned bill</a>
        {data?.created && <span className="muted">Prepared {new Date(data.created * 1000).toLocaleString()}</span>}
      </div>
      {pre && (
        <section className="card grid" aria-live="polite">
          <h2 style={{ margin: 0, color: DOT[pre.overall] }}>
            {pre.overall === "green" ? "Ready to present" : pre.overall === "amber" ? "Ready, with notes" : "Fix before presenting"}
          </h2>
          <table className="t">
            <tbody>{pre.checks.map((c) => (
              <tr key={c.check}>
                <td style={{ width: 18 }}><span aria-label={c.level} style={{ display: "inline-block", width: 11, height: 11, borderRadius: 6, background: DOT[c.level] }} /></td>
                <td style={{ whiteSpace: "nowrap" }}>{c.check}</td><td className="muted">{c.detail}</td>
              </tr>))}
            </tbody>
          </table>
        </section>
      )}
      {data?.all_as_expected === false && (data.cases.filter((c) => !c.ok).every((c) => c.why?.kind === "llm_objection" || c.why?.kind === "llm_unavailable")
        ? <div className="card" role="status" style={{ background: "var(--accent-soft)" }}>In this run the AI second opinion sent some cases to a coder (see below). That is the safety check working: anything a rule cannot settle goes to a person.</div>
        : <div className="err" role="status">Some cases did not come out as the story expects (see below). The model may have changed; check before presenting.</div>)}
      {data?.cases.map((c, i) => {
        const [label, tone] = BADGE[c.status ?? ""] ?? [c.status ?? "unknown", "#6b7280"];
        return (
          <section key={c.key} className="card grid">
            <div className="row" style={{ justifyContent: "space-between" }}>
              <h2 style={{ margin: 0 }}>{i + 1}. {c.title}</h2>
              <span style={{ color: tone, fontWeight: 600 }}>{label}</span>
            </div>
            <p style={{ margin: 0 }}>{c.story}</p>
            <p className="muted" style={{ margin: 0 }}><strong>Do:</strong> {DO[c.expect]?.(c)}</p>
            {c.payable != null && <p className="muted" style={{ margin: 0 }}>Estimated payable in this run: {c.payable.toLocaleString("en-IN", { minimumFractionDigits: 2 })}</p>}
            {!c.ok && (c.why?.kind === "llm_objection" || c.why?.kind === "llm_unavailable"
              ? <div className="card" role="status" style={{ background: "var(--accent-soft)", margin: 0 }}>
                  <strong>This run went to a coder.</strong> {c.why.text} The AI&apos;s answers vary from run to run; anything a
                  rule cannot settle always goes to a person. Open it to see the objection, or reset to run again.
                </div>
              : <div className="err" role="status">Expected {c.expect}, got {c.got}.{c.why ? ` ${c.why.text}` : ""}</div>)}
            <div className="row"><a className="primary" href={open(c)}>Open</a><span className="muted">{c.encounter_id}</span></div>
          </section>
        );
      })}
      {!!data?.claims?.length && <h2 style={{ margin: "8px 0 0" }}>What happens to the claim</h2>}
      {data?.claims?.map((c, i) => (
        <section key={c.key} className="card grid">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2 style={{ margin: 0 }}>{(data?.cases.length ?? 0) + i + 1}. {c.title}</h2>
            <span style={{ color: c.ok ? "#1f7a4d" : "#b42318", fontWeight: 600 }}>{c.state.replace(/_/g, " ")}</span>
          </div>
          <p style={{ margin: 0 }}>{c.story}</p>
          {!c.ok && <div className="err" role="status">{c.error ?? `Came out as ${c.state}.`}</div>}
          <div className="row"><a className="primary" href={c.link}>Open</a><span className="muted">{c.pcn ?? c.claim_id}{c.settled != null ? ` · settled ${c.settled.toLocaleString("en-IN", { minimumFractionDigits: 2 })}` : ""}</span></div>
        </section>
      ))}
    </div>
  );
}
