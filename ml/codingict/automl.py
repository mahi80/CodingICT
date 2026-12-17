"""Automatic model selection for the concept step (no hand tuning).

On the dev split, search:
  * blend weight w in {0, 0.25, 0.5, 0.75, 1}: p = w * transformer + (1 - w) * tfidf
  * decision threshold t in [0.2, 0.8]
and keep the pair with the best **claim exact-match**: concepts -> guideline
rules -> final codes, compared with the gold claim. This is the metric billing
cares about, not per-label F1. Ties go to higher micro-F1, then to the blend
nearer 0.5, since ensembles usually generalise better.

The router's model family is chosen the same way (router.py), so the only
human decision left is the target precision for autonomous coding.
"""

from __future__ import annotations

import numpy as np

from .rules import apply_guidelines, extract_facts


def _micro_f1(gold: list[set], pred: list[set]) -> float:
    tp = sum(len(g & p) for g, p in zip(gold, pred))
    fp = sum(len(p - g) for g, p in zip(gold, pred))
    fn = sum(len(g - p) for g, p in zip(gold, pred))
    return 2 * tp / (2 * tp + fp + fn) if tp else 0.0


def search_blend(pt: np.ndarray, pb: np.ndarray, labels: list[str], texts: list[str],
                 gold_codes: list[set], gold_concepts: list[set], log=print) -> dict:
    facts = [extract_facts(t) for t in texts]
    board = []
    for w in (0.0, 0.25, 0.5, 0.75, 1.0):
        p = w * pt + (1 - w) * pb
        for t in np.round(np.arange(0.2, 0.81, 0.05), 2):
            concepts = [{labels[j] for j in np.where(row >= t)[0]} for row in p]
            codes = [set(apply_guidelines(c, **f).codes) for c, f in zip(concepts, facts)]
            em = float(np.mean([c == g for c, g in zip(codes, gold_codes)]))
            board.append({"blend": w, "threshold": float(t), "claim_exact_match": em,
                          "concept_micro_f1": _micro_f1(gold_concepts, concepts)})
    board.sort(key=lambda r: (-r["claim_exact_match"], -r["concept_micro_f1"], abs(r["blend"] - 0.5)))
    best = board[0]
    by_w = {}
    for r in board:
        if r["blend"] not in by_w:
            by_w[r["blend"]] = r
    for w, r in sorted(by_w.items()):
        log(f"  blend w={w:.2f} best t={r['threshold']:.2f}  dev claim exact-match {r['claim_exact_match']:.4f}")
    log(f"  selected blend {best['blend']:.2f} (transformer weight), threshold {best['threshold']:.2f}")
    return {"blend": best["blend"], "threshold": best["threshold"],
            "leaderboard": [by_w[w] for w in sorted(by_w)]}
