"use client";

import { useState } from "react";

// The product in one picture: a clinical note with the supporting words highlighted, and the
// code each highlight produced. Hover or focus a code to see its evidence. Synthetic text.
type Part = string | { k: string; t: string };
const NOTE: Part[] = [
  "68-year-old established patient, follow-up visit. ",
  { k: "dm", t: "Type 2 diabetes" },
  " with ",
  { k: "ckd", t: "chronic kidney disease stage 3" },
  ", A1c 8.2, eGFR 48. ",
  { k: "lip", t: "Hyperlipidemia" },
  " stable on atorvastatin. Medications reconciled; ",
  { k: "em", t: "prescription drug management" },
  " for two chronic conditions. Return in three months.",
];

const CODES = [
  { k: "dm", code: "E11.22", name: "Type 2 diabetes with diabetic chronic kidney disease" },
  { k: "ckd", code: "N18.30", name: "Chronic kidney disease, stage 3 unspecified" },
  { k: "lip", code: "E78.5", name: "Hyperlipidemia, unspecified" },
  { k: "em", code: "99214", name: "Established visit, moderate complexity" },
];

export default function EvidenceNote() {
  const [on, setOn] = useState<string | null>(null);
  let i = 0;
  return (
    <figure className="evnote" data-on={on ?? undefined} aria-label="Example of a clinical note with the evidence for each code highlighted">
      <div className="evnote-paper">
        <div className="evnote-head"><span>Progress note</span><span>Synthetic example</span></div>
        <p>
          {NOTE.map((p, n) =>
            typeof p === "string" ? (
              <span key={n}>{p}</span>
            ) : (
              <mark key={n} className="mk" data-k={p.k} style={{ animationDelay: `${0.5 + 0.55 * i++}s` }}>{p.t}</mark>
            ),
          )}
        </p>
      </div>
      <ul className="evnote-codes">
        {CODES.map((c, n) => (
          <li key={c.k}>
            <button
              type="button"
              className="evcode"
              data-k={c.k}
              onMouseEnter={() => setOn(c.k)}
              onMouseLeave={() => setOn(null)}
              onFocus={() => setOn(c.k)}
              onBlur={() => setOn(null)}
              style={{ animationDelay: `${0.9 + 0.55 * n}s` }}
            >
              <b>{c.code}</b>
              <span>{c.name}</span>
            </button>
          </li>
        ))}
      </ul>
      <div className="evstate" aria-live="off">
        <span className="lamps" aria-hidden><i className="l-r" /><i className="l-a" /><i className="l-g" /></span>
        <span className="msgs">
          <span className="m1">Reading the note</span>
          <span className="m2">4 codes found, checking confidence</span>
          <span className="m3"><b>Auto-coded</b> and ready for the claim</span>
        </span>
      </div>
      <figcaption>Each code points back to the words that support it.</figcaption>
    </figure>
  );
}
