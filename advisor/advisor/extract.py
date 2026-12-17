"""Find the terms that decide a mediclaim payout in a policy wording, with the page and sentence for each.

Rule-based on purpose: every value can be traced to a sentence the reader can check. A term not found is reported
as not found, never guessed.
"""
from __future__ import annotations

import io
import re

MONEY = r"(?:rs\.?|inr|₹)\s*([\d,]+(?:\.\d+)?)\s*(lakhs?|lacs?|crores?)?(?:\s*/-)?"
NUM = r"(\d+(?:\.\d+)?)"


def pages_from_pdf(data: bytes) -> list[str]:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    return [(p.extract_text() or "") for p in reader.pages]


def _money(n: str, unit: str | None) -> float:
    v = float(n.replace(",", ""))
    u = (unit or "").lower()
    if u.startswith(("lakh", "lac")):
        v *= 100_000
    elif u.startswith("crore"):
        v *= 10_000_000
    return v


def _months(n: str, unit: str) -> int:
    v = float(n)
    return int(round(v * 12)) if unit.lower().startswith("year") else int(round(v))


def _sentences(text: str):
    flat = re.sub(r"\s+", " ", re.sub(r"-\n(?=\w)", "", text))
    flat = re.sub(r"\b(Rs|No|Sr|Dr|viz|i\.e|e\.g|etc)\.", lambda m: m.group(1).replace(".", "") + "", flat, flags=re.I)
    for s in re.split(r"(?<=[.;])\s+(?=[A-Z(])", flat):
        s = s.strip()
        if len(s) > 8:
            yield s


PROCEDURES = {
    "cataract": r"cataract", "knee or joint replacement": r"(?:knee|hip|joint) replacement|arthroplasty",
    "hernia": r"hernia", "hysterectomy": r"hysterectomy", "angioplasty or heart surgery": r"angioplasty|cabg|bypass|cardiac surgery",
    "kidney stones": r"(?:kidney|renal|urinary) (?:stone|calcul)|lithotripsy", "piles and fistula": r"piles|haemorrhoid|hemorrhoid|fistula|fissure",
    "modern treatments (robotic, stem cell, etc.)": r"modern treatment|robotic|stem cell|immunotherapy|oral chemotherapy",
    "bariatric surgery": r"bariatric", "dialysis": r"dialysis",
}


def extract(pages: list[str]) -> dict:
    found: dict[str, dict] = {}
    sub_limits: dict[str, dict] = {}

    def put(key, value, page, quote, **extra):
        if key not in found:
            found[key] = {"value": value, "page": page, "quote": quote[:320], **extra}

    for pno, text in enumerate(pages, start=1):
        for s in _sentences(text):
            low = s.lower()
            if "sum insured" in low and "sum_insured" not in found:
                m = re.search(r"sum insured[^.]{0,60}?" + MONEY, s, re.I)
                if m:
                    put("sum_insured", _money(m.group(1), m.group(2)), pno, s)
            if re.search(r"room rent|room charges|accommodation", low):
                if re.search(r"no (?:capping|cap|limit|sub-?limit)|any room|single private (?:a/?c )?room|up to (?:the )?sum insured", low):
                    put("room_rent", {"kind": "none"}, pno, s)
                m = re.search(r"(?:room rent|room charges|accommodation)[^.]{0,160}?" + NUM + r"\s*%\s*of (?:the )?sum insured", s, re.I)
                if m:
                    put("room_rent", {"kind": "pct", "pct": float(m.group(1))}, pno, s)
                m = re.search(r"(?:room rent|room charges|accommodation)[^.]{0,160}?" + MONEY + r"\s*(?:per day|/day|a day|per diem)", s, re.I)
                if m:
                    put("room_rent", {"kind": "amount", "per_day": _money(m.group(1), m.group(2))}, pno, s)
            if re.search(r"\bicu\b|intensive care", low):
                m = re.search(NUM + r"\s*%\s*of (?:the )?sum insured", s, re.I)
                if m:
                    put("icu", {"kind": "pct", "pct": float(m.group(1))}, pno, s)
            if "proportionate" in low and re.search(r"deduct|reduc|propor", low):
                put("proportionate_deduction", True, pno, s)
            if re.search(r"co-?\s?pay", low):
                m = re.search(r"co-?\s?pay(?:ment)?[^.]{0,200}?" + NUM + r"\s*%", s, re.I) or re.search(NUM + r"\s*%[^.]{0,60}co-?\s?pay", s, re.I)
                if m:
                    age = re.search(r"(?:age[d]?|age of|above|beyond|over)\s*(\d{2})\s*(?:years)?", s, re.I)
                    zone = re.search(r"zone|city|tier", low)
                    network = re.search(r"non[- ]network", low)
                    put("copay" + ("_age" if age else "_zone" if zone else "_nonnetwork" if network else ""),
                        {"pct": float(m.group(1)), "age_from": int(age.group(1)) if age else None}, pno, s)
            if re.search(r"pre[- ]?existing", low):
                m = re.search(NUM + r"\s*(months?|years?)", s, re.I)
                if m and 6 <= _months(m.group(1), m.group(2)) <= 72:
                    put("ped_wait_months", _months(m.group(1), m.group(2)), pno, s)
            if re.search(r"(?:specified|specific|named|listed) (?:diseases?|illness(?:es)?|ailments?|conditions?|procedures?)", low):
                m = re.search(NUM + r"\s*(months?|years?)", s, re.I)
                if m:
                    put("specific_wait_months", _months(m.group(1), m.group(2)), pno, s)
            m = re.search(r"(?:first|initial)\s*(\d{2,3})\s*days|(\d{2,3})\s*days?\s*(?:waiting|from the (?:date of )?(?:commencement|inception|start))", s, re.I)
            if m and ("wait" in low or "inception" in low or "commencement" in low):
                put("initial_wait_days", int(m.group(1) or m.group(2)), pno, s)
            if "maternity" in low or "childbirth" in low or "delivery" in low:
                m = re.search(NUM + r"\s*(months?|years?)", s, re.I)
                if m and re.search(r"wait", low):
                    put("maternity_wait_months", _months(m.group(1), m.group(2)), pno, s)
                if re.search(r"not covered|excluded|exclusion", low):
                    put("maternity_excluded", True, pno, s)
            if re.search(r"consumables?|non[- ]medical (?:items|expenses)", low):
                if re.search(r"not (?:payable|covered|admissible)|excluded|exclusion|shall not", low):
                    put("consumables", {"covered": False}, pno, s)
                elif re.search(r"covered|payable|cover for|add-?on|rider", low):
                    put("consumables", {"covered": True}, pno, s)
            m = re.search(r"pre[- ]?hospitali[sz]ation[^.]{0,100}?(\d{2,3})\s*days", s, re.I)
            if m:
                put("pre_hosp_days", int(m.group(1)), pno, s)
            m = re.search(r"post[- ]?hospitali[sz]ation[^.]{0,100}?(\d{2,3})\s*days", s, re.I)
            if m:
                put("post_hosp_days", int(m.group(1)), pno, s)
            if re.search(r"restor(?:e|ation)|recharge|reinstat", low) and "sum insured" in low:
                put("restoration", True, pno, s)
            if "moratorium" in low:
                m = re.search(NUM + r"\s*(months?|years?)", s, re.I)
                put("moratorium_months", _months(m.group(1), m.group(2)) if m else True, pno, s)
            for name, pat in PROCEDURES.items():
                if name in sub_limits or not re.search(pat, low):
                    continue
                m = re.search(MONEY, s, re.I)
                p = re.search(NUM + r"\s*%\s*of (?:the )?sum insured", s, re.I)
                if (m or p) and re.search(r"limit|maximum|up to|upto|capped|restricted|per eye|per (?:policy|year)", low):
                    sub_limits[name] = {"amount": _money(m.group(1), m.group(2)) if m else None,
                                        "pct": float(p.group(1)) if p and not m else None, "page": pno, "quote": s[:320],
                                        "match": pat}
    found["sub_limits"] = sub_limits
    return found


CHECKED = ["sum_insured", "room_rent", "icu", "proportionate_deduction", "copay", "ped_wait_months", "specific_wait_months",
           "initial_wait_days", "consumables", "pre_hosp_days", "post_hosp_days", "restoration", "maternity_wait_months"]
