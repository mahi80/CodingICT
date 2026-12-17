"""Extra deterministic policy rules: waiting periods, pre-existing disease, ICU/disease sublimits, package tariffs.

All rules read their parameters from the policy JSON; nothing is hard-coded as payable or excluded.
"""
from __future__ import annotations

import copy
import datetime as dt
import re

from .. import policy as calc
from .simulate import explain

_ICU = re.compile(r"\bicu\b|intensive care|ventilator", re.I)


def _date(value) -> dt.date | None:
    if value in (None, ""):
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value)[:10])


def _r(x: float) -> float:
    return round(x + 1e-9, 2)


def _within(start: dt.date | None, admission: dt.date | None, days: float) -> bool:
    if start is None or admission is None:
        return False
    return (admission - start).days < days


def apply_rules(bill: dict, policy: dict, *, admission_date=None, policy_start=None, history: dict | None = None,
                room_days: int | None = None) -> dict:
    """Apply extra rules then run the deterministic calculator; returns an explained estimate."""
    b = copy.deepcopy(bill)
    p = copy.deepcopy(policy)
    admission = _date(admission_date)
    start = _date(policy_start)
    extra_steps: list[dict] = []

    # Package tariffs: cap matching line charges at the package tariff.
    for tariff in p.get("package_tariffs") or []:
        pat = tariff.get("match") or tariff.get("description") or tariff.get("code")
        amount = tariff.get("tariff", tariff.get("amount"))
        if not pat or amount is None:
            continue
        hit = 0
        for line in b.get("items", []):
            if re.search(str(pat), str(line.get("description", "")), re.I) and float(line["amount"]) > float(amount):
                old = float(line["amount"])
                line["amount"] = _r(float(amount))
                hit += 1
                extra_steps.append({
                    "step": f"package tariff: {pat}",
                    "formula": f"{line['description']}: billed {old:,.2f} capped to package tariff {float(amount):,.2f}",
                    "clause": tariff.get("clause", p.get("source", "policy")),
                })
        if hit == 0:
            extra_steps.append({
                "step": f"package tariff: {pat}",
                "formula": f"no matching charge above tariff {float(amount):,.2f}",
                "clause": tariff.get("clause", p.get("source", "policy")),
            })

    # Waiting periods and pre-existing disease become explicit non-payable patterns with their own clause.
    patterns = list(p.get("non_payable") or [])
    for wp in p.get("waiting_periods") or []:
        days = wp.get("days")
        if days is None and wp.get("months") is not None:
            days = int(wp["months"]) * 30
        if days is not None and _within(start, admission, float(days)):
            patterns.append({"match": wp["match"], "clause": wp.get("clause", "waiting period")})
            extra_steps.append({
                "step": f"waiting period: {wp.get('name') or wp['match']}",
                "formula": f"admission {admission} is within {days} days of policy start {start}; matching lines excluded",
                "clause": wp.get("clause", "waiting period"),
            })
    pre = p.get("pre_existing")
    if isinstance(pre, dict) and pre:
        days = pre.get("waiting_days")
        if days is None and pre.get("waiting_months") is not None:
            days = int(pre["waiting_months"]) * 30
        if days is not None and _within(start, admission, float(days)):
            for cond in pre.get("conditions") or []:
                if history is not None and history.get(cond) is False:
                    continue
                patterns.append({"match": re.escape(cond) if not any(c in cond for c in ".*[]()") else cond,
                                 "clause": pre.get("clause", "pre-existing disease waiting period")})
            extra_steps.append({
                "step": "pre-existing disease waiting period",
                "formula": f"admission {admission} is within {days} days of policy start {start}; "
                           f"conditions {pre.get('conditions') or []} excluded when matched",
                "clause": pre.get("clause", "pre-existing disease waiting period"),
            })
    p["non_payable"] = patterns

    # ICU sublimit: scale ICU lines down to the ceiling.
    icu_limit = p.get("icu_sublimit")
    if icu_limit is not None:
        cats = set(p.get("icu_categories") or ["icu"])
        group = [l for l in b.get("items", [])
                 if l.get("category") in cats or _ICU.search(str(l.get("description", "")))]
        total = sum(float(l["amount"]) for l in group)
        if group and total > float(icu_limit):
            k = float(icu_limit) / total
            for l in group:
                old = float(l["amount"])
                l["amount"] = _r(old * k)
            extra_steps.append({
                "step": "ICU sub-limit",
                "formula": f"ICU charges {total:,.2f} > sub-limit {float(icu_limit):,.2f}; scale {k:.4f}",
                "clause": p.get("icu_sublimit_clause", p.get("source", "policy")),
            })

    # Disease sublimits: cap total charges matching each condition.
    for sub in p.get("disease_sublimits") or []:
        pat, limit = sub.get("match"), sub.get("limit")
        if not pat or limit is None:
            continue
        group = [l for l in b.get("items", []) if re.search(str(pat), str(l.get("description", "")), re.I)]
        total = sum(float(l["amount"]) for l in group)
        if group and total > float(limit):
            k = float(limit) / total
            for l in group:
                l["amount"] = _r(float(l["amount"]) * k)
            extra_steps.append({
                "step": f"disease sub-limit: {pat}",
                "formula": f"matching charges {total:,.2f} > sub-limit {float(limit):,.2f}; scale {k:.4f}",
                "clause": sub.get("clause", p.get("source", "policy")),
            })

    result = calc.calculate(b, p, room_days)
    result["steps"] = extra_steps + list(result.get("steps", []))
    out = explain(result, bill, policy, room_days)
    out["extra_steps"] = extra_steps
    return out
