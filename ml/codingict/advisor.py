"""Guidance for whoever is working on an encounter: where it is on the path from note to claim, what the claim
will contain, and what to do next. Pure functions over an encounter view, so they are cheap to call on every edit.

Recommendations are suggestions from the model's own scores, the safety checks and the ICD-10-CM reference
release. They never change codes by themselves.
"""
from __future__ import annotations

from . import kgraph, refdata

STAGES = [("input", "Note in"), ("read", "Read the note"), ("rules", "Apply the guidelines"),
          ("decide", "Decide"), ("output", "Claim out")]
NEAR_MISS = 0.30       # a code the model saw but did not choose, worth a second look
LOW_CONF = 0.60        # a chosen code the model is unsure about


def _title(code: str, known: dict[str, str]) -> str:
    return known.get(code) or (refdata.search(code, 1) or [{}])[0].get("title", "") or ""


def _stage(view: dict) -> int:
    st = view.get("status")
    if st == "finalized":
        return 4
    return 3 if st == "pending_review" else 2


def journey(view: dict, codes: list[str], em: str | None) -> dict:
    """The path as a list of stages plus a plain statement of what comes out."""
    status = view.get("status")
    here = _stage(view)
    stages = [{"id": i, "label": lab, "state": "done" if n < here else "now" if n == here else "next"}
              for n, (i, lab) in enumerate(STAGES)]
    if status == "finalized" and view.get("claim"):
        cl = view["claim"]
        codes, em = [c["code"] for c in cl.get("icd10", [])], (cl.get("em") or {}).get("code")
        out = f"Final claim: {len(codes)} diagnosis code(s)" + (f" and E/M {em}" if em else "") + ", ready to hand to billing."
    else:
        out = (f"Claim when approved: {len(codes)} diagnosis code(s)" + (f" and E/M {em}" if em else "")
               + ". Billing receives the codes with the reason each was chosen, nothing else from the note.")
    return {"stages": stages, "output": {"summary": out, "icd10": codes, "em": em,
                                         "contains": ["ICD-10-CM diagnosis codes", "E/M level", "evidence for each code",
                                                      "audit trail of who decided what"]}}


def recommend(view: dict, codes: list[str], em: str | None) -> list[dict]:
    r = view.get("result") or {}
    items: list[dict] = []
    chosen = {c["code"]: c for c in r.get("codes", [])}
    known = {c["code"]: c.get("title", "") for c in r.get("codes", []) + r.get("candidates", [])}
    sel = list(dict.fromkeys(codes))

    def add(level, title, why, code=None, action=None):
        items.append({"level": level, "title": title, "why": why, "code": code, "action": action})

    # 1. Model saw it, not chosen, and the coder has not picked it
    for c in r.get("candidates", []):
        if c["code"] not in sel and c.get("confidence", 0) >= NEAR_MISS:
            add("check", f"Consider adding {c['code']}", f"{c.get('title','')}: the model gave it {round(c['confidence']*100)}% "
                "but it was not chosen. Look for support in the note.", c["code"], "add")
    # 2. Coder removed something the system had proposed with good support
    for code, c in chosen.items():
        if code not in sel and (c.get("confidence") or 1) >= 0.85:
            add("check", f"{code} was removed", "The system was confident and found evidence in the note. "
                "Add a note saying why, so the decision can be learned from.", code)
    # 3. Selected codes: weak support, no evidence, validity
    for code in sel:
        c = chosen.get(code)
        if c is None:
            add("check", f"{code} is your addition", "Not proposed by the system. Make sure the note supports it "
                "and put the supporting words in your note.", code)
        else:
            if c.get("confidence") is not None and c["confidence"] < LOW_CONF:
                add("check", f"Verify {code}", f"Only {round(c['confidence']*100)}% confidence. Read the highlighted words.", code)
            if not c.get("evidence"):
                add("check", f"{code} has no supporting words", "Nothing in the note is linked to this code.", code)
        ok = refdata.is_valid(code)
        if ok is False:
            add("act", f"{code} cannot be billed as it is", "It is missing from this ICD-10-CM release or needs more digits. "
                "Pick a more specific code.", code, "replace")
        if "." in code and code.endswith("9") and ok is not False:
            add("info", f"{code} is unspecified", "If the note says more (type, site, stage), a specific code pays better "
                "and avoids denials.", code)
    # 3b. Graph: less specific than the code tree allows, and Excludes1 clashes
    if refdata.icd10cm()[1]:
        g = kgraph.icd_graph()
        for code in sel:
            kids = kgraph.specific_children(g, code)
            if kids and not g.nodes[code].get("billable"):
                add("check", f"{code} has more specific codes", "Options: " + ", ".join(k["code"] for k in kids[:4])
                    + ". Use one if the note gives the detail.", code)
        for cf in kgraph.conflicts(g, sel):
            add("act", f"{cf['a']} and {cf['b']} cannot be reported together", "ICD-10-CM Excludes1 note: " + cf["note"] + ". Report both only if the two conditions are unrelated and the note allows it.", cf["a"])
    # 4. Negated, historical or family-history mentions
    for a in r.get("assertions") or []:
        if a["code"] in sel and a.get("status") not in (None, "affirmed"):
            add("act", f"{a['code']} may not be a current diagnosis", f"The note reads as {a['status']}. "
                "Only current, affirmed conditions are coded.", a["code"], "remove")
    # 5. Safety checks and claim edits
    for f in r.get("validation") or []:
        if f.get("severity") == "hard":
            add("act", f["message"], "Safety check that must be cleared before approving.", f.get("code"))
        elif f.get("severity") == "soft":
            add("check", f["message"], "Safety check: worth a second look.", f.get("code"))
    for f in (r.get("edits") or {}).get("findings", []):
        add("act" if f["severity"] == "deny" else "check", f["title"], f["message"])
    # 6. E/M
    if em and r.get("em", {}).get("code") and em != r["em"]["code"]:
        add("check", "E/M differs from the proposal", f"Proposed {r['em']['code']}, you have {em}. "
            "The level should follow problems, data and risk in the note.")
    if not sel:
        add("act", "No diagnosis code selected", "A claim needs at least one. Add a code or reject the encounter.")
    if not items:
        add("info", "Nothing to flag", "Every selected code has support and passes the checks. Approve when ready.")
    order = {"act": 0, "check": 1, "info": 2}
    return sorted(items, key=lambda i: order[i["level"]])


def advise(view: dict, codes: list[str] | None = None, em: str | None = None) -> dict:
    pend = view.get("pending") or {}
    r = view.get("result") or {}
    if codes is None:
        codes = list(pend.get("proposed_codes") or [c["code"] for c in r.get("codes", [])])
    if em is None:
        em = pend.get("proposed_em") or (r.get("em") or {}).get("code")
    return {"journey": journey(view, codes, em), "recommendations": recommend(view, codes, em)}
