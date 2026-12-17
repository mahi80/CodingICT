"""Waiting-period and pre-existing-disease check at pre-authorisation.

Reads the same policy fields the policy rules use (`waiting_periods`, `pre_existing`) but only reports: the medical
officer decides. Approving while a waiting period is not served needs a written note.
"""
from __future__ import annotations

import datetime as dt
import re


def _date(v) -> dt.date | None:
    if v in (None, ""):
        return None
    return v if isinstance(v, dt.date) else dt.date.fromisoformat(str(v)[:10])


def _days(rule: dict, d: str, m: str) -> int | None:
    if rule.get(d) is not None:
        return int(rule[d])
    if rule.get(m) is not None:
        return int(rule[m]) * 30
    return None


def check(policy: dict, diagnosis: str, policy_start=None, admission=None, declared: list[str] | None = None) -> dict:
    start = _date(policy_start or policy.get("policy_start"))
    adm = _date(admission) or dt.date.today()
    text = diagnosis or ""
    findings: list[dict] = []

    def add(name, clause, days, matched):
        if start is None:
            status, why = "unknown", f"{name} matches the diagnosis, but the policy start date is missing"
        else:
            served = (adm - start).days
            status = "not_served" if served < days else "served"
            why = (f"{name}: {served} of {days} days served since policy start {start}" if status == "not_served"
                   else f"{name}: {days}-day wait served ({served} days since policy start {start})")
        findings.append({"rule": name, "clause": clause, "days": days, "matched": matched, "status": status, "detail": why})

    for wp in policy.get("waiting_periods") or []:
        days = _days(wp, "days", "months")
        pat = wp.get("match")
        if days is None or not pat:
            continue
        m = re.search(str(pat), text, re.I)
        if m:
            add(wp.get("name") or f"waiting period ({pat})", wp.get("clause", "waiting period"), days, m.group(0))
    pre = policy.get("pre_existing") or {}
    days = _days(pre, "waiting_days", "waiting_months") if isinstance(pre, dict) else None
    if days is not None:
        conds = list(pre.get("conditions") or []) + list(declared or [])
        for cond in dict.fromkeys(conds):
            m = re.search(re.escape(cond), text, re.I)
            if m:
                add(f"pre-existing disease: {cond}", pre.get("clause", "pre-existing disease waiting period"), days, m.group(0))
    blocking = [f for f in findings if f["status"] == "not_served"]
    return {"findings": findings, "blocking": bool(blocking),
            "needs_start_date": any(f["status"] == "unknown" for f in findings),
            "advice": ("A waiting period is not served: deny citing the clause, or approve with a written reason."
                       if blocking else "No waiting period blocks this request." if findings or start
                       else "The policy lists no waiting period that matches this diagnosis.")}
