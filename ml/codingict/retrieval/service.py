"""Process-local retrieval service shared by typed read-only tools.

Indexes are populated explicitly (or through ``add_document``); searches bind the tenant on a per-call
retriever so cross-tenant chunks never leak while global guidance remains visible to every tenant.
"""
from __future__ import annotations

import threading

from .ingest import RetrievalIndex
from .search import CubeRetriever


class RetrievalService:
    def __init__(self, embedder=None, reranker=None):
        self.index = RetrievalIndex(embedder=embedder)
        self._reranker = reranker
        self._lock = threading.RLock()

    def __len__(self) -> int:
        return len(self.index)

    def add_chunk(self, chunk) -> dict:
        with self._lock:
            return self.index.add(chunk)

    def add_document(self, doc_id: str, text: str, **kwargs) -> list[dict]:
        with self._lock:
            return self.index.add_document(doc_id, text, **kwargs)

    def clear(self) -> None:
        with self._lock:
            self.index = RetrievalIndex(embedder=self.index.embedder)

    def search(self, query, *, k: int | None = None, cube: str | None = None,
               tenant: str | None = None, reranker=None) -> list[dict]:
        if isinstance(query, dict):
            q = dict(query)
        else:
            q = {"task": str(query or "")}
        if cube:
            q["cubes"] = [cube]
        if k is not None:
            q["k"] = k
        effective_tenant = tenant if tenant is not None else q.get("tenant")
        if tenant is not None:
            q["tenant"] = tenant
        retriever = CubeRetriever(
            self.index,
            tenant=effective_tenant,
            reranker=reranker if reranker is not None else self._reranker,
        )
        return retriever.search(q)


_SERVICE: RetrievalService | None = None
_SERVICE_LOCK = threading.RLock()


def get_service() -> RetrievalService:
    global _SERVICE
    with _SERVICE_LOCK:
        if _SERVICE is None:
            _SERVICE = RetrievalService()
        return _SERVICE


def set_service(service: RetrievalService | None) -> None:
    global _SERVICE
    with _SERVICE_LOCK:
        _SERVICE = service


def reset_service() -> RetrievalService:
    global _SERVICE
    with _SERVICE_LOCK:
        _SERVICE = RetrievalService()
        return _SERVICE


get_retrieval_service = get_service
set_retrieval_service = set_service
reset_retrieval_service = reset_service


__all__ = [
    "RetrievalService", "get_retrieval_service", "get_service", "reset_retrieval_service", "reset_service",
    "set_retrieval_service", "set_service",
]
