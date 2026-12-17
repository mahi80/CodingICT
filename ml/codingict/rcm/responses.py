"""Read what comes back from the clearinghouse and payer: 999 (file accepted?), 277CA (claim accepted into the payer's
system?) and 835 (what was paid, adjusted and why). Each parser returns plain records keyed by the patient control
number, so they can be matched to the claims they answer."""
from __future__ import annotations

from .x12 import segments

# 277CA claim status category codes: A1/A2 acknowledged/accepted; A3/A6/A7/A8 returned or rejected
ACCEPTED_277 = {"A1", "A2", "A5"}
REJECTED_277 = {"A3", "A4", "A6", "A7", "A8"}
CLP_STATUS = {"1": "processed as primary", "2": "processed as secondary", "3": "processed as tertiary", "4": "denied",
              "19": "processed as primary, forwarded", "20": "processed as secondary, forwarded", "22": "reversal of previous payment"}


def kind_of(text: str) -> str:
    for s in segments(text):
        if s[0] == "ST":
            return s[1]
    raise ValueError("no ST segment found")


def parse_999(text: str) -> dict:
    sets, cur, overall = [], None, None
    for s in segments(text):
        if s[0] == "AK2":
            cur = {"control": s[2] if len(s) > 2 else None, "errors": [], "status": None}
            sets.append(cur)
        elif s[0] == "IK3" and cur is not None:
            cur["errors"].append({"segment": s[1] if len(s) > 1 else "", "position": s[2] if len(s) > 2 else "",
                                  "code": s[4] if len(s) > 4 else ""})
        elif s[0] == "IK4" and cur is not None:
            cur["errors"].append({"element": s[1] if len(s) > 1 else "", "code": s[3] if len(s) > 3 else ""})
        elif s[0] == "IK5" and cur is not None:
            cur["status"] = s[1]
        elif s[0] == "AK9":
            overall = s[1]
    accepted = overall in ("A", "E")
    return {"type": "999", "accepted": accepted, "status": overall, "with_errors": overall == "E", "sets": sets}


def parse_277ca(text: str) -> dict:
    claims, cur = [], None
    for s in segments(text):
        if s[0] == "TRN" and len(s) > 2 and s[1] == "2":
            cur = {"pcn": s[2], "statuses": [], "payer_claim_number": None}
            claims.append(cur)
        elif s[0] == "STC" and cur is not None:
            cat = s[1].split(":")
            cur["statuses"].append({"category": cat[0], "code": cat[1] if len(cat) > 1 else None,
                                    "amount": s[4] if len(s) > 4 else None})
        elif s[0] == "REF" and cur is not None and len(s) > 2 and s[1] == "1K":
            cur["payer_claim_number"] = s[2]
    for c in claims:
        cats = {x["category"] for x in c["statuses"]}
        c["accepted"] = bool(cats & ACCEPTED_277) and not (cats & REJECTED_277)
    return {"type": "277CA", "claims": claims}


def parse_835(text: str) -> dict:
    out = {"type": "835", "payment": None, "trace": None, "paid_on": None, "claims": [], "provider_adjustments": []}
    cur, line = None, None
    for s in segments(text):
        tag = s[0]
        if tag == "BPR":
            out["payment"] = float(s[2]) if len(s) > 2 and s[2] else 0.0
            out["paid_on"] = s[16] if len(s) > 16 else None
        elif tag == "TRN" and len(s) > 2:
            out["trace"] = s[2]
        elif tag == "CLP":
            cur = {"pcn": s[1], "status": s[2], "status_text": CLP_STATUS.get(s[2], s[2]), "charge": float(s[3] or 0),
                   "paid": float(s[4] or 0), "patient_responsibility": float(s[5]) if len(s) > 5 and s[5] else 0.0,
                   "payer_claim_number": s[7] if len(s) > 7 else None, "adjustments": [], "lines": []}
            out["claims"].append(cur)
            line = None
        elif tag == "SVC" and cur is not None:
            line = {"code": s[1].split(":")[1] if ":" in s[1] else s[1], "charge": float(s[2] or 0),
                    "paid": float(s[3] or 0) if len(s) > 3 and s[3] else 0.0, "adjustments": []}
            cur["lines"].append(line)
        elif tag == "CAS" and cur is not None:
            group = s[1]
            for i in range(2, len(s) - 1, 3):
                if s[i]:
                    adj = {"group": group, "reason": s[i], "amount": float(s[i + 1] or 0)}
                    (line["adjustments"] if line is not None else cur["adjustments"]).append(adj)
        elif tag == "PLB":
            out["provider_adjustments"].append(s[1:])
    return out


def parse(text: str) -> dict:
    k = kind_of(text)
    if k == "999":
        return parse_999(text)
    if k == "277":
        return parse_277ca(text)
    if k == "835":
        return parse_835(text)
    raise ValueError(f"transaction set {k} is not handled here (999, 277CA and 835 are)")
