"""Risk-coverage curves with Wilson intervals, overall and per specialty / payer / cohort."""
from __future__ import annotations

from collections import defaultdict

from ..stp import wilson

DEFAULT_THRESHOLDS = tuple(round(i / 10, 1) for i in range(11))


def _groups(rows: list[dict], by) -> dict[tuple, list[dict]]:
    dims = () if by is None else ((by,) if isinstance(by, str) else tuple(by))
    out: dict[tuple, list[dict]] = {}
    for r in rows:
        key = tuple(str(r.get(d, "")) for d in dims)
        out.setdefault(key, []).append(r)
    return out


def curve(rows: list[dict], by=None, thresholds=DEFAULT_THRESHOLDS, target: float = 0.02, min_auto: int = 30) -> list[dict]:
    """Return one table row per (group, threshold).

    Each input row needs `score` and `correct`; grouping dimensions such as `specialty` and `payer` are read
    from the same dict. `selective_risk` is wrong claims among rows with score >= threshold, with a 95% Wilson
    interval. A threshold with no selected rows has None coverage/risk rather than an invented zero.
    Hard rows (`hard: True`, a rule flag forces review) are never auto-processed.
    Passing a numeric list as the second positional argument is the overall-curve shorthand.
    """
    if by is not None and not isinstance(by, str):
        seq = tuple(by)
        if seq and all(isinstance(x, (int, float)) for x in seq):
            if thresholds is DEFAULT_THRESHOLDS:
                thresholds = seq
            by = None
    dims = () if by is None else ((by,) if isinstance(by, str) else tuple(by))
    rows = list(rows)
    table = []
    for key, group in sorted(_groups(rows, by).items()):
        n = len(group)
        for t in thresholds:
            sel = [r for r in group if not r.get("hard") and float(r["score"]) >= float(t)]
            k = len(sel)
            wrong = sum(1 for r in sel if not r["correct"])
            ci = wilson(wrong, k)
            safe = bool(ci and k >= min_auto and ci[1] <= target)
            table.append({
                "group": {d: v for d, v in zip(dims, key)},
                "threshold": float(t), "n": n, "auto": k,
                "coverage": (k / n) if n else None,
                "selective_risk": (wrong / k) if k else None,
                "errors": wrong,
                "ci95": list(ci) if ci else None,
                "risk_ci95": list(ci) if ci else None,
                "safe": safe,
            })
    return table


def by_cohort(rows: list[dict], key: str, thresholds: list[float], target: float = 0.02, min_auto: int = 30) -> dict:
    groups: dict[str, list] = defaultdict(list)
    for r in rows:
        groups[str(r.get(key) or "unknown")].append(r)
    res = {}
    for g, rs in sorted(groups.items()):
        c = curve(rs, thresholds, target=target, min_auto=min_auto)
        safe = [x for x in c if x["safe"]]
        res[g] = {"curve": c, "best_safe": max(safe, key=lambda x: x["coverage"]) if safe else None}
    return res
