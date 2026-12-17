"""Straight-through-processing (STP) report: coverage, selective risk and false-accept rate, per risk tier.

Definitions (Blueprint v2, section 14):
  coverage          auto-processed claims / all claims
  selective risk    wrong claims among the auto-processed ones / auto-processed claims
  false-accept rate wrong claims that were auto-processed / all wrong claims
A single overall number can hide a bad tier, so each is also reported per risk tier. A tier "meets" the target only when the
upper end of a 95% Wilson interval is under it: a clean result on a handful of claims proves nothing. The tier rule below is
simple and written out; it is a starting point to agree with coding governance, not a validated risk model.
"""
from __future__ import annotations

import math

import numpy as np

TARGET_SELECTIVE_RISK = 0.02
MIN_AUTO_FOR_PROOF = 30
HIGH_EM = {"99205", "99215"}
MID_EM = {"99204", "99214"}


def tier_of(codes: list[str], em: str | None, flags: list[str]) -> str:
    """high: any hard rule flag, 5+ codes or a high-complexity visit; medium: 3-4 codes or a moderate visit; else low."""
    if flags or len(codes) >= 5 or em in HIGH_EM:
        return "high"
    if len(codes) >= 3 or em in MID_EM:
        return "medium"
    return "low"


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    r = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (c - r) / d), min(1.0, (c + r) / d)


def _row(auto: np.ndarray, correct: np.ndarray, target: float) -> dict:
    n, n_auto = int(len(auto)), int(auto.sum())
    wrong = ~correct
    errors_auto = int((auto & wrong).sum())
    ci = wilson(errors_auto, n_auto)
    risk = errors_auto / n_auto if n_auto else None
    if n_auto == 0:
        verdict = "no auto-processed claims"
    elif ci and ci[1] <= target and n_auto >= MIN_AUTO_FOR_PROOF:
        verdict = "meets target"
    elif risk is not None and risk <= target:
        verdict = "unproven: too few claims to be sure"
    else:
        verdict = "above target"
    return {"n": n, "auto": n_auto, "coverage": n_auto / n if n else None, "selective_risk": risk,
            "selective_risk_ci95": list(ci) if ci else None, "errors_auto_processed": errors_auto,
            "false_accept_rate": errors_auto / int(wrong.sum()) if wrong.any() else None, "wrong_total": int(wrong.sum()),
            "verdict": verdict}


def best_threshold(scores: np.ndarray, hard: np.ndarray, correct: np.ndarray, target: float) -> dict | None:
    """Lowest score cut-off (most coverage) whose selective risk is within target, with enough claims to mean something."""
    best = None
    for t in np.linspace(0, 1, 101):
        m = (scores >= t) & ~hard
        if m.sum() < MIN_AUTO_FOR_PROOF:
            continue
        risk = float((~correct[m]).mean())
        if risk <= target:
            best = {"threshold": round(float(t), 2), "coverage": float(m.mean()), "selective_risk": risk, "auto": int(m.sum())}
            break
    return best


def build(encs: list, assembled: list[dict], scores: np.ndarray, hard: np.ndarray, correct: np.ndarray, threshold: float,
          target: float = TARGET_SELECTIVE_RISK) -> dict:
    auto = (scores >= threshold) & ~hard
    tiers = np.array([tier_of(a["rules"].codes, a["em"], list(a["rules"].flags)) for a in assembled])
    out = {"target_selective_risk": target, "min_auto_for_proof": MIN_AUTO_FOR_PROOF, "threshold": float(threshold),
           "overall": _row(auto, correct, target),
           "tiers": {t: _row(auto[tiers == t], correct[tiers == t], target) for t in ("low", "medium", "high") if (tiers == t).any()},
           "tier_rule": {"high": "any hard rule flag, 5 or more codes, or E/M 99205/99215",
                         "medium": "3 or 4 codes, or E/M 99204/99214", "low": "everything else"},
           "threshold_for_target": {}}
    for t in ("low", "medium", "high"):
        m = tiers == t
        if m.any():
            out["threshold_for_target"][t] = best_threshold(scores[m], hard[m], correct[m], target)
    out["threshold_for_target"]["overall"] = best_threshold(scores, hard, correct, target)
    return out


def for_model(ws, name: str | None, target: float = TARGET_SELECTIVE_RISK) -> dict:
    """Compute the report from a saved model's own held-out test file and store it in that model's report.json."""
    import json

    from .synth import load_jsonl
    from .train import claim_correct
    n = ws.resolve(name)
    mdir = ws.model_dir(n)
    pipe = ws.pipeline(n)
    test = load_jsonl(mdir / "data" / "test.jsonl")
    assembled = pipe.assemble_batch([e.text for e in test])
    rep_path = mdir / "report.json"
    report = json.loads(rep_path.read_text()) if rep_path.exists() else {}
    synthetic = bool((report.get("dataset") or {}).get("synthetic", True))
    correct = np.array([claim_correct(e, a["rules"].codes, a["em"], synthetic or e.em is not None) for e, a in zip(test, assembled)])
    hard = np.array([bool(a["rules"].flags) for a in assembled])
    scores = pipe.router.score([a["features"] for a in assembled])
    rep = build(test, assembled, scores, hard, correct, pipe.router.threshold, target)
    rep["model"] = n
    rep["synthetic"] = synthetic
    report["stp"] = rep
    rep_path.write_text(json.dumps(report, indent=2))
    return rep
