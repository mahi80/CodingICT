"""Risk-coverage curve per cohort (specialty, payer, tier ...), with Wilson 95% bounds on selective risk.

Rows: dicts with score (router P(correct)), correct (bool), hard (bool: a rule flag forces review) and any cohort keys.
For each threshold: coverage = auto / n, selective risk = wrong among auto / auto. A cohort is only called safe at a
threshold when the upper bound is at or under the target and at least `min_auto` claims were auto-processed.
"""
from __future__ import annotations

from collections import defaultdict

from ..stp import wilson


def curve(rows: list[dict], thresholds: list[float], target: float = 0.02, min_auto: int = 30) -> list[dict]:
    n = len(rows)
    out = []
    for t in thresholds:
        auto = [r for r in rows if not r.get("hard") and r["score"] >= t]
        wrong = sum(not r["correct"] for r in auto)
        ci = wilson(wrong, len(auto)) if auto else None
        out.append({"threshold": t, "n": n, "auto": len(auto), "coverage": len(auto) / n if n else 0.0,
                    "selective_risk": wrong / len(auto) if auto else None, "risk_ci95": list(ci) if ci else None,
                    "safe": bool(ci and len(auto) >= min_auto and ci[1] <= target)})
    return out


def by_cohort(rows: list[dict], key: str, thresholds: list[float], target: float = 0.02, min_auto: int = 30) -> dict:
    groups: dict[str, list] = defaultdict(list)
    for r in rows:
        groups[str(r.get(key) or "unknown")].append(r)
    res = {}
    for g, rs in sorted(groups.items()):
        c = curve(rs, thresholds, target, min_auto)
        safe = [x for x in c if x["safe"]]
        res[g] = {"curve": c, "best_safe": max(safe, key=lambda x: x["coverage"]) if safe else None}
    return res
