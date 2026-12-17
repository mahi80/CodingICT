"""IRDAI time limits on cashless claims, worked out from the claim's own events.

IRDAI master circular on health insurance (29 May 2024): a cashless request is decided within 1 hour of receipt, and
final authorisation at discharge within 3 hours of the request. Each request event starts a clock; the first decision
after it stops the clock. A query to the hospital does not stop it: the limit runs from receipt of the request, so a
query sent late still counts as late. Limits are settings per tenant (`limits=`) so a contract can set tighter ones.
"""
from __future__ import annotations

import time

LIMITS = {"preauth": 60 * 60, "enhancement": 60 * 60, "discharge": 3 * 60 * 60}
START = {"PreauthRequested": "preauth", "EnhancementRequested": "enhancement", "FinalBillSubmitted": "discharge"}
STOP = {"preauth": {"PreauthApproved", "Denied"}, "enhancement": {"EnhancementApproved", "Denied"},
        "discharge": {"Settled", "Denied"}}
LABEL = {"preauth": "Pre-auth decision", "enhancement": "Enhancement decision", "discharge": "Final authorisation"}
WARN_SHARE = 0.75  # amber once three quarters of the time is used


def clocks(events: list[dict], now: float | None = None, limits: dict | None = None) -> list[dict]:
    now = time.time() if now is None else now
    lim = {**LIMITS, **(limits or {})}
    out: list[dict] = []
    for i, e in enumerate(events):
        kind = START.get(e["kind"])
        if not kind:
            continue
        stop = next((s for s in events[i + 1:] if s["kind"] in STOP[kind]), None)
        due = e["at"] + lim[kind]
        end = stop["at"] if stop else now
        used = end - e["at"]
        if stop:
            status = "met" if stop["at"] <= due else "breached"
        elif now > due:
            status = "overdue"
        elif used >= WARN_SHARE * lim[kind]:
            status = "due_soon"
        else:
            status = "running"
        out.append({"clock": kind, "label": LABEL[kind], "started": e["at"], "due": due, "limit_minutes": lim[kind] // 60,
                    "stopped": stop["at"] if stop else None, "stopped_by": stop["kind"] if stop else None,
                    "minutes_used": round(used / 60, 1), "minutes_left": None if stop else round((due - now) / 60, 1),
                    "status": status})
    return out


def current(cl: list[dict]) -> dict | None:
    """The clock the desk is working against now, if any."""
    running = [c for c in cl if c["stopped"] is None]
    return running[-1] if running else None


def summary(all_clocks: list[list[dict]]) -> dict:
    flat = [c for cl in all_clocks for c in cl]
    done = [c for c in flat if c["stopped"] is not None]
    by = {}
    for k in LIMITS:
        d = [c for c in done if c["clock"] == k]
        by[k] = {"decided": len(d), "on_time": sum(c["status"] == "met" for c in d),
                 "open": sum(1 for c in flat if c["clock"] == k and c["stopped"] is None),
                 "overdue": sum(1 for c in flat if c["clock"] == k and c["status"] == "overdue")}
    met = sum(c["status"] == "met" for c in done)
    return {"decided": len(done), "on_time": met, "on_time_pct": round(100 * met / len(done), 1) if done else None,
            "overdue_now": sum(c["status"] == "overdue" for c in flat),
            "breached": sum(c["status"] == "breached" for c in done), "by_clock": by,
            "source": "IRDAI master circular on health insurance, 29 May 2024: 1 hour for cashless decisions, "
                      "3 hours for final authorisation at discharge"}
