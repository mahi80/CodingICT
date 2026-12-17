"""Document class by weighted cue phrases. Transparent on purpose: every decision lists the cues it used, and a
low margin between the top two classes sends the document to a person rather than guessing."""
from __future__ import annotations

import re

CUES: dict[str, list[tuple[str, float]]] = {
    "clinical_note": [(r"chief complaint", 3), (r"\bhpi\b|history of present illness", 3), (r"assessment and plan|assessment:", 3),
                      (r"review of systems|\bros\b", 1.5), (r"vitals?:", 1), (r"visit type", 2), (r"physical exam", 1.5)],
    "discharge_summary": [(r"discharge summary", 5), (r"date of discharge|discharged on", 2), (r"hospital course", 4),
                          (r"condition at discharge|discharge medications", 3)],
    "invoice": [(r"\b(bill|invoice)\b", 2), (r"room rent", 3), (r"\btotal\b|net amount|amount payable", 2),
                (r"gst|tax", 1), (r"\b\d{1,3}(,\d{2,3})+\.\d{2}\b", 2), (r"uhid|tpa", 2)],
    "policy": [(r"sum insured", 4), (r"policy (schedule|wording)", 4), (r"exclusions?", 2), (r"co-?pay", 2),
               (r"waiting period", 3), (r"sub-?limit", 2)],
    "prescription": [(r"\brx\b|prescription", 3), (r"\b(tab|cap|syp)\.?\s", 2), (r"\b(od|bd|tds|qid|bid|tid)\b", 2),
                     (r"\d+\s?mg\b", 1)],
    "lab_report": [(r"reference (range|interval)", 4), (r"specimen|sample collected", 2), (r"\b(hba1c|hemoglobin|creatinine|egfr)\b", 1.5),
                   (r"\bunits?\b|mg/dl|mmol/l", 1)],
    "authorisation": [(r"pre-?auth(ori[sz]ation)?", 5), (r"cashless", 3), (r"approved amount|authori[sz]ed amount", 3),
                      (r"enhancement", 2)],
}
_RX = {k: [(re.compile(p, re.I), w) for p, w in v] for k, v in CUES.items()}


def classify(text: str, min_score: float = 4.0, min_margin: float = 2.0) -> dict:
    scores, hits = {}, {}
    for k, cues in _RX.items():
        found = [(rx.pattern, w) for rx, w in cues if rx.search(text or "")]
        scores[k], hits[k] = sum(w for _, w in found), [p for p, _ in found]
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    (top, s1), (second, s2) = ranked[0], ranked[1]
    sure = s1 >= min_score and s1 - s2 >= min_margin
    return {"label": top if s1 > 0 else "unknown", "score": s1, "runner_up": second, "margin": s1 - s2, "confident": sure,
            "cues": hits[top], "scores": scores}
