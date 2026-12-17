"""Estimate explanation and policy-change simulation over past bills.

An estimate always carries inputs, clause, formula, rounding and excluded lines, and is labelled an estimate,
never a claim decision.
"""
from __future__ import annotations

import copy

from .. import policy as calc

ROUNDING = {"mode": "round half up, 2 decimals", "decimals": 2}


def _policy_of(obj) -> tuple[dict, dict]:
    if isinstance(obj, dict) and isinstance(obj.get("policy"), dict):
        meta = {k: v for k, v in obj.items() if k != "policy"}
        return obj["policy"], meta
    return obj, {}


def explain(result: dict, bill: dict, policy: dict, room_days: int | None = None,
            provenance: dict | None = None) -> dict:
    """Attach the audit inputs, rounding rule, clauses and excluded lines to a calculator result."""
    out = dict(result)
    out["estimate"] = True
    out["label"] = "estimate"
    out.setdefault("disclaimer", calc.ADVICE)
    out["inputs"] = {
        "bill_items": copy.deepcopy(bill.get("items", [])),
        "tax": bill.get("tax"),
        "room_days": room_days,
        "policy": {k: copy.deepcopy(policy.get(k)) for k in (
            "sum_insured", "used_sum_insured", "copay_pct", "room_rent_cap_per_day",
            "room_rent_cap_pct_of_si", "proportionate_deduction", "proportionate_categories",
            "sub_limits", "non_payable", "tax_payable", "source", "version") if k in policy},
    }
    out["rounding"] = dict(ROUNDING)
    out["excluded_lines"] = [
        {"description": l["description"], "category": l["category"], "billed": l["billed"],
         "allowed": l["allowed"], "reasons": list(l["reasons"])}
        for l in result.get("lines", []) if l.get("billed", 0) > 0 and l.get("allowed", 0) == 0
    ]
    out["clauses"] = {s.get("step"): s.get("clause") for s in result.get("steps", [])}
    prov = provenance if provenance is not None else policy.get("provenance")
    if prov:
        out["provenance"] = copy.deepcopy(prov)
    return out


def detailed_estimate(bill: dict, policy: dict, room_days: int | None = None,
                      provenance: dict | None = None) -> dict:
    result = calc.calculate(bill, policy, room_days)
    return explain(result, bill, policy, room_days, provenance)


def simulate(policy, bills: list[dict], baseline=None, room_days: int | None = None) -> dict:
    """Run a policy version against past bills, optionally compared with a baseline (usually the published one)."""
    cand_policy, cand_meta = _policy_of(policy)
    base_policy, base_meta = _policy_of(baseline) if baseline is not None else (None, {})
    rows = []
    base_total = 0.0
    cand_total = 0.0
    for i, bill in enumerate(bills):
        row = {"bill_id": str(bill.get("id") or bill.get("bill_id") or f"bill-{i}")}
        cand = detailed_estimate(bill, cand_policy, room_days)
        row["estimate"] = cand
        row["payable"] = cand["totals"]["payable"]
        cand_total += cand["totals"]["payable"]
        if base_policy is not None:
            base = detailed_estimate(bill, base_policy, room_days)
            row["baseline_payable"] = base["totals"]["payable"]
            row["delta"] = round(cand["totals"]["payable"] - base["totals"]["payable"] + 1e-9, 2)
            row["baseline_estimate"] = base
            base_total += base["totals"]["payable"]
        rows.append(row)
    out = {
        "estimate": True,
        "label": "estimate",
        "version": cand_meta.get("version") or cand_policy.get("version"),
        "baseline_version": (base_meta.get("version") or base_policy.get("version")) if base_policy else None,
        "bills": rows,
        "total_payable": round(cand_total + 1e-9, 2),
        "disclaimer": calc.ADVICE,
    }
    if base_policy is not None:
        out["baseline_total_payable"] = round(base_total + 1e-9, 2)
        out["total_delta"] = round(cand_total - base_total + 1e-9, 2)
    return out
