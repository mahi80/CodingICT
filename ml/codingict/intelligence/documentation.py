"""Documentation gaps (CDI) and neutral provider-query drafts.

Finds what the note does not say that the claim needs, and drafts a compliant query: a question with the
documented facts, every clinically reasonable option including "other" and "clinically undetermined", no leading
wording, and no mention of payment. It never edits the clinician's note and never adds a code; the provider's answer
becomes a dated addendum through the existing query flow (queries.py).

Gap kinds and when they block straight-through processing ("query") or are only advice ("advisory"):
  specificity   an unspecified code where the code set has documented alternatives (query for the high-impact
                families below, advisory otherwise)
  laterality    a body site with no right, left or bilateral (query)
  conflict      two diagnoses that cannot both be true as coded, e.g. type 1 and type 2 diabetes (query)
  uncertain     a coded diagnosis whose only support is uncertain wording (query; Guidelines IV.H)
"""
from __future__ import annotations

import re

from ..codes import ICD10

# Families where the unspecified code hides a documented clinical distinction that changes the code (acuity and type
# of heart failure, CKD stage, atrial fibrillation type, depression severity, diabetic complication detail).
HIGH_IMPACT = ("I50", "N18", "I48", "F32", "F33", "E11", "E10", "J44", "J45")
CONFLICTS = [("E10", "E11", "Type 1 and type 2 diabetes are both coded"),
             ("I10", "I12", "Essential hypertension and hypertensive kidney disease are both coded (I12 includes it)"),
             ("I10", "I11", "Essential hypertension and hypertensive heart disease are both coded (I11 includes it)"),
             ("J44", "J45", "COPD and asthma are both coded; confirm both are current diagnoses")]
UNCERTAIN = r"\b(probable|possible|possibly|suspected|rule out|r/o|likely|questionable|consistent with|concern for)\b"
SITES = r"\b(knee|hip|shoulder|ankle|wrist|elbow|eye|ear|breast|kidney|lung|foot|hand|leg|arm)\b"
SIDES = r"\b(right|left|bilateral|both|rt|lt)\b"


def _siblings(code: str) -> list[str]:
    return sorted(c for c in ICD10 if c[:3] == code[:3] and c != code and "unspecified" not in ICD10[c].title.lower())


def _query(question: str, facts: list[str], options: list[str]) -> str:
    lines = ["Clinical documentation query", "", "Documented in the record:"]
    lines += [f"  - {f}" for f in facts if f] or ["  - (see the note of this date)"]
    lines += ["", question, ""]
    lines += [f"  [ ] {o}" for o in options + ["Other (please specify)", "Clinically undetermined"]]
    lines += ["", "Please answer in an addendum to the note. This query does not suggest any answer."]
    return "\n".join(lines)


def _clause(note: str, at: int) -> str:
    start = max(note.rfind(".", 0, at), note.rfind("\n", 0, at)) + 1
    end = min([i for i in (note.find(".", at), note.find("\n", at)) if i != -1] or [len(note)])
    return note[start:end].strip()


def find_gaps(note: str, codes: list[dict]) -> list[dict]:
    """codes: [{code, evidence: [{start, end, text}]}] as the coding result has them."""
    gaps: list[dict] = []
    proposed = [c["code"] for c in codes]
    for c in codes:
        code = c["code"]
        entry = ICD10.get(code)
        ev = c.get("evidence") or []
        # Quote whole sentences from the note, not raw model spans: a span can start mid-way through the sentence
        # before it ("worsening pain. Heart failure,"). The sentence holding the span's end is the one that names it.
        facts = list(dict.fromkeys(_clause(note, max(int(e.get("end", 0)) - 1, 0)) if note and "end" in e
                                   else e.get("text", "").strip() for e in ev))[:3]
        if entry and "unspecified" in entry.title.lower():
            sibs = _siblings(code)
            if sibs:
                severity = "query" if code.startswith(HIGH_IMPACT) else "advisory"
                gaps.append({"kind": "specificity", "code": code, "severity": severity,
                             "detail": f"{code} ({entry.title}) is unspecified; the code set distinguishes "
                                       f"{len(sibs)} documented alternative(s)",
                             "query": _query(f"Can the {entry.title.lower().replace(', unspecified', '')} be further "
                                             "specified based on your clinical judgement?", facts,
                                             [ICD10[s].title for s in sibs[:6]])})
        for e in ev:
            if re.search(SITES, e.get("text", ""), re.I):
                clause = _clause(note, int(e.get("start", 0)))
                if not re.search(SIDES, clause, re.I) and not re.search(SIDES, e.get("text", ""), re.I):
                    site = re.search(SITES, e["text"], re.I).group(1).lower()
                    gaps.append({"kind": "laterality", "code": code, "severity": "query",
                                 "detail": f"The {site} is documented without a side",
                                 "query": _query(f"Which side is affected ({site})?", [clause],
                                                 ["Right", "Left", "Bilateral"])})
                    break
        for e in ev:
            clause = _clause(note, int(e.get("start", 0)))
            if re.search(UNCERTAIN, clause, re.I):
                gaps.append({"kind": "uncertain", "code": code, "severity": "query",
                             "detail": f"{code} rests on uncertain wording: \"{clause[:120]}\"",
                             "query": _query("Based on your clinical judgement, what is the status of this "
                                             "condition at this visit?", [clause],
                                             ["Confirmed diagnosis", "Ruled out", "Symptoms only, diagnosis not established"])})
                break
    for a, b, why in CONFLICTS:
        ca = [p for p in proposed if p.startswith(a)]
        cb = [p for p in proposed if p.startswith(b)]
        if ca and cb:
            gaps.append({"kind": "conflict", "code": f"{ca[0]}+{cb[0]}", "severity": "query", "detail": why,
                         "query": _query("Please clarify which of these diagnoses apply at this visit.", [],
                                         [f"{ca[0]}: {ICD10[ca[0]].title}" if ca[0] in ICD10 else ca[0],
                                          f"{cb[0]}: {ICD10[cb[0]].title}" if cb[0] in ICD10 else cb[0], "Both"])})
    return gaps
