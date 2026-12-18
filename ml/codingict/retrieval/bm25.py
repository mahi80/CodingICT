"""Okapi BM25 lexical ranking for retrieval chunks (no external dependency)."""
from __future__ import annotations

import math
import re
from collections import Counter

_WORD = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    return _WORD.findall(str(text or "").lower())


class BM25:
    """Standard BM25 with k1/b parameters over an id -> text corpus."""

    def __init__(self, k1: float = 1.5, b: float = 0.75, docs: dict[str, str] | None = None):
        self.k1 = k1
        self.b = b
        self._docs: dict[str, str] = {}
        self._tf: dict[str, Counter] = {}
        self._df: Counter = Counter()
        self._len: dict[str, int] = {}
        self._avgdl = 0.0
        self._n = 0
        self._dirty = True
        if docs:
            self.fit(docs)

    def fit(self, docs: dict[str, str]) -> "BM25":
        self._docs = {str(k): str(v) for k, v in docs.items()}
        self._dirty = True
        return self

    def add(self, doc_id: str, text: str) -> None:
        self._docs[str(doc_id)] = str(text)
        self._dirty = True

    def remove(self, doc_id: str) -> None:
        self._docs.pop(str(doc_id), None)
        self._dirty = True

    def _build(self) -> None:
        self._tf = {}
        self._df = Counter()
        self._len = {}
        for doc_id, text in self._docs.items():
            tokens = tokenize(text)
            tf = Counter(tokens)
            self._tf[doc_id] = tf
            self._len[doc_id] = len(tokens)
            for term in tf:
                self._df[term] += 1
        self._n = len(self._docs)
        self._avgdl = (sum(self._len.values()) / self._n) if self._n else 0.0
        self._dirty = False

    def idf(self, term: str) -> float:
        if self._dirty:
            self._build()
        df = self._df.get(term, 0)
        return math.log(1.0 + (self._n - df + 0.5) / (df + 0.5))

    def scores(self, query: str) -> dict[str, float]:
        if self._dirty:
            self._build()
        q_terms = tokenize(query)
        if not self._n:
            return {}
        out: dict[str, float] = {}
        for doc_id, tf in self._tf.items():
            dl = self._len[doc_id]
            norm = (1.0 - self.b + self.b * dl / self._avgdl) if self._avgdl else 1.0
            score = 0.0
            for term in q_terms:
                f = tf.get(term, 0)
                if not f:
                    continue
                score += self.idf(term) * (f * (self.k1 + 1.0)) / (f + self.k1 * norm)
            out[doc_id] = score
        return out

    def search(self, query: str, k: int | None = None) -> list[tuple[str, float]]:
        ranked = sorted(((doc_id, score) for doc_id, score in self.scores(query).items() if score > 0.0),
                        key=lambda item: (-item[1], item[0]))
        return ranked if k is None else ranked[:max(0, int(k))]


__all__ = ["BM25", "tokenize"]
