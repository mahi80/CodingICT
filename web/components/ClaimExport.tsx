"use client";
import { useState } from "react";
import type { EncounterView } from "@/lib/api";

// Download a finalized claim for the billing system. The files carry only codes and the E/M service; the response
// lists what billing still has to add (patient, provider, payer, charges).
export default function ClaimExport({ view }: { view: EncounterView }) {
  const [err, setErr] = useState<string | null>(null);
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
  return (
    <div className="card">
      <h3>Send to billing</h3>
      <div className="small muted">Codes and the E/M service only. The file lists what billing still has to add.</div>
      <div className="row" style={{ marginTop: 8 }}>
        <button type="button" onClick={() => get("fhir")}>Download FHIR R4</button>
        <button type="button" onClick={() => get("x12")}>Download X12 837P segments</button>
      </div>
      {err && <div className="err" style={{ marginTop: 6 }}>{err}</div>}
    </div>
  );
}
