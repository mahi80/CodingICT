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
import pickle
import warnings
from pathlib import Path
from typing import Callable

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


def matrix(rows: list[dict]) -> np.ndarray:
    return np.array([[r[f] for f in FEATURES] for r in rows], dtype=np.float64)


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
                 importance: dict[str, float] | None = None):
        self.model = model
        self.threshold = threshold
        self.name = name
        self.leaderboard = leaderboard or []
        self.importance = importance or {}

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
            "leaderboard": self.leaderboard, "importance": self.importance}))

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
        return cls(model, meta["threshold"], meta.get("model", "lightgbm"), meta.get("leaderboard"), meta.get("importance"))

    @staticmethod
    def exists(path: Path) -> bool:
        return (path / "router.json").exists() and ((path / "router.pkl").exists() or (path / "router.lgb").exists())


class _BoosterWrapper:
    def __init__(self, booster):
        self.booster_ = booster

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        p = self.booster_.predict(X)
        return np.stack([1 - p, p], axis=1)
