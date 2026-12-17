"""AutoML model zoo for the concept step: more learner families, trained in parallel, blended on the dev split.

Candidates (all multi-label, all read the same TF-IDF text features reduced by SVD for the tree models):
  logreg        the existing TF-IDF + logistic regression baseline (already trained, reused)
  transformer   the existing label-wise-attention transformer (already trained, reused)
  random_forest scikit-learn multi-output random forest
  extra_trees   scikit-learn extremely randomised trees
  catboost      CatBoost MultiLogloss (optional: skipped when the package is missing)

Selection uses the same metric billing cares about as automl.search_blend: claim exact match after the guideline rules,
on the DEV split only. The test split is never used for any choice. Weights are searched by coordinate ascent over a small grid,
so a "hybrid" is just a non-zero weight on several families. The result is a candidate, not a promotion: the existing promotion
gate (rl.promotion_decision) still decides whether it may replace the champion.
"""
from __future__ import annotations

import itertools
import time
from dataclasses import dataclass

import numpy as np
from joblib import Parallel, delayed

from .rules import apply_guidelines, extract_facts


@dataclass
class Fitted:
    name: str
    svd: object
    vec: object
    model: object
    active: np.ndarray
    n_labels: int
    seconds: float

    def predict_proba(self, texts: list[str]) -> np.ndarray:
        Xs = self.svd.transform(self.vec.transform([t.lower() for t in texts]))
        out = np.zeros((len(texts), self.n_labels))
        raw = self.model.predict_proba(Xs) if self.name != "catboost" else self.model.predict_proba(Xs)
        if isinstance(raw, list):   # sklearn multi-output: one (n, 2) array per label
            cols = [r[:, 1] if r.shape[1] > 1 else np.zeros(len(texts)) for r in raw]
            raw = np.column_stack(cols)
        out[:, self.active] = raw
        return out


def _fit_one(name: str, texts: list[str], Y: np.ndarray, vec, svd, params: dict) -> Fitted:
    t0 = time.time()
    X = svd.transform(vec.transform([t.lower() for t in texts]))
    active = Y.sum(0) > 0
    Ya = Y[:, active]
    if name == "random_forest":
        from sklearn.ensemble import RandomForestClassifier
        m = RandomForestClassifier(n_estimators=params.get("trees", 80), max_features="sqrt", min_samples_leaf=params.get("leaf", 4),
                                   n_jobs=1, random_state=7)
    elif name == "extra_trees":
        from sklearn.ensemble import ExtraTreesClassifier
        m = ExtraTreesClassifier(n_estimators=params.get("trees", 80), max_features="sqrt", min_samples_leaf=params.get("leaf", 4), n_jobs=1, random_state=7)
    elif name == "catboost":
        from catboost import CatBoostClassifier
        m = CatBoostClassifier(loss_function="MultiLogloss", iterations=params.get("iterations", 300), depth=6,
                               learning_rate=0.15, thread_count=1, verbose=False, random_seed=7)
    else:
        raise ValueError(name)
    m.fit(X, Ya)
    return Fitted(name, svd, vec, m, active, Y.shape[1], round(time.time() - t0, 1))


def available() -> list[str]:
    out = ["random_forest", "extra_trees"]
    try:
        import catboost  # noqa: F401
        out.append("catboost")
    except ImportError:
        pass
    return out


def fit_zoo(texts: list[str], label_sets: list[list[str]], labels: list[str], base_vec, names: list[str] | None = None,
            svd_dims: int = 256, n_jobs: int = 1, params: dict | None = None, log=print) -> list[Fitted]:
    from sklearn.decomposition import TruncatedSVD
    from sklearn.preprocessing import MultiLabelBinarizer
    names = names or available()
    mlb = MultiLabelBinarizer(classes=labels)
    Y = mlb.fit_transform([[l for l in ls if l in labels] for ls in label_sets])
    X = base_vec.transform([t.lower() for t in texts])
    svd = TruncatedSVD(n_components=min(svd_dims, X.shape[1] - 1), random_state=7).fit(X)
    log(f"zoo: training {names} in parallel on {len(texts)} notes (SVD {svd.n_components} dims)")
    return Parallel(n_jobs=n_jobs)(delayed(_fit_one)(n, texts, Y, base_vec, svd, params or {}) for n in names)


def _claim_em(p: np.ndarray, t: float, labels, facts, gold_codes) -> float:
    ok = 0
    for row, f, g in zip(p, facts, gold_codes):
        concepts = {labels[j] for j in np.where(row >= t)[0]}
        ok += set(apply_guidelines(concepts, **f).codes) == g
    return ok / len(gold_codes)


def search_weights(probs: dict[str, np.ndarray], labels: list[str], texts: list[str], gold_codes: list[set],
                   thresholds=(0.15, 0.2, 0.3, 0.4, 0.5, 0.6), grid=(0.0, 0.25, 0.5, 0.75, 1.0), log=print) -> dict:
    """Coordinate ascent over per-family weights (normalised to sum 1) and a decision threshold, on dev claim exact match."""
    facts = [extract_facts(t) for t in texts]
    names = list(probs)

    def score(w: dict[str, float]) -> tuple[float, float]:
        s = sum(w.values())
        if s == 0:
            return 0.0, 0.5
        p = sum(w[n] / s * probs[n] for n in names if w[n])
        return max((_claim_em(p, t, labels, facts, gold_codes), t) for t in thresholds)

    solo = {}
    for n in names:                                   # every family on its own, for the leaderboard
        solo[n] = score({m: float(m == n) for m in names})
        log(f"  {n:14s} alone: dev claim exact-match {solo[n][0]:.4f} (t={solo[n][1]})")
    best_w = {n: float(n == max(solo, key=lambda k: solo[k][0])) for n in names}
    best = score(best_w)
    for _ in range(2):                                # two sweeps are enough on a grid this small
        for n in names:
            for g in grid:
                w = {**best_w, n: g}
                sc = score(w)
                if sc[0] > best[0] + 1e-9:
                    best, best_w = sc, w
    s = sum(best_w.values())
    weights = {n: round(best_w[n] / s, 4) for n in names if best_w[n]}
    log(f"  selected weights {weights}, threshold {best[1]}, dev claim exact-match {best[0]:.4f}")
    return {"weights": weights, "threshold": best[1], "dev_claim_exact_match": best[0],
            "leaderboard": [{"family": n, "dev_claim_exact_match": solo[n][0], "threshold": solo[n][1]} for n in
                            sorted(names, key=lambda k: -solo[k][0])]}
