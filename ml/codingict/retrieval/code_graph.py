"""Candidate retrieval over the code graph.

Today: TF-IDF over ICD-10-CM titles (scikit-learn, no server), then expanded through the graph so a hit brings its
parent, its siblings and its more specific children. `Retriever` is the seam: a pgvector backend (embeddings in a
PostgreSQL table, same query/response shape) can replace `_search` without touching callers. No embedding model is
bundled, so pgvector is not switched on here.
"""
from __future__ import annotations

from functools import lru_cache

from .. import kgraph, refdata


class Retriever:
    def __init__(self, codes: dict[str, dict]):
        from sklearn.feature_extraction.text import TfidfVectorizer
        self.codes = list(codes)
        self.rows = codes
        self.vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, stop_words="english", min_df=1)
        self.mat = self.vec.fit_transform([f"{c} {codes[c]['title']}" for c in self.codes])

    def _search(self, q: str, k: int) -> list[tuple[str, float]]:
        import numpy as np
        s = (self.mat @ self.vec.transform([q]).T).toarray().ravel()
        top = np.argsort(-s)[:k]
        return [(self.codes[i], float(s[i])) for i in top if s[i] > 0]

    def retrieve(self, q: str, k: int = 8, billable_only: bool = True, expand: bool = True) -> list[dict]:
        g = kgraph.icd_graph() if expand else None
        out, seen = [], set()
        for code, score in self._search(q, k * 3):
            if billable_only and not self.rows[code]["billable"]:
                continue
            if code in seen:
                continue
            seen.add(code)
            item = {"code": code, "title": self.rows[code]["title"], "score": round(score, 3), "billable": self.rows[code]["billable"]}
            if g is not None and code in g:
                preds = list(g.predecessors(code))
                par = next((p for p in preds if not str(p).startswith("ch:")), None)
                item["parent"] = par
                item["siblings"] = [s for s in (g.successors(par) if par else []) if s != code][:5]
            out.append(item)
            if len(out) == k:
                break
        return out


@lru_cache(maxsize=1)
def retriever() -> Retriever | None:
    _, codes = refdata.icd10cm()
    return Retriever(codes) if codes else None


def retrieve(q: str, k: int = 8, billable_only: bool = True) -> list[dict]:
    r = retriever()
    return r.retrieve(q, k, billable_only) if r and q.strip() else []
