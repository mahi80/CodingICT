"""Risk indicators on a read hospital bill: patterns a TPA reviewer looks at twice. They are prompts for a person,
never a finding of fraud or a reason to deny: each one says what was seen, why it can matter, and the innocent
explanation a reviewer should rule out first.

The share limits are illustrative defaults for a demo, not industry benchmarks; a TPA sets its own per hospital
tier and specialty (`limits=`).
"""
from __future__ import annotations

import datetime as dt
import re

from .bill_checks import _d

DEFAULT_LIMITS = {"pharmacy_share": 0.35, "consumables_share": 0.20, "investigation_share": 0.30, "round_total_min": 50000}
_ICU = re.compile(r"\b(icu|iccu|nicu|picu|hdu|intensive care|critical care)\b", re.I)
_ICU_DX = re.compile(r"\b(sepsis|septic|shock|respiratory failure|ventilat|cardiac arrest|myocardial infarction|stemi|stroke|"
                     r"dka|ketoacidosis|trauma|polytrauma|coma|burns|pancreatitis|post-?op(erative)? monitoring)\b", re.I)
_ICU_ICD = re.compile(r"^(A4[01]|R57|R65\.2|J96|I21|I46|I6[0-4]|E1[0-4]\.1|T2[0-9]|S0[6-9])")


def _share(bill: dict, cat: str) -> float:
    total = bill.get("line_total") or 0
    return (bill.get("category_totals") or {}).get(cat, 0) / total if total else 0.0


def indicators(bill: dict, limits: dict | None = None) -> list[dict]:
    L = {**DEFAULT_LIMITS, **(limits or {})}
    out: list[dict] = []

    def add(code, what, why, rule_out, level="review"):
        out.append({"code": code, "level": level, "what": what, "why": why, "rule_out_first": rule_out})

    for cat, key, why in [("pharmacy", "pharmacy_share", "medicines billed far above the stay's needs"),
                          ("consumables", "consumables_share", "consumables are a common place for padding"),
                          ("investigation", "investigation_share", "repeated or unnecessary tests")]:
        s = _share(bill, cat)
        if s > L[key]:
            add(f"{cat}_share", f"{cat.capitalize()} is {s:.0%} of the itemised bill (limit set at {L[key]:.0%}).", why,
                "a long stay, chemotherapy or an implant can legitimately push this share up")
    items = bill.get("items") or []
    icu_lines = [i for i in items if _ICU.search(i["description"])]
    clinical = (bill.get("clinical_text") or "") + " " + " ".join(bill.get("icd10_codes") or [])
    if icu_lines and not (_ICU_DX.search(clinical) or any(_ICU_ICD.match(c) for c in bill.get("icd10_codes") or [])):
        add("icu_without_icu_diagnosis", f"ICU charges ({', '.join(i['description'] for i in icu_lines)}) with no diagnosis on the bill "
            "that usually needs intensive care.", "ICU days cost several times a ward bed",
            "the diagnosis may be in the discharge summary rather than the bill")
    a, d = _d(bill.get("admission_date")), _d(bill.get("discharge_date"))
    surgery = [i for i in items if i.get("category") == "surgery"]
    if a and d and a == d and surgery:
        add("same_day_surgery", "Surgery billed on a same-day admission and discharge.",
            "day-care procedures are often on a separate list with their own limits",
            "the procedure may be on the policy's day-care list")
    if a and d and (d - a).days > 30:
        add("long_stay", f"Stay of {(d - a).days} days.", "long stays carry most of the cost and need a clinical reason on file",
            "rehabilitation or complications can justify it")
    t = bill.get("bill_total")
    if t and t >= L["round_total_min"] and abs(t - round(t, -3)) < 0.01:
        add("round_total", f"The bill total {t:,.2f} is a round number.", "estimated rather than itemised bills are often round",
            "package rates are legitimately round", level="note")
    if items and not (a and d):
        add("missing_dates", "Admission or discharge date could not be read.", "stay length drives room and ICU limits",
            "the dates may be on another page of the bill", level="note")
    return out
