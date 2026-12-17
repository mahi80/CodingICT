"""Desk measures for cashless and reimbursement claims, worked out from the claims' own events.

Every figure says what it counts (n) so a small sample is visible. Synthetic demo claims count like any other: these
are operating measures of this desk, not market benchmarks.
"""
from __future__ import annotations


def _q(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))], 1)


def compute(claims) -> dict:
    rows = [claims.get(r["id"]) for r in claims.list()]
    n = len(rows)

    def first(ev, kinds, after=None):
        return next((e for e in ev if e["kind"] in kinds and (after is None or e["at"] >= after)), None)

    preauth_min, final_hours, settle_hours = [], [], []
    queried = enhanced = denied = appealed = overturned = 0
    pay_tries = pay_failed = paid = reconciled = 0
    for c in rows:
        ev = c["events"]
        kinds = {e["kind"] for e in ev}
        req = first(ev, {"PreauthRequested"})
        if req:
            dec = first(ev, {"PreauthApproved", "Denied"}, req["at"])
            if dec:
                preauth_min.append((dec["at"] - req["at"]) / 60)
        fb = first(ev, {"FinalBillSubmitted", "ReimbursementSubmitted"})
        if fb:
            st = first(ev, {"Settled"}, fb["at"])
            if st:
                settle_hours.append((st["at"] - fb["at"]) / 3600)
        queried += "QueryRaised" in kinds
        enhanced += "EnhancementRequested" in kinds
        denied += "Denied" in kinds
        appealed += "AppealRaised" in kinds
        overturned += any(e["kind"] == "AppealDecided" and e.get("outcome") == "overturned" for e in ev)
        pay_tries += sum(e["kind"] == "PaymentInstructed" for e in ev)
        pay_failed += sum(e["kind"] == "PaymentFailed" for e in ev)
        if c["state"] == "paid":
            paid += 1
            reconciled += bool((c.get("payment") or {}).get("reconciled"))
    pct = lambda a, b: round(100 * a / b, 1) if b else None
    cashless = sum(1 for c in rows if c.get("route", "cashless") == "cashless")
    tl = claims.timeliness()
    return {
        "claims": n, "cashless": cashless, "reimbursement": n - cashless,
        "preauth_decision_minutes": {"n": len(preauth_min), "median": _q(preauth_min, 0.5), "p90": _q(preauth_min, 0.9)},
        "bill_to_settlement_hours": {"n": len(settle_hours), "median": _q(settle_hours, 0.5), "p90": _q(settle_hours, 0.9)},
        "within_irdai_limit_pct": tl["on_time_pct"], "missed_limit": tl["breached"], "over_limit_now": tl["overdue_now"],
        "query_rate_pct": pct(queried, n), "enhancement_rate_pct": pct(enhanced, n), "denial_rate_pct": pct(denied, n),
        "appeal_overturn_pct": pct(overturned, appealed), "appeals": appealed,
        "payment_failure_pct": pct(pay_failed, pay_tries), "payments": pay_tries,
        "paid": paid, "reconciled_pct": pct(reconciled, paid),
        "by_state": {s: sum(1 for c in rows if c["state"] == s) for s in sorted({c["state"] for c in rows})},
    }
