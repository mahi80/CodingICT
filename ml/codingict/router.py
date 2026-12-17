"""AutoML router: decide which encounters are safe to bill without a human.

No model family is hard-coded. `Router.fit` runs a small AutoML search:

1. Every candidate (logistic regression, random forest, extra trees, histogram
   gradient boosting, LightGBM, MLP) gets out-of-fold predictions on the dev
   split. The concept models never saw this split.
2. Each candidate is scored on the business objective: the share of claims it
   can auto-code while out-of-fold precision stays at or above the target.
   Average precision breaks ties.
3. The winner is refit on all dev data, and its auto-code threshold is the one
   chosen on its out-of-fold scores.

The leaderboard is saved with the model and shown on the Metrics page.
"""

from __future__ import annotations

import json
import math
import pickle
import warnings
from pathlib import Path
from typing import Any, Callable

import numpy as np
from sklearn.ensemble import ExtraTreesClassifier, HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.model_selection import StratifiedKFold
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

FEATURES = [
    "min_margin", "n_uncertain", "min_pred_prob", "max_neg_prob", "sum_entropy",
    "n_concepts", "n_codes", "n_flags", "n_disagree", "oov_rate", "n_tokens",
    "mdm_problem_gap", "preventive", "specialty", "em_rank",
]


def _lightgbm():
    import lightgbm as lgb  # optional dependency
    return lgb.LGBMClassifier(n_estimators=300, learning_rate=0.04, num_leaves=15, min_child_samples=20,
                              subsample=0.8, subsample_freq=1, colsample_bytree=0.8, reg_lambda=1.0,
                              random_state=7, verbose=-1)


CANDIDATES: dict[str, Callable] = {
    "logistic_regression": lambda: make_pipeline(StandardScaler(), LogisticRegression(max_iter=3000, C=1.0)),
    "random_forest": lambda: RandomForestClassifier(n_estimators=300, min_samples_leaf=3, n_jobs=-1, random_state=7),
    "extra_trees": lambda: ExtraTreesClassifier(n_estimators=400, min_samples_leaf=3, n_jobs=-1, random_state=7),
    "hist_gradient_boosting": lambda: HistGradientBoostingClassifier(max_iter=300, learning_rate=0.05,
                                                                      l2_regularization=1.0, random_state=7),
    "lightgbm": _lightgbm,
    "mlp": lambda: make_pipeline(StandardScaler(), MLPClassifier((64, 32), alpha=1e-3, max_iter=800,
                                                                 early_stopping=True, random_state=7)),
}


DEFAULT_CHARGE_CAP = 5000.0


def code_family(code: str) -> str:
    """ICD-10-CM category (first three characters), e.g. E11.22 -> E11."""
    return str(code).strip().upper().split(".")[0][:3]


def matrix(rows: list[dict]) -> np.ndarray:
    return np.array([[r[f] for f in FEATURES] for r in rows], dtype=np.float64)


def audit_families(record: dict) -> tuple[float | None, dict[str, bool]]:
    """Per-code-family correctness implied by one QA audit record.

    Accepts either per-family results (`family_results` / `family_errors`) or proposed vs
    final/audited codes. A family is correct when the proposed codes in it match the audited
    codes in it, so an error in one family does not taint the others.
    """
    raw_score = next((record[k] for k in ("router_score", "score", "p_correct") if record.get(k) is not None), None)
    score = None
    if raw_score is not None:
        try:
            s = float(raw_score)
            score = s if math.isfinite(s) else None
        except (TypeError, ValueError):
            score = None

    def codes(v: Any) -> list[str]:
        out = []
        for item in v or []:
            if isinstance(item, dict):
                item = item.get("code")
            if item:
                out.append(str(item).strip().upper())
        return out

    proposed = next((codes(record[k]) for k in ("proposed_codes", "predicted_codes", "codes", "proposal")
                     if record.get(k) is not None), [])
    final = next((codes(record[k]) for k in ("final_codes", "audited_codes", "reviewed_codes", "gold_codes",
                                             "correct_codes", "accepted_codes")
                  if record.get(k) is not None), None)
    fams = sorted({code_family(c) for c in proposed})
    if not fams:
        fams = sorted({code_family(f) for f in (record.get("code_families") or record.get("families") or []) if f})
    if not fams and final:
        fams = sorted({code_family(c) for c in final})

    explicit: dict[str, bool] = {}
    raw_family = record.get("family_results") if record.get("family_results") is not None else record.get("family_correct")
    if isinstance(raw_family, dict):
        explicit = {code_family(k): bool(v) for k, v in raw_family.items()}
    elif isinstance(raw_family, list):
        for item in raw_family:
            if isinstance(item, dict) and ("family" in item or "code" in item):
                key = item.get("family") or item.get("code")
                val = item.get("correct", item.get("agreed", item.get("ok")))
                if key and val is not None:
                    explicit[code_family(key)] = bool(val)
            elif isinstance(item, str):
                explicit[code_family(item)] = False
    for fam in record.get("family_errors") or []:
        explicit[code_family(fam)] = False

    claim_correct = None
    for k in ("correct", "agreed", "accepted", "approved"):
        if isinstance(record.get(k), bool):
            claim_correct = record[k]
            break
    action = str(record.get("action") or "").lower()
    if claim_correct is None and action in ("approve", "approved"):
        claim_correct = True
    if claim_correct is None and action in ("reject", "rejected"):
        claim_correct = False

    outcomes: dict[str, bool] = {}
    if final is not None:
        prop_by_fam: dict[str, set[str]] = {}
        final_by_fam: dict[str, set[str]] = {}
        for c in proposed:
            prop_by_fam.setdefault(code_family(c), set()).add(c)
        for c in final:
            final_by_fam.setdefault(code_family(c), set()).add(c)
        for fam in fams:
            outcomes[fam] = prop_by_fam.get(fam, set()) == final_by_fam.get(fam, set())
        # Audited families the proposal omitted are recall errors, not proposed-family precision.
    elif explicit:
        outcomes.update({fam: explicit.get(fam, True) for fam in fams} if fams else explicit)
    elif claim_correct is not None:
        outcomes = {fam: claim_correct for fam in fams} or {"*": claim_correct}
    elif action == "edit":
        outcomes = {fam: False for fam in fams} or {"*": False}

    for fam, val in explicit.items():
        if fam in outcomes or fam in fams or not fams:
            outcomes[fam] = val
    if not fams and final is None and explicit:
        outcomes = explicit
    return score, {k: bool(v) for k, v in outcomes.items()}


def load_qa_audits(path: str | Path) -> list[dict]:
    """Read QA audit records from JSONL or a JSON array / {"records": [...]} file."""
    p = Path(path)
    text = p.read_text()
    if not text.strip():
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    if isinstance(data, dict):
        if any(k in data for k in ("records", "audits", "items")):
            data = data.get("records") or data.get("audits") or data.get("items") or []
        else:
            data = [data]
    if not isinstance(data, list):
        raise ValueError(f"{p}: expected a JSON array, {{'records': [...]}} or JSONL of audit records")
    return [r for r in data if isinstance(r, dict)]


def _wilson_lower(k: int, n: int, z: float = 1.645) -> float | None:
    if not n:
        return None
    p = k / n
    return (p + z * z / (2 * n) - z * ((p * (1 - p) + z * z / (4 * n)) / n) ** 0.5) / (1 + z * z / n)


def calibrate_families(records: list[dict], target_precision: float = 0.98, min_audits: int = 10,
                       min_auto: int = 10) -> dict:
    """Per-code-family auto-code thresholds from QA audits.

    A family is calibrated only when enough audits exist and the highest-confidence audited
    claims in that family reach the target precision. Everything else gets threshold 1.01
    (never auto-code) and the runtime gate fails closed for unknown families.
    """
    by_family: dict[str, list[tuple[float, bool]]] = {}
    for rec in records:
        score, outcomes = audit_families(rec)
        if score is None or not outcomes:
            continue
        for fam, ok in outcomes.items():
            by_family.setdefault(fam, []).append((score, ok))

    families: dict[str, dict] = {}
    for fam in sorted(by_family):
        pairs = by_family[fam]
        scores = np.array([p[0] for p in pairs], dtype=float)
        y = np.array([p[1] for p in pairs], dtype=int)
        n = len(pairs)
        entry = {
            "n": n,
            "precision": float(y.mean()),
            "n_auto": 0,
            "auto_precision": None,
            "auto_precision_lower_95": None,
            "threshold": 1.01,
            "status": "insufficient_audits",
        }
        if n >= min_audits:
            thr, _ = automation_at(scores, y, np.zeros(n, dtype=bool), target_precision, min_auto=min_auto)
            if thr <= 1.0:
                mask = scores >= thr
                n_auto = int(mask.sum())
                if n_auto >= min_auto:
                    ok_auto = int(y[mask].sum())
                    entry.update({
                        "threshold": float(thr),
                        "n_auto": n_auto,
                        "auto_precision": float(ok_auto / n_auto),
                        "auto_precision_lower_95": _wilson_lower(ok_auto, n_auto),
                        "status": "calibrated",
                    })
            if entry["status"] != "calibrated":
                entry["status"] = "no_safe_threshold"
        families[fam] = entry
    return {
        "source": "qa_audits",
        "target_precision": float(target_precision),
        "min_audits": int(min_audits),
        "min_auto": int(min_auto),
        "families": families,
    }


def automation_at(scores: np.ndarray, y: np.ndarray, hard: np.ndarray, target: float,
                  min_auto: int = 20) -> tuple[float, float]:
    """(best threshold, automation rate) such that auto-coded precision >= target."""
    best_t, best_rate = 1.01, 0.0
    order = np.argsort(-np.where(hard, -np.inf, scores))
    s_sorted = scores[order]
    ok_sorted = y[order].astype(float)
    hard_sorted = hard[order]
    cum_ok = np.cumsum(ok_sorted * ~hard_sorted)
    cum_n = np.cumsum(~hard_sorted)
    for k in range(len(order)):
        if hard_sorted[k]:
            break
        if k + 1 < len(order) and s_sorted[k + 1] == s_sorted[k] and not hard_sorted[k + 1]:
            continue  # only cut between distinct scores
        n = cum_n[k]
        if n >= min_auto and cum_ok[k] / n >= target:
            best_t, best_rate = float(s_sorted[k]), float(n / len(y))
    return best_t, best_rate


class Router:
    def __init__(self, model=None, threshold: float = 1.01, name: str = "", leaderboard: list[dict] | None = None,
                 importance: dict[str, float] | None = None, charge_cap: float | None = None,
                 family_thresholds: dict[str, float] | None = None, family_calibration: dict | None = None):
        self.model = model
        self.threshold = threshold
        self.name = name
        self.leaderboard = leaderboard or []
        self.importance = importance or {}
        self.charge_cap = float(charge_cap) if charge_cap is not None else DEFAULT_CHARGE_CAP
        self.family_thresholds = {code_family(k): float(v) for k, v in (family_thresholds or {}).items()}
        self.family_calibration = family_calibration

    def calibration_active(self) -> bool:
        return bool(self.family_thresholds) or self.family_calibration is not None

    def family_threshold(self, family: str) -> float:
        """Calibrated auto-code bar for a family; unknown or uncalibrated families fail closed."""
        return float(self.family_thresholds.get(code_family(family), 1.01))

    def effective_bar(self, codes: list[str], threshold: float | None = None) -> float:
        """Highest bar that applies to a claim proposal: global plus each proposed family."""
        bar = self.threshold if threshold is None else float(threshold)
        if not self.calibration_active():
            return bar
        fams = {code_family(c) for c in codes}
        if not fams:
            return max(bar, 1.01)
        return max([bar] + [self.family_threshold(f) for f in fams])

    def calibrate_from_qa(self, source: str | Path | list[dict], target_precision: float = 0.98,
                          min_audits: int = 10, min_auto: int = 10) -> dict:
        records = source if isinstance(source, list) else load_qa_audits(source)
        cal = calibrate_families(records, target_precision, min_audits, min_auto)
        self.family_calibration = cal
        self.family_thresholds = {fam: float(v["threshold"]) for fam, v in cal["families"].items()}
        return cal

    # ------------------------------------------------------------------ AutoML
    @staticmethod
    def _oof(make, X: np.ndarray, y: np.ndarray, folds: int) -> np.ndarray:
        oof = np.zeros(len(y))
        for tr, va in StratifiedKFold(folds, shuffle=True, random_state=7).split(X, y):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                m = make().fit(X[tr], y[tr])
            oof[va] = m.predict_proba(X[va])[:, 1]
        return oof

    @classmethod
    def fit(cls, rows: list[dict], y: np.ndarray, hard_review: np.ndarray, target_precision: float = 0.98,
            candidates: list[str] | None = None, log=print) -> tuple["Router", np.ndarray]:
        X, y = matrix(rows), np.asarray(y).astype(int)
        folds = min(5, int(y.sum()), int((1 - y).sum()))
        if folds < 2:
            raise ValueError("Router needs both correct and incorrect dev claims; add more labeled data")
        board, oofs = [], {}
        for name in candidates or list(CANDIDATES):
            try:
                oof = cls._oof(CANDIDATES[name], X, y, folds)
            except Exception as e:  # e.g. optional dependency missing
                log(f"  router candidate {name}: skipped ({e})")
                continue
            thr, rate = automation_at(oof, y, hard_review, target_precision)
            entry = {"model": name, "automation_at_target": rate, "threshold": thr,
                     "average_precision": float(average_precision_score(y, oof)),
                     "roc_auc": float(roc_auc_score(y, oof))}
            board.append(entry)
            oofs[name] = oof
            log(f"  router candidate {name:24s} automation@{target_precision:.0%}={rate:.3f}  AP={entry['average_precision']:.3f}")
        board.sort(key=lambda e: (-e["automation_at_target"], -e["average_precision"]))
        best = board[0]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            model = CANDIDATES[best["model"]]().fit(X, y)
        imp = permutation_importance(model, X, y, scoring="average_precision", n_repeats=5, random_state=7)
        pos = np.clip(imp.importances_mean, 0, None)
        total = pos.sum() or 1.0
        importance = {f: float(v / total) for f, v in sorted(zip(FEATURES, pos), key=lambda x: -x[1])}
        log(f"  router selected: {best['model']} (threshold {best['threshold']:.3f})")
        return cls(model, best["threshold"], best["model"], board, importance), oofs[best["model"]]

    # ------------------------------------------------------------------ inference
    def score(self, rows: list[dict]) -> np.ndarray:
        return self.model.predict_proba(matrix(rows))[:, 1]

    def feature_importance(self) -> dict[str, float]:
        return self.importance

    # ------------------------------------------------------------------ persistence
    def save(self, path: Path) -> None:
        with (path / "router.pkl").open("wb") as f:
            pickle.dump(self.model, f)
        (path / "router.json").write_text(json.dumps({
            "threshold": self.threshold, "model": self.name,
            "leaderboard": self.leaderboard, "importance": self.importance,
            "charge_cap": self.charge_cap, "family_thresholds": self.family_thresholds,
            "family_calibration": self.family_calibration}))

    @classmethod
    def load(cls, path: Path) -> "Router":
        meta = json.loads((path / "router.json").read_text())
        if (path / "router.pkl").exists():
            with (path / "router.pkl").open("rb") as f:
                model = pickle.load(f)
        else:  # model versions trained before AutoML stored a LightGBM booster
            import lightgbm as lgb
            booster = lgb.Booster(model_file=str(path / "router.lgb"))
            model = _BoosterWrapper(booster)
        return cls(model, meta["threshold"], meta.get("model", "lightgbm"), meta.get("leaderboard"),
                   meta.get("importance"), meta.get("charge_cap"), meta.get("family_thresholds"),
                   meta.get("family_calibration"))

    @staticmethod
    def exists(path: Path) -> bool:
        return (path / "router.json").exists() and ((path / "router.pkl").exists() or (path / "router.lgb").exists())


class _BoosterWrapper:
    def __init__(self, booster):
        self.booster_ = booster

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        p = self.booster_.predict(X)
        return np.stack([1 - p, p], axis=1)
