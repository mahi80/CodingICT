"use client";

import { useCallback, useEffect, useState } from "react";
import { api, pct, type AutoLearn, type LlmSettings, type ModelInfo, type RlInfo } from "@/lib/api";
import Releases from "@/components/Releases";

const METRIC_LABEL: Record<string, string> = {
  test_claim_accuracy: "Claim accuracy (test set)",
  test_automation_rate: "Automation rate (test set)",
  test_auto_accuracy: "Auto-coded accuracy (test set)",
  feedback_holdout_claim_accuracy: "Claim accuracy (held-out coder feedback)",
};

export default function Learning() {
  const [st, setSt] = useState<AutoLearn | null>(null);
  const [llm, setLlm] = useState<LlmSettings | null>(null);
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [rl, setRl] = useState<Record<string, RlInfo>>({});
  const [msg, setMsg] = useState<string | null>(null);

  const load = useCallback(async () => {
    const [s, m] = await Promise.all([api.autolearn(), api.models()]);
    setSt(s);
    setModels(m);
    const infos: Record<string, RlInfo> = {};
    await Promise.all(
      m.filter((x) => x.rl).map(async (x) => {
        const r = await api.report(x.name).catch(() => null);
        if (r?.automl?.rl) infos[x.name] = r.automl.rl;
      }),
    );
    setRl(infos);
  }, []);

  useEffect(() => {
    load();
    api.llm().then(setLlm).catch(() => null);
    const t = setInterval(load, 10_000);
    return () => clearInterval(t);
  }, [load]);

  async function run() {
    setMsg(null);
    try {
      const j = await api.runAutolearn();
      setMsg(`Started ${j.id}: fine-tuning ${j.model} from coder feedback.`);
      load();
    } catch (e) {
      setMsg((e as Error).message);
    }
  }

  if (!st) return <div className="card">Loading…</div>;
  const sinceLast = st.feedback - (st.feedback_at_last_run ?? 0);
  return (
    <>
      <div className="header">
        <div>
          <h1>Learning from coder feedback</h1>
          <div className="muted">
            Every approved or corrected claim becomes a reward signal. GRPO (group-relative policy optimisation)
            fine-tunes the concept model on those claims. A new version that is no worse on the held-out test set and
            held-out feedback, and still meets the auto-coding precision target, is nominated; it goes live when a
            second admin approves it after a shadow comparison on newly verified claims (see Releases).
          </div>
        </div>
        <button className="primary" onClick={run} disabled={!!st.running}>
          {st.running ? "Learning…" : "Learn from feedback now"}
        </button>
      </div>
      {msg && <div className="card">{msg}</div>}

      <div className="grid g4" style={{ marginBottom: 16 }}>
        <div className="card stat"><div className="l">Champion model</div><div className="v" style={{ fontSize: 18 }}>{st.champion}</div></div>
        <div className="card stat"><div className="l">Reviewed encounters</div><div className="v">{st.feedback}</div></div>
        <div className="card stat"><div className="l">New since last run</div><div className="v">{sinceLast}</div></div>
        <div className="card stat">
          <div className="l">Automatic learning</div>
          <div className="v">{st.every > 0 ? `every ${st.every}` : "manual"}</div>
          <div className="muted small">{st.every > 0 ? "reviews start a run on their own" : "set CODINGICT_AUTOLEARN_EVERY"}</div>
        </div>
      </div>

      {st.shadow && (
        <div className="card" style={{ marginBottom: 16 }}>
          <h2>Earning autonomy <span className="muted small">(shadow mode)</span></h2>
          <p className="small muted" style={{ marginTop: 0 }}>
            In a flow whose router is set to <i>shadow</i>, a coder confirms every claim and the router&apos;s would-be
            decision is recorded. Switch the router to <i>auto</i> only when coders kept what it would have sent,
            judged on the cautious lower bound rather than the raw rate.
          </p>
          <div className="grid g4">
            <div className="stat"><div className="l">Reviewed in shadow</div><div className="v">{st.shadow.reviewed_in_shadow}</div></div>
            <div className="stat"><div className="l">Router would auto-code</div><div className="v">{st.shadow.would_auto}</div></div>
            <div className="stat"><div className="l">Coders agreed</div><div className="v">{st.shadow.agreement == null ? "-" : pct(st.shadow.agreement)}</div></div>
            <div className="stat"><div className="l">95% lower bound</div><div className="v">{st.shadow.agreement_lower_95 == null ? "-" : pct(st.shadow.agreement_lower_95)}</div></div>
          </div>
        </div>
      )}

      <Releases models={models.map((m) => m.name)} />

      <div className="card" style={{ marginBottom: 16 }}>
        <h2>Runs</h2>
        {st.runs.length === 0 ? (
          <p className="muted">No runs yet. Review at least 10 encounters in the queue, then start one.</p>
        ) : (
          <table className="t">
            <thead><tr><th>Model</th><th>From</th><th>Feedback</th><th>Started</th><th>Status</th><th>Gate</th></tr></thead>
            <tbody>
              {[...st.runs].reverse().map((r) => (
                <tr key={r.job}>
                  <td>{r.model}</td><td>{r.base}</td><td>{r.feedback}</td>
                  <td>{new Date(r.started * 1000).toLocaleString()}</td>
                  <td>{r.status ?? "-"}</td>
                  <td>{rl[r.model]?.decision ?? "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {Object.entries(rl).map(([name, info]) => (
        <div className="card" key={name} style={{ marginBottom: 16 }}>
          <h2>{name} <span className="muted small">fine-tuned from {info.base} on {info.n_feedback} reviewed claims</span></h2>
          <p>
            <span className={`badge ${info.decision === "promoted" ? "good" : "warn"}`}>{info.decision}</span>
          </p>
          <table className="t">
            <thead><tr><th>Check</th><th>Before</th><th>After</th><th>Change</th></tr></thead>
            <tbody>
              {Object.entries(info.comparison).map(([k, v]) => (
                <tr key={k}>
                  <td>{METRIC_LABEL[k] ?? k}</td><td>{pct(v.base)}</td><td>{pct(v.new)}</td>
                  <td>{v.new == null || v.base == null ? "–" : `${v.new - v.base >= 0 ? "+" : ""}${((v.new - v.base) * 100).toFixed(1)} pts`}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted small">
            GRPO: {info.history.length} epochs, group of {info.group} sampled claims per note; final KL to the
            starting model {info.history.at(-1)?.kl_to_reference.toFixed(4)}.
          </p>
        </div>
      ))}

      {llm && (
        <div className="card">
          <h2>LLM second opinion</h2>
          <table className="t">
            <tbody>
              {(["openrouter", "ollama"] as const).map((k) => (
                <tr key={k}>
                  <td>{k === "openrouter" ? "OpenRouter" : "Ollama (local)"}</td>
                  <td>{llm[k].model}</td>
                  <td><span className={`badge ${llm[k].configured ? "good" : ""}`}>{llm[k].configured ? "configured" : "not configured"}</span></td>
                  <td>{llm.default.provider === k ? "default" : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted small">{llm.privacy}</p>
        </div>
      )}
      <p className="muted small">Models: {models.map((m) => m.name + (m.champion ? " (champion)" : "")).join(", ")}</p>
    </>
  );
}
