"""Weekly assurance report and monitors."""
from __future__ import annotations

import datetime as dt
import os
from collections import Counter

from . import pg
from .controls import Controls
from .store import AssuranceStore


def _week(ts: float) -> str:
    y, w, _ = dt.date.fromtimestamp(ts).isocalendar()
    return f"{y}-W{w:02d}"


def _mix(entries: list[dict]) -> Counter:
    return Counter(c.split(".")[0][:3] for e in entries for c in e["codes"])


def drift_min() -> int:
    return int(os.environ.get("CODINGICT_ASSURANCE_DRIFT_MIN", "30"))


def report(root, week: str | None = None) -> dict:
    store, controls = AssuranceStore(root), Controls(root)
    all_rev = store.entries("reverified")
    week = week or _week(dt.datetime.now().timestamp())
    rows = [e for e in all_rev if _week(e["at"]) == week]
    weeks = sorted({_week(e["at"]) for e in all_rev})
    prev = next((w for w in reversed(weeks) if w < week), None)
    prev_rows = [e for e in all_rev if prev and _week(e["at"]) == prev]
    by_rule = Counter(f["rule"] for e in rows for f in e["findings"])
    hard_by_family = Counter(f["family"] or "(claim)" for e in rows for f in e["findings"] if f["severity"] == "hard")
    drift = None
    if len(rows) >= drift_min() and len(prev_rows) >= drift_min():
        a, b = _mix(rows), _mix(prev_rows)
        ta, tb = sum(a.values()) or 1, sum(b.values()) or 1
        tvd = 0.5 * sum(abs(a[k] / ta - b[k] / tb) for k in set(a) | set(b))
        shifts = sorted(((k, round(a[k] / ta - b[k] / tb, 3)) for k in set(a) | set(b)), key=lambda x: -abs(x[1]))[:5]
        drift = {"against": prev, "total_variation": round(tvd, 3), "largest_shifts": shifts,
                 "alert": tvd > float(os.environ.get("CODINGICT_ASSURANCE_DRIFT_ALERT", "0.25"))}
    n = len(rows)
    return {"week": week, "reverified": n,
            "with_hard_findings": sum(e["hard"] > 0 for e in rows),
            "hard_rate": (sum(e["hard"] > 0 for e in rows) / n) if n else None,
            "findings_by_rule": dict(by_rule.most_common()), "hard_by_family": dict(hard_by_family.most_common()),
            "llm_disagreement_rate": (sum(e["llm_disagreed"] for e in rows) / n) if n else None,
            "code_mix_drift": drift if drift else {"note": f"needs {drift_min()} checked claims in this and the previous week"},
            "actions": [e for e in store.entries() if e["kind"] in ("demoted", "restored") and _week(e["at"]) == week],
            "controls": controls.load(), "chain": store.verify(),
            # Where the log lives and whether the database keeps the application out of it: asked of the server.
            "store": pg.separation()}
