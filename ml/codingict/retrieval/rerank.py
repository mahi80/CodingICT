"""Reranking candidates after fusion; deterministic heuristic by default, optional cross-encoder."""
from __future__ import annotations

import re

_WORD = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> set[str]:
    return set(_WORD.findall(str(text or "").lower()))


class HeuristicReranker:
    """Cheap, deterministic reranker that uses query-term coverage and safety flags."""

    name = "heuristic"

    def __init__(self, coverage_weight: float = 0.03, stale_penalty: float = 0.05,
                 conflict_penalty: float = 0.02):
        self.coverage_weight = coverage_weight
        self.stale_penalty = stale_penalty
        self.conflict_penalty = conflict_penalty

    def rerank(self, query: dict, results: list[dict]) -> list[dict]:
        q_terms = _tokens(query.get("task", ""))
        out = []
        for r in results:
            text_terms = _tokens(r.get("text", ""))
            coverage = (len(q_terms & text_terms) / len(q_terms)) if q_terms else 0.0
            base = float(r.get("base_score", r.get("score", 0.0)))
            penalty = (self.stale_penalty if r.get("stale") else 0.0)
            penalty += (self.conflict_penalty if r.get("conflict") else 0.0)
            final = base + self.coverage_weight * coverage - penalty
            item = dict(r)
            item["rerank_score"] = round(final, 6)
            item["rerank_coverage"] = round(coverage, 6)
            item["score"] = round(final, 6)
            out.append(item)
        out.sort(key=lambda r: (-float(r.get("score", 0.0)), str(r.get("chunk_id"))))
        return out


class CrossEncoderReranker:
    """Optional real cross-encoder reranker (e.g. BAAI/bge-reranker-v2-m3)."""

    name = "cross-encoder"

    def __init__(self, model_name: str = "BAAI/bge-reranker-v2-m3", model=None,
                 device: str | None = None):
        self.model_name = model_name
        self.device = device
        self._model = model

    def _load(self):
        if self._model is None:
            try:
                from sentence_transformers import CrossEncoder
            except ImportError as exc:  # pragma: no cover - depends on optional install
                raise RuntimeError("sentence-transformers is required for CrossEncoderReranker") from exc
            self._model = CrossEncoder(self.model_name, device=self.device)
        return self._model

    def rerank(self, query: dict, results: list[dict]) -> list[dict]:
        if not results:
            return []
        model = self._load()
        task = str(query.get("task", ""))
        pairs = [(task, str(r.get("text", ""))) for r in results]
        raw = model.predict(pairs)
        scores = [float(x) for x in raw] if hasattr(raw, "__iter__") else [float(x) for x in list(raw)]
        out = []
        for r, rerank_score in zip(results, scores):
            base = float(r.get("base_score", r.get("score", 0.0)))
            item = dict(r)
            item["rerank_score"] = round(rerank_score, 6)
            item["score"] = round(rerank_score + 0.001 * base, 6)
            out.append(item)
        out.sort(key=lambda r: (-float(r.get("rerank_score", 0.0)), str(r.get("chunk_id"))))
        return out


class IdentityReranker:
    """Reranker adapter for a custom callable or model; useful for swapping providers."""

    name = "identity"

    def rerank(self, query: dict, results: list[dict]) -> list[dict]:
        return list(results)


__all__ = ["CrossEncoderReranker", "HeuristicReranker", "IdentityReranker"]
