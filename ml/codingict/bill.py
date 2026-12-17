"""Read an Indian hospital bill or TPA claim sheet from its text (after OCR or text extraction).

Rule-based and honest about it: it finds the labelled fields, itemised charges and totals, checks that the lines add
up to the stated total, and flags what it could not read. It does not decide coverage or call any payer.
"""
from __future__ import annotations

import os
import re

TPAS = ["Medi Assist", "Paramount", "Vidal", "Star Health", "HDFC ERGO", "Health India", "Raksha", "FHPL", "Family Health Plan",
        "MDIndia", "Heritage", "Safeway", "Genins", "ICICI Lombard", "Bajaj Allianz", "Niva Bupa", "Care Health", "New India Assurance"]
CATS = [("room", r"room|bed|ward|icu|iccu|nicu|nursing"), ("surgery", r"surgeon|surgery|ot |operation|anaesth|anesth|theatre"),
        ("pharmacy", r"pharmacy|medicine|drug|injection|iv fluid"), ("investigation", r"lab|pathology|x-?ray|mri|ct |scan|ecg|echo|test|investigation"),
        ("consultation", r"consult|visit|doctor|professional"), ("consumables", r"consumable|disposable|implant|stent|surgical item"),
        ("other", r".*")]
_AMT = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{2,3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)\s*$")
_DATE = r"(\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})"
_ICD = re.compile(r"\b[A-TV-Z][0-9][0-9AB](?:\.[0-9A-Z]{1,4})?\b")
TOTAL_WORDS = re.compile(r"\b(grand total|net payable|total bill|total amount|gross total|net amount|bill total)\b", re.I)


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def _label(text: str, *labels: str) -> str | None:
    for lab in labels:
        m = re.search(rf"{lab}\s*[:\-]\s*([^\n\r]+)", text, re.I)
        if m and m.group(1).strip():
            return m.group(1).strip()
    return None


def _date(text: str, *labels: str) -> str | None:
    for lab in labels:
        m = re.search(rf"{lab}[^\n\d]{{0,20}}{_DATE}", text, re.I)
        if m:
            return m.group(1)
    return None


def parse_bill(text: str) -> dict:
    items, total, gst, clinical = [], None, None, []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = _AMT.search(line)
        label = line[:m.start()].strip(" .:-|\t") if m else line
        if m and TOTAL_WORDS.search(line):
            total = _num(m.group(1))
        elif m and re.search(r"\b(gst|cgst|sgst|igst|tax)\b", line, re.I):
            gst = (gst or 0) + _num(m.group(1))
        elif m and re.search(r"\b(advance|deposit|paid|discount|co-?pay|deduct)", line, re.I):
            continue
        elif m and label and re.search(r"[A-Za-z]{3}", label) and not re.search(r"\b(sub\s*total|subtotal)\b", label, re.I) \
                and not re.search(r"\b(date|age|phone|mobile|policy|uhid|ip no|bill no|room no|patient|name|diagnos\w*|address|hospital|tpa|insurer|sex|gender)\b", label, re.I):
            cat = next(c for c, rx in CATS if re.search(rx, label, re.I))
            items.append({"description": label, "amount": _num(m.group(1)), "category": cat})
        elif not m:
            clinical.append(line)
    sums: dict[str, float] = {}
    for it in items:
        sums[it["category"]] = round(sums.get(it["category"], 0) + it["amount"], 2)
    line_total = round(sum(i["amount"] for i in items), 2)
    tpa = _label(text, "TPA", "insurance company", "insurer") or next((t for t in TPAS if t.lower() in text.lower()), None)
    findings = []
    if total is None:
        findings.append("No bill total found, so the lines could not be checked against it.")
    elif abs(line_total + (gst or 0) - total) > 1 and abs(line_total - total) > 1:
        findings.append(f"Lines add up to {line_total:,.2f}" + (f" plus tax {gst:,.2f}" if gst else "") + f", but the bill total is {total:,.2f}.")
    if not items:
        findings.append("No itemised charges were found.")
    from .bill_checks import check as _line_checks
    partial = {"items": items, "admission_date": _date(text, "date of admission", "admission date", "doa", "admitted"),
               "discharge_date": _date(text, "date of discharge", "discharge date", "dod", "discharged")}
    line_checks = _line_checks(partial)
    findings += [c["message"] for c in line_checks]
    return {"patient": _label(text, "patient name", "name of patient", "patient"), "uhid": _label(text, "uhid", "mrn", "ip no", "ip number"),
            "policy_no": _label(text, "policy no", "policy number", "policy"), "tpa_or_insurer": tpa,
            "admission_date": _date(text, "date of admission", "admission date", "doa", "admitted"),
            "discharge_date": _date(text, "date of discharge", "discharge date", "dod", "discharged"),
            "items": items, "category_totals": sums, "line_total": line_total, "tax": gst, "bill_total": total,
            "icd10_codes": sorted(set(_ICD.findall(text))), "clinical_text": "\n".join(clinical)[:6000],
            "checks": {"ok": not findings, "findings": findings, "line_checks": line_checks},
            "risk": _risk(items, sums, line_total, total, text, partial)}


def _risk(items, sums, line_total, total, text, partial) -> list[dict]:
    from .bill_risk import indicators
    clinical = "\n".join(l for l in text.splitlines() if re.search(r"diagnos|complaint|history|impression", l, re.I))
    return indicators({"items": items, "category_totals": sums, "line_total": line_total, "bill_total": total,
                       "clinical_text": clinical, "icd10_codes": sorted(set(_ICD.findall(text))), **partial})


def check_eligibility(policy_no: str, payer: str) -> dict:
    """Seam for a real eligibility call. Needs a payer or NHCX gateway and credentials, which this product does not hold."""
    url = os.environ.get("ELIGIBILITY_URL")
    if not url:
        return {"status": "not_configured", "policy_no": policy_no, "payer": payer,
                "needs": ["ELIGIBILITY_URL (payer or NHCX gateway endpoint)", "participant credentials from the gateway",
                          "payer agreement to query coverage"]}
    return {"status": "not_implemented", "detail": "A gateway URL is set, but no payer-specific request format has been added."}
