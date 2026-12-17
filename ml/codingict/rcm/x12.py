"""837P (005010X222A1) builder and structural validator.

Everything the claim needs comes from the caller (provider, subscriber, payer, service lines); nothing is invented.
`validate()` lists every missing or malformed field in plain words before a file is built. Passing it means the file is
well formed, not that a payer will accept it: run the clearinghouse's validator before production.
"""
from __future__ import annotations

import datetime as dt
import re

POS = {"11": "office", "02": "telehealth (not at home)", "10": "telehealth at home", "19": "off-campus outpatient hospital",
       "21": "inpatient hospital", "22": "on-campus outpatient hospital", "23": "emergency room", "12": "home"}
FREQ = {"1": "original", "7": "replacement of a prior claim", "8": "void of a prior claim"}


def npi_valid(npi: str) -> bool:
    """NPI check digit: Luhn over '80840' + the first nine digits."""
    if not re.fullmatch(r"\d{10}", npi or ""):
        return False
    digits = [int(c) for c in "80840" + npi[:9]]
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 0:
            d *= 2
            d = d - 9 if d > 9 else d
        total += d
    return (10 - total % 10) % 10 == int(npi[9])


def _clean(s) -> str:
    return re.sub(r"[~*:^]", " ", str(s or "")).strip().upper()


def _date(s) -> str:
    return dt.date.fromisoformat(str(s)[:10]).strftime("%Y%m%d")


def validate(c: dict) -> list[str]:
    issues = []
    bp, sub, payer = c.get("billing_provider") or {}, c.get("subscriber") or {}, c.get("payer") or {}
    if not npi_valid(str(bp.get("npi", ""))):
        issues.append("billing provider NPI is missing or fails the check digit")
    if not re.fullmatch(r"\d{9}", str(bp.get("tax_id", "")).replace("-", "")):
        issues.append("billing provider tax ID must be 9 digits")
    for who, a in (("billing provider", bp.get("address") or {}), ("subscriber", sub.get("address") or {})):
        if not (a.get("line") and a.get("city") and re.fullmatch(r"[A-Z]{2}", str(a.get("state", "")).upper())
                and re.fullmatch(r"\d{5}(\d{4})?", str(a.get("zip", "")))):
            issues.append(f"{who} address needs line, city, 2-letter state and a 5 or 9 digit ZIP")
    if not bp.get("name"):
        issues.append("billing provider name is missing")
    if not (sub.get("first") and sub.get("last") and sub.get("member_id")):
        issues.append("subscriber first name, last name and member ID are required")
    try:
        _date(sub.get("dob"))
    except (TypeError, ValueError):
        issues.append("subscriber date of birth is missing or not a date")
    if str(sub.get("sex", "")).upper() not in ("M", "F", "U"):
        issues.append("subscriber sex must be M, F or U")
    if not (payer.get("name") and payer.get("payer_id")):
        issues.append("payer name and payer ID are required")
    if not c.get("patient_control_number") or len(str(c["patient_control_number"])) > 20:
        issues.append("patient control number is required (up to 20 characters)")
    try:
        dos = dt.date.fromisoformat(str(c.get("service_date"))[:10])
        if dos > dt.date.today():
            issues.append("service date is in the future")
    except (TypeError, ValueError):
        issues.append("service date is missing or not a date")
    if str(c.get("place_of_service")) not in POS:
        issues.append(f"place of service must be one of {', '.join(sorted(POS))}")
    if str(c.get("frequency", "1")) not in FREQ:
        issues.append("claim frequency must be 1 (original), 7 (replacement) or 8 (void)")
    if str(c.get("frequency", "1")) in ("7", "8") and not c.get("original_payer_claim_number"):
        issues.append("a replacement or void claim needs the payer's claim number of the original")
    dx = c.get("diagnoses") or []
    if not dx:
        issues.append("at least one diagnosis is required")
    if len(dx) > 12:
        issues.append("an 837P claim holds at most 12 diagnoses")
    lines = c.get("lines") or []
    if not lines:
        issues.append("at least one service line is required")
    if len(lines) > 50:
        issues.append("an 837P claim holds at most 50 service lines")
    for i, ln in enumerate(lines, 1):
        if not re.fullmatch(r"[A-Z0-9]{5}", str(ln.get("code", "")).upper()):
            issues.append(f"line {i}: procedure code must be 5 characters")
        if not (isinstance(ln.get("charge"), (int, float)) and ln["charge"] > 0):
            issues.append(f"line {i}: charge must be more than zero")
        if not (isinstance(ln.get("units", 1), (int, float)) and ln.get("units", 1) > 0):
            issues.append(f"line {i}: units must be more than zero")
        ptr = ln.get("pointers") or [1]
        if not (1 <= len(ptr) <= 4 and all(isinstance(p, int) and 1 <= p <= len(dx) for p in ptr)):
            issues.append(f"line {i}: diagnosis pointers must be 1 to 4 numbers that point at listed diagnoses")
        if len(ln.get("modifiers") or []) > 4 or any(not re.fullmatch(r"[A-Z0-9]{2}", str(m).upper()) for m in ln.get("modifiers") or []):
            issues.append(f"line {i}: up to 4 two-character modifiers")
    return issues


def build(c: dict, control: int, sender: str = "CODINGICT", receiver: str = "CLEARINGHOUSE", test: bool = True,
          now: dt.datetime | None = None) -> str:
    issues = validate(c)
    if issues:
        raise ValueError("; ".join(issues))
    now = now or dt.datetime.now()
    bp, sub, payer = c["billing_provider"], c["subscriber"], c["payer"]
    ctrl = f"{control:09d}"
    total = round(sum(float(l["charge"]) for l in c["lines"]), 2)
    s = []
    s.append(f"ISA*00*{'':10}*00*{'':10}*ZZ*{sender:<15}*ZZ*{receiver:<15}*{now:%y%m%d}*{now:%H%M}*^*00501*{ctrl}*1*"
             f"{'T' if test else 'P'}*:")
    s.append(f"GS*HC*{sender}*{receiver}*{now:%Y%m%d}*{now:%H%M}*{control}*X*005010X222A1")
    body = [f"ST*837*0001*005010X222A1",
            f"BHT*0019*00*{_clean(c['patient_control_number'])}*{now:%Y%m%d}*{now:%H%M}*CH",
            f"NM1*41*2*{_clean(c.get('submitter_name') or bp['name'])}*****46*{_clean(sender)}",
            f"PER*IC*{_clean(c.get('contact_name') or 'BILLING OFFICE')}*TE*{re.sub(r'[^0-9]', '', str(c.get('contact_phone') or '0000000000'))}",
            f"NM1*40*2*{_clean(receiver)}*****46*{_clean(receiver)}",
            "HL*1**20*1",
            f"NM1*85*2*{_clean(bp['name'])}*****XX*{bp['npi']}",
            f"N3*{_clean(bp['address']['line'])}",
            f"N4*{_clean(bp['address']['city'])}*{bp['address']['state'].upper()}*{bp['address']['zip']}",
            f"REF*EI*{str(bp['tax_id']).replace('-', '')}",
            "HL*2*1*22*0",
            f"SBR*P*18*{_clean(sub.get('group_number', ''))}******{c.get('claim_filing_code', 'CI')}",
            f"NM1*IL*1*{_clean(sub['last'])}*{_clean(sub['first'])}****MI*{_clean(sub['member_id'])}",
            f"N3*{_clean(sub['address']['line'])}",
            f"N4*{_clean(sub['address']['city'])}*{sub['address']['state'].upper()}*{sub['address']['zip']}",
            f"DMG*D8*{_date(sub['dob'])}*{sub['sex'].upper()}",
            f"NM1*PR*2*{_clean(payer['name'])}*****PI*{_clean(payer['payer_id'])}",
            f"CLM*{_clean(c['patient_control_number'])}*{total:.2f}***{c['place_of_service']}:B:{c.get('frequency', '1')}*Y*A*Y*Y"]
    if str(c.get("frequency", "1")) in ("7", "8"):
        body.append(f"REF*F8*{_clean(c['original_payer_claim_number'])}")
    body.append("HI*" + "*".join(f"{'ABK' if i == 0 else 'ABF'}:{d.replace('.', '').upper()}" for i, d in enumerate(c["diagnoses"])))
    for i, ln in enumerate(c["lines"], 1):
        code = ":".join(["HC", str(ln["code"]).upper()] + [str(m).upper() for m in ln.get("modifiers") or []])
        ptr = ":".join(str(p) for p in (ln.get("pointers") or [1]))
        body += [f"LX*{i}", f"SV1*{code}*{float(ln['charge']):.2f}*UN*{ln.get('units', 1)}***{ptr}",
                 f"DTP*472*D8*{_date(ln.get('service_date') or c['service_date'])}"]
    body.append(f"SE*{len(body) + 1}*0001")
    s += body
    s += [f"GE*1*{control}", f"IEA*1*{ctrl}"]
    return "~\n".join(s) + "~\n"


def segments(text: str) -> list[list[str]]:
    """Split an X12 interchange into segments and elements (uses the ISA's own separators)."""
    t = text.strip()
    if not t.startswith("ISA") or len(t) < 106:
        raise ValueError("not an X12 interchange (it must start with an ISA segment)")
    elem, term = t[3], t[105]
    return [seg.strip().split(elem) for seg in t.split(term) if seg.strip()]
