"""Drift monitoring: has what comes in, or how the system and the coders answer it, moved away from what it was?

The last `recent` days (default 7) are compared with the `baseline` days before them (default 28), on what each
encounter already records, so nothing is re-run:

    router_confidence  the router's P(correct) scores            PSI          watch 0.10, alert 0.25
    auto_rate          share finalised with no person            points       watch 5,    alert 10
    override_rate      share of coder decisions that changed     points       watch 5,    alert 10
                       or queried the proposal
    specialty_mix      which specialties the notes come from     total var.   watch 0.15, alert 0.25
    code_mix           ICD-10-CM categories proposed             total var.   watch 0.15, alert 0.25
    codes_per_claim    codes proposed per encounter              % change     watch 20,   alert 35

PSI (population stability index) bands are the ones used for credit and clinical scoring models: under 0.1 stable,
0.1 to 0.25 a moderate shift, over 0.25 a large one. A signal is only judged when both windows hold at least
CODINGICT_DRIFT_MIN encounters (30; 20 coder decisions for the override rate); otherwise it says how many it has.

Drift is a reason to look, not a verdict: a new clinic going live moves the specialty mix and is fine. An alert
goes to the operations alerts (ops_alerts.py) for a person to look at and close; nothing is paused by drift alone.
Settings: CODINGICT_DRIFT_DAYS ("7,28"), CODINGICT_DRIFT_MIN (30).
"""
from __future__ import annotations

import json
import math
import os
import time
from collections import Counter

BINS = [i / 10 for i in range(11)]
_ORDER = {"not_enough": 0, "ok": 1, "watch": 2, "alert": 3}


def _days() -> tuple[float, float]:
    try:
        a, b = (float(x) for x in os.environ.get("CODINGICT_DRIFT_DAYS", "7,28").split(","))
        return max(1.0, a), max(1.0, b)
    except ValueError:
        return 7.0, 28.0


def _min() -> int:
    try:
        return max(5, int(os.environ.get("CODINGICT_DRIFT_MIN", "30")))
    except ValueError:
        return 30


def psi(recent: list[float], baseline: list[float]) -> float:
    def shares(xs):
        c = Counter(min(int(max(0.0, min(1.0, x)) * 10), 9) for x in xs)
        return [max(c[i] / len(xs), 1e-4) for i in range(10)]
    r, b = shares(recent), shares(baseline)
    return sum((ri - bi) * math.log(ri / bi) for ri, bi in zip(r, b))


def tvd(recent: Counter, baseline: Counter) -> float:
    tr, tb = sum(recent.values()) or 1, sum(baseline.values()) or 1
    return 0.5 * sum(abs(recent[k] / tr - baseline[k] / tb) for k in set(recent) | set(baseline))


def _status(value: float, watch: float, alert: float) -> str:
    v = abs(value)
    return "alert" if v >= alert else "watch" if v >= watch else "ok"


def _shifts(recent: Counter, baseline: Counter, n: int = 3) -> list[tuple[str, float]]:
    tr, tb = sum(recent.values()) or 1, sum(baseline.values()) or 1
    out = [(k, round(recent[k] / tr - baseline[k] / tb, 3)) for k in set(recent) | set(baseline)]
    return sorted(out, key=lambda x: -abs(x[1]))[:n]


def _rows(ws, since: float) -> tuple[list[tuple], list[tuple]]:
    """(coding results, coder decisions) since a time, for this workspace's tenant only."""
    rows = ws.conn.execute(
        "SELECT occurred_at, event_type, payload FROM events WHERE tenant_id=? AND occurred_at>=? AND event_type IN "
        "('CodingValidationCompleted','HumanReviewCompleted') ORDER BY occurred_at", (ws.tenant, since)).fetchall()
    coded, decided = [], []
    for at, kind, payload in rows[:200_000]:
        try:
            p = json.loads(payload) if isinstance(payload, str) else (payload or {})
        except ValueError:
            continue
        (coded if kind == "CodingValidationCompleted" else decided).append((at, p))
    return coded, decided


def _specialties(ws, since: float) -> list[tuple[float, str]]:
    return [(r[0], r[1] or "unknown") for r in ws.conn.execute(
        "SELECT created, specialty FROM encounters WHERE tenant_id=? AND created>=?", (ws.tenant, since)).fetchall()]


def measure(ws, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    recent_days, base_days = _days()
    cut = now - recent_days * 86400
    start = cut - base_days * 86400
    coded, decided = _rows(ws, start)
    specs = _specialties(ws, start)
    need = _min()

    def split(items):
        return [p for at, p in items if at >= cut], [p for at, p in items if at < cut]

    c_new, c_old = split(coded)
    d_new, d_old = split([(at, p) for at, p in decided if p.get("action") in ("approve", "edit", "reject")])
    s_new, s_old = split(specs)
    signals = []

    def add(key, label, measure_name, value, watch, alert, n_new, n_old, detail, minimum=need):
        if n_new < minimum or n_old < minimum:
            signals.append({"key": key, "label": label, "status": "not_enough", "n_recent": n_new, "n_baseline": n_old,
                            "detail": f"needs {minimum} in each window; has {n_new} recent and {n_old} before"})
            return
        signals.append({"key": key, "label": label, "measure": measure_name, "value": round(value, 3), "watch": watch,
                        "alert": alert, "status": _status(value, watch, alert), "n_recent": n_new, "n_baseline": n_old,
                        "detail": detail})

    scores_new = [float(p["router_score"]) for p in c_new if p.get("router_score") is not None]
    scores_old = [float(p["router_score"]) for p in c_old if p.get("router_score") is not None]
    if scores_new and scores_old:
        v = psi(scores_new, scores_old)
        detail = (f"mean confidence {sum(scores_new) / len(scores_new):.2f} now, "
                  f"{sum(scores_old) / len(scores_old):.2f} before")
    else:
        v, detail = 0.0, ""
    add("router_confidence", "Router confidence", "PSI", v, 0.10, 0.25, len(scores_new), len(scores_old), detail)

    def share(items, pred):
        return 100.0 * sum(1 for p in items if pred(p)) / len(items) if items else 0.0
    a_new, a_old = share(c_new, lambda p: p.get("decision") == "auto"), share(c_old, lambda p: p.get("decision") == "auto")
    add("auto_rate", "Finalised with no person", "points", a_new - a_old, 5, 10, len(c_new), len(c_old),
        f"{a_new:.0f}% now, {a_old:.0f}% before")

    o_new = share(d_new, lambda p: p.get("action") in ("edit", "reject"))
    o_old = share(d_old, lambda p: p.get("action") in ("edit", "reject"))
    add("override_rate", "Coders changed or queried the proposal", "points", o_new - o_old, 5, 10, len(d_new), len(d_old),
        f"{o_new:.0f}% of decisions now, {o_old:.0f}% before", minimum=max(5, need * 2 // 3))

    sp_new, sp_old = Counter(s_new), Counter(s_old)
    add("specialty_mix", "Specialty mix", "total variation", tvd(sp_new, sp_old), 0.15, 0.25, len(s_new), len(s_old),
        "largest moves: " + ", ".join(f"{k} {d:+.0%}" for k, d in _shifts(sp_new, sp_old)))

    cm_new = Counter(c.split(".")[0][:3] for p in c_new for c in p.get("codes") or [])
    cm_old = Counter(c.split(".")[0][:3] for p in c_old for c in p.get("codes") or [])
    add("code_mix", "Diagnosis categories proposed", "total variation", tvd(cm_new, cm_old), 0.15, 0.25,
        len(c_new), len(c_old), "largest moves: " + ", ".join(f"{k} {d:+.0%}" for k, d in _shifts(cm_new, cm_old)))

    n_new = [len(p.get("codes") or []) for p in c_new]
    n_old = [len(p.get("codes") or []) for p in c_old]
    m_new = sum(n_new) / len(n_new) if n_new else 0.0
    m_old = sum(n_old) / len(n_old) if n_old else 0.0
    add("codes_per_claim", "Codes per encounter", "% change", 100.0 * (m_new - m_old) / m_old if m_old else 0.0, 20, 35,
        len(n_new), len(n_old), f"{m_new:.1f} now, {m_old:.1f} before")

    judged = [s["status"] for s in signals]
    overall = max(judged, key=lambda s: _ORDER[s]) if judged else "not_enough"
    return {"status": overall, "signals": signals, "recent_days": recent_days, "baseline_days": base_days,
            "recent_from": cut, "baseline_from": start, "measured_at": now,
            "note": "Drift is a reason to look, not a verdict; nothing is paused by drift alone."}


def check(ws, now: float | None = None) -> dict:
    """Measure, and raise an operations alert for each signal at its alert level. Never raises."""
    from . import ops_alerts
    try:
        out = measure(ws, now)
    except Exception as e:  # noqa: BLE001 - monitoring must never take the worker down
        return {"status": "error", "error": type(e).__name__}
    for s in out["signals"]:
        if s["status"] == "alert":
            ops_alerts.raise_alert(ws.root, f"drift.{s['key']}", "warning", f"Drift: {s['label']}",
                                   f"{s['measure']} {s['value']} (alert at {s['alert']}): {s['detail']}. "
                                   f"Last {out['recent_days']:g} days against the {out['baseline_days']:g} before.",
                                   "drift")
    return out
