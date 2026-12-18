"use client";
import { useEffect, useState } from "react";
import { api, type EncounterView, type OutboxMessage } from "@/lib/api";

const SENT: Record<OutboxMessage["state"], string> = {
  pending: "Queued. It goes out signed within about a minute, and is tried again if the receiver is down.",
  sending: "Going out now.",
  acknowledged: "Delivered: the billing system confirmed it.",
  dead: "Not delivered: the billing system refused it or stayed down. An admin can send it again from the outbox.",
};

// A finalized claim leaves in one of two ways: a person sends it to the billing system set on this server (signed, once),
// or downloads it as a file. The files carry only codes and the E/M service; the response lists what billing still has
// to add (patient, provider, payer, charges).
export default function ClaimExport({ view }: { view: EncounterView }) {
  const [err, setErr] = useState<string | null>(null);
  const [sent, setSent] = useState<OutboxMessage | null>(null);
  const [busy, setBusy] = useState(false);
  // After a claim is queued, watch for a minute until the billing system has confirmed it or refused it.
  useEffect(() => {
    if (!sent || sent.state === "acknowledged" || sent.state === "dead") return;
    let tries = 0;
    const t = setInterval(async () => {
      tries += 1;
      const box = await api.outbox().catch(() => null);
      const m = box?.messages.find((x) => x.id === sent.id);
      if (m && m.state !== sent.state) setSent({ ...m, duplicate: sent.duplicate });
      if (tries >= 20) clearInterval(t);
    }, 3000);
    return () => clearInterval(t);
  }, [sent]);
  if (view.status !== "finalized" || !view.claim) return null;
  async function get(kind: "fhir" | "x12") {
    setErr(null);
    try {
      const r = await fetch(`/api/encounters/${view.encounter_id}/claim/${kind}`, { cache: "no-store" });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? "Could not build the file.");
      const blob = new Blob([JSON.stringify(await r.json(), null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `${view.encounter_id}-${kind === "fhir" ? "fhir-r4" : "x12-837p-fragment"}.json`;
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (e) { setErr((e as Error).message); }
  }
  async function send() {
    setErr(null); setBusy(true);
    try { setSent(await api.sendToBilling(view.encounter_id)); }
    catch (e) {
      const m = (e as Error).message;
      setErr(m.includes("BILLING_WEBHOOK_URL") ? "No billing system is connected to this server yet. An admin sets its address; the Connections page says what is missing." : m);
    } finally { setBusy(false); }
  }
  return (
    <div className="card">
      <h3>Send to billing</h3>
      <div className="small muted">Codes and the E/M service only. The file lists what billing still has to add.</div>
      <div className="row" style={{ marginTop: 8, flexWrap: "wrap" }}>
        <button type="button" className="primary" disabled={busy || !!sent} onClick={send}>Send to the billing system</button>
        <button type="button" onClick={() => get("fhir")}>Download FHIR R4</button>
        <button type="button" onClick={() => get("x12")}>Download X12 837P segments</button>
      </div>
      {sent && <div className="small" role="status" style={{ marginTop: 6 }}>{sent.duplicate ? "Already sent once; it is not sent twice. " : ""}{SENT[sent.state]}</div>}
      {err && <div className="err" style={{ marginTop: 6 }}>{err}</div>}
    </div>
  );
}
