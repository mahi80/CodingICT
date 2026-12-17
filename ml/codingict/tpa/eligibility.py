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


def coverage(policy: dict, patient: str, admission=None, member_id: str | None = None) -> dict:
    """Is the policy in force on the admission date, and is this patient a member of it?

    Reads `policy_start`, `policy_end`, `status` and `members` ([{name, member_id}]) from the policy. A missing value
    is reported as not checked, never assumed true or false.
    """
    adm = _date(admission) or dt.date.today()
    start, end = _date(policy.get("policy_start")), _date(policy.get("policy_end"))
    findings, blocking = [], False

    def add(rule, status, detail):
        nonlocal blocking
        findings.append({"rule": rule, "status": status, "detail": detail, "clause": "policy schedule"})
        blocking = blocking or status == "fails"

    status = (policy.get("status") or "").lower()
    if status:
        add("policy status", "passes" if status == "active" else "fails", f"policy status is '{status}'")
    else:
        add("policy status", "not_checked", "the policy does not state its status")
    if start and end:
        ok = start <= adm <= end
        add("cover period", "passes" if ok else "fails",
            f"admission {adm} is {'within' if ok else 'outside'} the cover period {start} to {end}")
    else:
        add("cover period", "not_checked", "policy start or end date missing")
    members = policy.get("members")
    if members:
        key = " ".join(re.sub(r"[^a-z ]", " ", (patient or "").lower()).split())
        hit = next((m for m in members if (member_id and m.get("member_id") == member_id)
                    or " ".join(re.sub(r"[^a-z ]", " ", str(m.get("name", "")).lower()).split()) == key), None)
        add("member", "passes" if hit else "fails",
            f"{patient} is {'member ' + str(hit.get('member_id')) if hit else 'not listed as a member'} of this policy")
    else:
        add("member", "not_checked", "the policy lists no members")
    si_left = float(policy.get("sum_insured") or 0) - float(policy.get("used_sum_insured") or 0)
    add("sum insured left", "passes" if si_left > 0 else "fails", f"{si_left:,.2f} of the sum insured is left")
    return {"findings": findings, "blocking": blocking,
            "advice": "Coverage check failed: deny citing the schedule, or write why you approve." if blocking
            else "Policy in force and member matched." if all(f["status"] == "passes" for f in findings)
            else "Some coverage details could not be checked; confirm them with the insurer."}
