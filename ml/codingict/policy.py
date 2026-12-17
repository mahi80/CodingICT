"""Payable estimate for an itemised Indian hospital bill, from a policy schedule the customer supplies.

This is a calculator, not an adjudicator. Every rule comes from the policy JSON you pass in (nothing is hard-coded as
"non-payable" or as a universal formula), every step records the formula and the clause it came from, and the totals can
be rebuilt by hand from the output. The insurer or TPA keeps the decision: the result is marked `estimate`.

Order of steps (fixed, and written into the result):
  1. non-payable items   lines that match the policy's own list are excluded in full
  2. room rent cap       compares the per-day rent with the cap; the room line is limited to cap x days
  3. proportionate cut   only if the policy says so: other listed categories are scaled by cap / actual rent
  4. sub-limits          a ceiling per category, if the policy sets one
  5. co-pay              a percentage of what is still payable
  6. sum insured         the final amount is capped at the sum insured (less anything already used this year)
"""
from __future__ import annotations

import re

_DAYS = re.compile(r"(\d+)\s*(?:days?|d)\b", re.I)
ADVICE = ("Estimate from the policy values supplied. Not a claim decision: policy wording, endorsements, waiting periods, "
          "network tariffs and the insurer's delegated authority are outside this calculation.")


def _r(x: float) -> float:
    return round(x + 1e-9, 2)


def _pol(p: dict) -> dict:
    out = {"sum_insured": p.get("sum_insured"), "used_sum_insured": float(p.get("used_sum_insured") or 0),
           "copay_pct": float(p.get("copay_pct") or 0), "room_rent_cap_per_day": p.get("room_rent_cap_per_day"),
           "room_rent_cap_pct_of_si": p.get("room_rent_cap_pct_of_si"), "proportionate_deduction": bool(p.get("proportionate_deduction")),
           "proportionate_categories": list(p.get("proportionate_categories") or []), "sub_limits": dict(p.get("sub_limits") or {}),
           "non_payable": list(p.get("non_payable") or []), "tax_payable": bool(p.get("tax_payable", True)),
           "source": p.get("source") or "unspecified", "version": p.get("version") or "unspecified"}
    if out["sum_insured"] is None:
        raise ValueError("policy needs sum_insured")
    out["sum_insured"] = float(out["sum_insured"])
    if not 0 <= out["copay_pct"] <= 100:
        raise ValueError("copay_pct must be between 0 and 100")
    return out


def calculate(bill: dict, policy: dict, room_days: int | None = None) -> dict:
    pol = _pol(policy)
    lines = [{"description": i["description"], "category": i["category"], "billed": float(i["amount"]), "allowed": float(i["amount"]),
              "reasons": []} for i in bill.get("items", [])]
    steps, warnings = [], []
    billed = _r(sum(l["billed"] for l in lines))

    # 1. non-payable items, from the policy's own list
    hit = 0
    for l in lines:
        for pat in pol["non_payable"]:
            if re.search(pat["match"] if isinstance(pat, dict) else pat, l["description"], re.I):
                clause = pat.get("clause", "policy non-payable list") if isinstance(pat, dict) else "policy non-payable list"
                l["reasons"].append(f"Excluded in full: {clause}")
                l["allowed"] = 0.0
                hit += 1
                break
    steps.append({"step": "non-payable items", "formula": "allowed = 0 for lines matching the policy list",
                  "clause": pol["source"], "lines_affected": hit, "allowed_after": _r(sum(l["allowed"] for l in lines))})

    # 2. room rent cap
    cap = pol["room_rent_cap_per_day"]
    if cap is None and pol["room_rent_cap_pct_of_si"] is not None:
        cap = pol["sum_insured"] * float(pol["room_rent_cap_pct_of_si"]) / 100
    ratio, rooms = 1.0, [l for l in lines if l["category"] == "room" and l["allowed"] > 0]
    if cap is not None and rooms:
        days = room_days or next((int(m.group(1)) for l in rooms for m in [_DAYS.search(l["description"])] if m), None)
        if not days:
            warnings.append("Room days could not be read from the bill, so the room rent cap was not applied. Pass room_days.")
        else:
            room_total = sum(l["allowed"] for l in rooms)
            rate = room_total / days
            if rate > cap:
                ratio = cap / rate
                for l in rooms:
                    l["allowed"] = _r(l["allowed"] * ratio)
                    l["reasons"].append(f"Room rent {rate:,.2f}/day is above the cap {cap:,.2f}/day: limited to the cap")
            steps.append({"step": "room rent cap", "formula": f"rate = room charges / days = {room_total:,.2f} / {days} = {rate:,.2f}; "
                          f"cap = {cap:,.2f}; ratio = min(1, cap / rate) = {ratio:.4f}", "clause": pol["source"], "ratio": round(ratio, 4)})

    # 3. proportionate deduction, only when the policy says so
    if pol["proportionate_deduction"] and ratio < 1:
        cats = set(pol["proportionate_categories"])
        if not cats:
            warnings.append("Policy asks for proportionate deduction but lists no categories, so none were scaled.")
        n = 0
        for l in lines:
            if l["category"] in cats and l["category"] != "room" and l["allowed"] > 0:
                l["allowed"] = _r(l["allowed"] * ratio)
                l["reasons"].append(f"Proportionate deduction x {ratio:.4f} (room rent above cap)")
                n += 1
        steps.append({"step": "proportionate deduction", "formula": f"allowed = allowed x {ratio:.4f} for categories {sorted(cats)}",
                      "clause": pol["source"], "lines_affected": n})

    # 4. sub-limits
    for cat, lim in pol["sub_limits"].items():
        group = [l for l in lines if l["category"] == cat and l["allowed"] > 0]
        tot = sum(l["allowed"] for l in group)
        if group and tot > float(lim):
            k = float(lim) / tot
            for l in group:
                l["allowed"] = _r(l["allowed"] * k)
                l["reasons"].append(f"{cat} sub-limit {float(lim):,.2f}: scaled by {k:.4f}")
            steps.append({"step": f"sub-limit: {cat}", "formula": f"allowed total {tot:,.2f} > limit {float(lim):,.2f}; scale {k:.4f}",
                          "clause": pol["source"]})

    allowed_lines = _r(sum(l["allowed"] for l in lines))
    tax = float(bill.get("tax") or 0)
    tax_allowed = _r(tax * (allowed_lines / billed)) if pol["tax_payable"] and billed else 0.0
    gross = _r(allowed_lines + tax_allowed)
    if tax:
        steps.append({"step": "tax", "formula": f"tax allowed = tax {tax:,.2f} x allowed lines / billed lines = {tax_allowed:,.2f}" if pol["tax_payable"]
                      else "tax not payable under this policy", "clause": pol["source"]})

    # 5. co-pay
    copay = _r(gross * pol["copay_pct"] / 100)
    after_copay = _r(gross - copay)
    steps.append({"step": "co-pay", "formula": f"{gross:,.2f} x {pol['copay_pct']:g}% = {copay:,.2f}", "clause": pol["source"]})

    # 6. sum insured
    available = _r(max(0.0, pol["sum_insured"] - pol["used_sum_insured"]))
    payable = _r(min(after_copay, available))
    steps.append({"step": "sum insured", "formula": f"min({after_copay:,.2f}, {pol['sum_insured']:,.2f} - {pol['used_sum_insured']:,.2f}) = {payable:,.2f}",
                  "clause": pol["source"]})

    bill_total = bill.get("bill_total")
    if bill_total is not None and abs(billed + tax - float(bill_total)) > 1:
        warnings.append(f"Lines plus tax ({billed + tax:,.2f}) differ from the bill total ({float(bill_total):,.2f}); fix the bill first.")
    return {"estimate": True, "policy": {"source": pol["source"], "version": pol["version"]}, "lines": lines, "steps": steps,
            "totals": {"billed": billed, "tax": _r(tax), "allowed_before_copay": gross, "copay": copay, "payable": payable,
                       "patient_share": _r(billed + tax - payable)},
            "warnings": warnings, "disclaimer": ADVICE}
