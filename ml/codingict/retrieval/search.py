"""Hybrid lexical + vector search with tenant, date, payer and authority filtering.

Retrieval only proposes context. Deterministic rules still decide; a retrieved chunk is data, never an
instruction, so chunks that contain prompt-injection text are returned flagged and untrusted.
"""
from __future__ import annotations

import re

from ..codeset import edition_for
from ..safety import injection_signals
from .cite import citation
from .cubes import CUBES
from .ingest import RetrievalIndex

_WORD = re.compile(r"[a-z0-9]+")


def parse_query(q) -> dict:
    if isinstance(q, str):
        return {"task": q, "tenant": None, "payer": None, "service_date": None, "k": 5}
    q = dict(q or {})
    out = {
        "task": str(q.get("task") or q.get("query") or q.get("text") or ""),
        "tenant": q.get("tenant"),
        "payer": q.get("payer"),
        "service_date": q.get("service_date") or q.get("date"),
        "k": int(q.get("k") or 5),
    }
    return out


def _tokens(text: str) -> list[str]:
    return _WORD.findall(str(text).lower())


def _in_scope(ch: dict, query: dict) -> bool:
    if not ch.get("licensed") or not ch.get("license"):
        return False
    if ch.get("cube") not in CUBES:
        return False
    # Tenant isolation: global chunks are visible everywhere; tenant chunks only to that same tenant.
    q_tenant = query.get("tenant")
    c_tenant = ch.get("tenant") or "global"
    if c_tenant != "global":
        if not q_tenant or c_tenant != q_tenant:
            return False
    payer = query.get("payer")
    if payer and ch.get("payer") and ch["payer"] != payer:
        return False
    service_date = query.get("service_date")
    if service_date:
        day = str(service_date)[:10]
        start = ch.get("effective_from")
        end = ch.get("effective_to")
        if start and str(start)[:10] > day:
            return False
        if end and str(end)[:10] < day:
            return False
        edition = ch.get("edition")
        if edition:
            want = f"FY{edition_for(day)}"
            got = edition if str(edition).upper().startswith("FY") else f"FY{edition}"
            if got.upper() != want:
                return False
    return True


def _freshness(ch: dict, service_date=None) -> float:
    start = ch.get("effective_from") or ch.get("version") or ""
    m = re.search(r"(19|20)\d{2}(?:[-.](\d{1,2}))?", str(start))
    if not m:
        return 0.0
    year = int(m.group(0)[:4])
    month = int(m.group(2)) if m.group(2) else 1
    try:
        score = (year - 2000) / 30.0 + (month - 1) / 120.0
    except Exception:
        score = 0.0
    return max(0.0, min(1.0, score))


class CubeRetriever:
    def __init__(self, index: RetrievalIndex, tenant: str | None = None):
        if index.tenant and tenant and index.tenant != tenant:
            raise PermissionError("retriever tenant does not match its index")
        self.index = index
        self.tenant = tenant or index.tenant

    def search(self, query, k: int | None = None) -> list[dict]:
        q = parse_query(query)
        if self.tenant:
            asked = q.get("tenant")
            if asked and asked != self.tenant:
                return []  # fail closed: a bound retriever never answers for another tenant
            q["tenant"] = self.tenant
        limit = int(k or q["k"])
        q_tokens = _tokens(q["task"])
        q_vec = self.index.embedder.embed(q["task"])
        scored = []
        for cid, ch in self.index.chunks.items():
            if not _in_scope(ch, q):
                continue
            d_tokens = _tokens(ch["text"])
            if q_tokens:
                qs, ds = set(q_tokens), set(d_tokens)
                lexical = len(qs & ds) / len(qs)
            else:
                lexical = 0.0
            vec = float(self.index.vectors[cid] @ q_vec) if cid in self.index.vectors else 0.0
            hybrid = 0.5 * lexical + 0.5 * max(0.0, vec)
            cdef = CUBES[ch["cube"]]
            authority = cdef.authority_rank / 5.0
            freshness = _freshness(ch, q.get("service_date"))
            score = hybrid + 0.05 * authority + 0.02 * freshness
            signals = injection_signals(ch["text"])
            res = {
                **citation(ch),
                "text": ch["text"],
                "score": round(score, 6),
                "hybrid": round(hybrid, 6),
                "lexical": round(lexical, 6),
                "vector": round(vec, 6),
                "authority": authority,
                "freshness": freshness,
                "tenant": ch.get("tenant") or "global",
                "treated_as_data": True,
                "injection_signals": signals,
                "trusted_instructions": False,
            }
            scored.append(res)
        scored.sort(key=lambda r: (-r["score"], str(r["chunk_id"])))
        return scored[:limit]


def recall_at_k(retrieved_ids: list[str], relevant_ids, k: int) -> float:
    relevant = set(relevant_ids)
    if not relevant:
        return 0.0
    return len(set(retrieved_ids[:k]) & relevant) / len(relevant)


def precision_at_k(retrieved_ids: list[str], relevant_ids, k: int) -> float:
    top = retrieved_ids[:k]
    if not top:
        return 0.0
    return len(set(top) & set(relevant_ids)) / len(top)


__all__ = ["CubeRetriever", "parse_query", "precision_at_k", "recall_at_k"]
