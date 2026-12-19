"use client";

// Connections: where this workspace meets other systems. The server works out the state of each line from its own
// settings and stores; this page only shows it. A sending system gets a key here and posts documents to
// /inbound/documents and scans and files to /inbound/files; what it sent is listed below, without the text.
// "Try a message" runs a synthetic message through the same readers.
import { useCallback, useEffect, useState } from "react";
import { api, type ConnectionLine, type Connections, type ConnectionSample, type ConnectionState, type InboundDocument,
  type InboundLog, type InboundMessage, type IntegrationKey, type IntegrationKeys, type InteropCoded } from "@/lib/api";

const STATE: Record<ConnectionState, [string, string]> = {
  ready: ["Works here", "good"],
  needs_setup: ["Needs set-up", "warn"],
  sandbox: ["Sandbox only", "info"],
  not_built: ["Not built", ""],
};
const ORDER: ConnectionState[] = ["ready", "needs_setup", "sandbox", "not_built"];
const TALLY: Record<ConnectionState, string> = { ready: "work here", needs_setup: "need set-up", sandbox: "sandbox only", not_built: "not built" };
const FORMAT: Record<string, string> = { hl7v2: "HL7 v2", fhir: "FHIR R4", ccda: "C-CDA" };
const FILE: Record<string, string> = { pdf: "PDF", docx: "Word file", png: "PNG image", jpeg: "JPEG image", tiff: "TIFF image", txt: "Text file" };
const KIND: Record<string, string> = { clinical_note: "clinical note", invoice: "bill", discharge_summary: "discharge summary",
  lab_report: "lab report", prescription: "prescription", policy: "policy", authorisation: "authorisation" };

const size = (bytes: number) => (bytes >= 1024 * 1024 ? `${(bytes / (1024 * 1024)).toFixed(1)} MB` : `${(bytes / 1024).toFixed(1)} KB`);
const day = (t: number | null) => (t ? new Date(t * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "never");
function ago(t: number | null, now: number): string {
  if (!t) return "never";
  const s = Math.max(0, now / 1000 - t);
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return day(t);
}

function Line({ x }: { x: ConnectionLine }) {
  const [label, tone] = STATE[x.state];
  return (
    <li className="conn-line">
      <div className="row" style={{ justifyContent: "space-between", alignItems: "baseline", gap: 10 }}>
        <strong>{x.system}</strong>
        <span className={`badge ${tone}`}>{label}</span>
      </div>
      <div>{x.carries}</div>
      {x.standard && <div className="muted small">Speaks {x.standard}{x.address ? <> · <span className="mono">{x.address}</span></> : null}</div>}
      <div className="small" style={{ marginTop: 4 }}>{x.detail}</div>
    </li>
  );
}

function Column({ title, lines }: { title: string; lines: ConnectionLine[] }) {
  return (
    <div className="card">
      <h2 style={{ marginTop: 0 }}>{title}</h2>
      <ul className="conn-list">{lines.map((x) => <Line key={x.id} x={x} />)}</ul>
    </div>
  );
}

function Read({ d }: { d: InboundDocument }) {
  const facts: [string, string][] = [
    ["Format", FORMAT[d.source_format] ?? d.source_format],
    ["Document", d.document_type || "not said"],
    ["Date of service", d.date_of_service || "not said"],
    ["Setting", d.setting === "unknown" ? "not said" : d.setting],
    ["Payer", d.payer || "not said"],
  ];
  return (
    <div className="grid" style={{ gap: 8 }}>
      <div className="row" style={{ flexWrap: "wrap", gap: 14 }}>
        {facts.map(([k, v]) => <span key={k} className="small"><span className="muted">{k}: </span><strong>{v}</strong></span>)}
      </div>
      {d.unresolved.length > 0 && <div className="small">The message did not say: {d.unresolved.join(", ")}. A person fills that in; nothing is guessed.</div>}
      <pre className="conn-note">{d.note_text}</pre>
    </div>
  );
}

/** What happened to a document or a file a system sent, in a coder's words. */
function outcome(m: InboundMessage): [string, string] {
  if (m.status === "received") return ["Being read", "info"];
  if (m.status === "coded") {
    if (m.encounter_status === "finalized") return ["Coded without a person", "good"];
    if (m.encounter_status === "pending_review") return ["Coded, waiting for a coder", "warn"];
    return ["Coded", "good"];
  }
  if (m.status === "filed") return ["Filed with its patient", "good"];
  if (m.status === "route_to_person") return m.format && FILE[m.format] ? ["Filed: a person must check", "warn"] : ["Not coded: for a coder", "warn"];
  if (m.status === "rejected") return ["Refused", "crit"];
  return ["Failed: the system should send it again", "crit"];
}

function Copy({ text, label = "Copy" }: { text: string; label?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button type="button" onClick={() => navigator.clipboard?.writeText(text).then(() => { setDone(true); setTimeout(() => setDone(false), 1800); }).catch(() => null)}>
      {done ? "Copied" : label}
    </button>
  );
}

function Keys({ onChange, arrivals }: { onChange: () => void; arrivals: number }) {
  const [k, setK] = useState<IntegrationKeys | null>(null);
  const [name, setName] = useState("");
  const [made, setMade] = useState<IntegrationKey | null>(null);
  const [asking, setAsking] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [origin, setOrigin] = useState("https://your-site");
  const load = useCallback(() => api.connectionKeys().then(setK).catch((e) => setErr(String(e.message || e))), []);
  useEffect(() => { setOrigin(window.location.origin); }, []);
  useEffect(() => { load(); }, [load, arrivals]);       // a message arriving changes "last heard from" and the count

  async function make() {
    setBusy(true); setErr("");
    try { setMade(await api.makeConnectionKey(name)); setName(""); await load(); onChange(); }
    catch (e) { setErr(String((e as Error).message || e)); } finally { setBusy(false); }
  }
  async function revoke(id: string) {
    setBusy(true); setErr("");
    try { await api.revokeConnectionKey(id); setAsking(null); if (made?.id === id) setMade(null); await load(); onChange(); }
    catch (e) { setErr(String((e as Error).message || e)); } finally { setBusy(false); }
  }
  const address = `${origin}${k?.door ?? "/inbound/documents"}`;
  const fileAddress = `${origin}${k?.file_door ?? "/inbound/files"}`;
  const example = (key: string) => `curl -X POST ${address} \\\n  -H "Authorization: Bearer ${key}" \\\n  --data-binary @note.hl7`;
  const fileExample = (key: string) => `curl -X POST ${fileAddress} \\\n  -H "Authorization: Bearer ${key}" \\\n  -H "X-File-Name: discharge-summary.pdf" \\\n  --data-binary @discharge-summary.pdf`;
  const inUse = (k?.keys ?? []).filter((x) => x.active).length;

  return (
    <div className="card grid" style={{ gap: 12 }}>
      <div>
        <h2 style={{ margin: 0 }}>Systems that send documents and files</h2>
        <p className="muted small" style={{ margin: "4px 0 0", maxWidth: 780 }}>
          Give each sending system a key of its own. A key can post to the two addresses below and ask what became
          of what it sent (GET /inbound/messages). It cannot read anything else, approve or change anything. A document
          is coded like a note a person runs. A file is checked, read and filed with its patient, like an upload on the
          Cases page. Send test data only until this deployment is cleared for patient data.
        </p>
      </div>
      <div className="row" style={{ flexWrap: "wrap", gap: 8, alignItems: "center" }}>
        <span className="small muted" style={{ flex: "0 0 250px" }}>Documents (HL7 v2, FHIR, C-CDA)</span>
        <span className="mono conn-address">POST {address}</span>
        <Copy text={address} label="Copy address" />
      </div>
      <div className="row" style={{ flexWrap: "wrap", gap: 8, alignItems: "center" }}>
        <span className="small muted" style={{ flex: "0 0 250px" }}>Scans and files (PDF, image, Word, text)</span>
        <span className="mono conn-address">POST {fileAddress}</span>
        <Copy text={fileAddress} label="Copy address" />
      </div>
      {made?.key && (
        <div className="conn-once" role="status">
          <strong>Copy this key for {made.name} now. It is not shown again.</strong>
          <div className="row" style={{ gap: 8, flexWrap: "wrap", alignItems: "center" }}>
            <span className="mono conn-address" data-testid="new-key">{made.key}</span>
            <Copy text={made.key} label="Copy key" />
          </div>
          <div className="small">The system sends each document like this. The body is the HL7 v2, FHIR or C-CDA document itself.</div>
          <pre className="conn-note">{example(made.key)}</pre>
          <div className="small">And each scan or file like this. The body is the file itself; its name goes in a header.</div>
          <pre className="conn-note">{fileExample(made.key)}</pre>
          <div><button type="button" onClick={() => setMade(null)}>I have copied it</button></div>
        </div>
      )}
      {err && <div className="err" role="alert">{err}</div>}
      {k && k.keys.length > 0 && (
        <table className="t">
          <thead><tr><th>System</th><th>Key made</th><th>Last heard from</th><th>Messages</th><th>State</th><th aria-label="Actions" /></tr></thead>
          <tbody>
            {k.keys.map((x) => (
              <tr key={x.id}>
                <td><strong>{x.name}</strong></td>
                <td className="small">{day(x.created)}{x.created_by ? <span className="muted"> by {x.created_by}</span> : null}</td>
                <td className="small">{x.last_used ? new Date(x.last_used * 1000).toLocaleString() : "none yet"}</td>
                <td>{x.uses}</td>
                <td>{x.active ? <span className="badge good">In use</span> : <span className="badge">Revoked {day(x.revoked)}</span>}</td>
                <td style={{ textAlign: "right" }}>
                  {x.active && asking !== x.id && <button type="button" onClick={() => setAsking(x.id)}>Revoke</button>}
                  {x.active && asking === x.id && (
                    <span className="row" style={{ gap: 6, justifyContent: "flex-end" }}>
                      <span className="small">It stops working at once.</span>
                      <button type="button" className="danger" disabled={busy} onClick={() => revoke(x.id)}>Revoke key</button>
                      <button type="button" onClick={() => setAsking(null)}>Keep</button>
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <form className="row" style={{ gap: 8, flexWrap: "wrap", alignItems: "center" }} onSubmit={(e) => { e.preventDefault(); if (!busy && name.trim().length >= 3) make(); }}>
        <label className="small" htmlFor="system-name" style={{ flex: "0 0 auto" }}>Add a sending system</label>
        <input id="system-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Its name, for example Sunrise HIS (Mirth)" maxLength={60} style={{ flex: "0 1 320px", width: 320 }} />
        <button type="submit" className="primary" disabled={busy || name.trim().length < 3 || (k ? inUse >= k.max_in_use : false)}>Make a key</button>
        {k && <span className="small muted">{inUse} of {k.max_in_use} in use · up to {k.per_minute} messages a minute each</span>}
      </form>
    </div>
  );
}

function Received({ log, now }: { log: InboundLog | null; now: number }) {
  if (!log) return null;
  return (
    <div className="card grid" style={{ gap: 10 }}>
      <div className="row" style={{ justifyContent: "space-between", alignItems: "baseline", flexWrap: "wrap", gap: 8 }}>
        <h2 style={{ margin: 0 }}>Received from your systems</h2>
        <span className="small muted">{log.messages_total} in all · {log.messages_last_day} in the last day · no text from them is kept here</span>
      </div>
      {log.messages.length === 0 ? (
        <p className="muted small" style={{ margin: 0 }}>
          Nothing has arrived yet. When a system posts a document or a file with its key, it shows here within a few
          seconds: what it was, and what was done with it.
        </p>
      ) : (
        <table className="t">
          <thead><tr><th>Received</th><th>From</th><th>What it was</th><th>What happened</th><th>Where it went</th></tr></thead>
          <tbody>
            {log.messages.map((m) => {
              const [label, tone] = outcome(m);
              return (
                <tr key={m.id}>
                  <td className="small" title={new Date(m.received * 1000).toLocaleString()}>{ago(m.received, now)}</td>
                  <td><strong>{m.source}</strong></td>
                  <td className="small">
                    {m.format ? FORMAT[m.format] ?? FILE[m.format] ?? m.format : "unread"}{m.document_type ? `, ${KIND[m.document_type] ?? m.document_type}` : ""}
                    <div className="muted">{m.source_ref ? `${m.source_ref} · ` : ""}{size(m.bytes)}</div>
                  </td>
                  <td>
                    <span className={`badge ${tone}`}>{label}</span>
                    {m.reason && <div className="small muted" style={{ marginTop: 3 }}>{m.reason}</div>}
                  </td>
                  <td>
                    {m.encounter_id && <a className="small" style={{ whiteSpace: "nowrap" }} href={`/queue?id=${m.encounter_id}`}>Open {m.encounter_id}</a>}
                    {(m.cases ?? []).map((id) => <div key={id}><a className="small" style={{ whiteSpace: "nowrap" }} href={`/cases?id=${id}`}>Open {id}</a></div>)}
                    {!m.encounter_id && !(m.cases ?? []).length && <span className="muted small">nowhere</span>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}

export default function ConnectionsPage() {
  const [o, setO] = useState<Connections | null>(null);
  const [log, setLog] = useState<InboundLog | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [samples, setSamples] = useState<ConnectionSample[]>([]);
  const [pick, setPick] = useState("");
  const [text, setText] = useState("");
  const [read, setRead] = useState<InboundDocument | null>(null);
  const [coded, setCoded] = useState<InteropCoded | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const arrivals = useCallback(() => api.connectionReceived().then((l) => { setLog(l); setNow(Date.now()); }).catch(() => null), []);
  const refresh = useCallback(() => {
    api.connections().then(setO).catch((e) => setErr(String(e.message || e)));
    arrivals();
  }, [arrivals]);
  useEffect(() => {
    refresh();
    api.connectionSamples().then((s) => { setSamples(s); if (s[0]) { setPick(s[0].id); setText(s[0].text); } }).catch(() => null);
  }, [refresh]);
  // While a system holds a key, look for new arrivals every few seconds, and at the lines above now and then (a claim
  // delivered changes them too); stop when the tab is hidden.
  const watching = (log?.keys_in_use ?? 0) > 0;
  const total = log?.messages_total ?? 0;
  useEffect(() => {
    if (!watching) return;
    let n = 0;
    const t = setInterval(() => {
      if (document.hidden) return;
      n += 1;
      if (n % 5 === 0) refresh(); else arrivals();
    }, 4000);
    return () => clearInterval(t);
  }, [watching, refresh, arrivals]);
  useEffect(() => { if (total) api.connections().then(setO).catch(() => null); }, [total]);   // a new arrival changes the first line

  function choose(id: string) {
    const s = samples.find((x) => x.id === id);
    if (!s) return;
    setPick(id); setText(s.text); setRead(null); setCoded(null); setErr("");
  }
  async function run(code: boolean) {
    setBusy(true); setErr(""); setCoded(null);
    try {
      if (code) { const r = await api.interopCode(text); setCoded(r); setRead(r.document); } else setRead(await api.interopRead(text));
    } catch (e) { setRead(null); setErr(String((e as Error).message || e)); } finally { setBusy(false); }
  }
  const enc = coded?.encounter;

  return (
    <div className="grid" style={{ maxWidth: 1080 }}>
      <div>
        <h1>Connections</h1>
        <p className="muted" style={{ maxWidth: 760 }}>
          Where this workspace meets your other systems. Each line says what works on this server today, what waits for a
          setting, and what is not built. A line that works here does not mean your system is connected: that happens when
          its owner points it at this server.
        </p>
      </div>
      {err && <div className="err" role="alert">{err}</div>}
      {o && (
        <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
          {ORDER.filter((s) => o.counts[s]).map((s) => <span key={s} className={`badge ${STATE[s][1]}`}>{o.counts[s]} {TALLY[s]}</span>)}
        </div>
      )}
      {o && (
        <div className="conn-cols">
          <Column title="Coming in" lines={o.coming_in} />
          <Column title="Going out" lines={[...o.going_out, ...o.inside]} />
        </div>
      )}
      <Keys onChange={refresh} arrivals={log?.messages_total ?? 0} />
      <Received log={log} now={now} />
      {samples.length > 0 && (
        <div className="card grid" style={{ gap: 12 }}>
          <div>
            <h2 style={{ margin: 0 }}>Try a message here first</h2>
            <p className="muted small" style={{ margin: "4px 0 0" }}>
              Invented notes in the formats hospital systems send. The same readers handle a message that arrives with a key;
              edit the text or paste your own test message. Do not paste real patient information into a demo.
            </p>
          </div>
          <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
            {samples.map((s) => <button key={s.id} type="button" className={pick === s.id ? "primary" : ""} onClick={() => choose(s.id)}>{s.label}</button>)}
          </div>
          <textarea className="mono" rows={9} value={text} onChange={(e) => { setText(e.target.value); setRead(null); setCoded(null); }} aria-label="Message to read" spellCheck={false} />
          <div className="row" style={{ gap: 8 }}>
            <button type="button" className="primary" disabled={busy || text.trim().length < 20} onClick={() => run(false)}>Read it</button>
            <button type="button" disabled={busy || text.trim().length < 20} onClick={() => run(true)}>Read it and code it</button>
          </div>
          {read && <div><h3 style={{ margin: "0 0 6px" }}>What was read</h3><Read d={read} /></div>}
          {coded && coded.status === "route_to_person" && <div className="small"><strong>Not coded:</strong> {coded.reason}</div>}
          {coded && coded.status === "coded" && enc && (
            <div className="grid" style={{ gap: 6 }}>
              <h3 style={{ margin: 0 }}>What the coding flow did with it</h3>
              <div className="row" style={{ flexWrap: "wrap", gap: 6, alignItems: "center" }}>
                <span className={`badge ${enc.status === "finalized" ? "good" : "warn"}`}>{enc.status === "finalized" ? "Coded without a person" : "Waiting for a coder"}</span>
                {(enc.result?.codes ?? []).map((c) => <span key={c.code} className="badge" title={c.title}>{c.code}</span>)}
                {enc.encounter_id && <a className="small" href={`/queue?id=${enc.encounter_id}`}>Open {enc.encounter_id}</a>}
              </div>
              {(coded.notes ?? []).map((n, i) => <div key={i} className="small muted">{n}</div>)}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
