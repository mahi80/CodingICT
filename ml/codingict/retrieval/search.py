"""Hybrid BM25 + semantic search fused with reciprocal rank fusion, metadata filters and reranking.

Retrieval only proposes context. Deterministic rules still decide; a retrieved chunk is data, never an
instruction, so chunks that contain prompt-injection text are returned flagged and untrusted. Stale or
conflicting sources are returned with flags instead of being silently resolved.
"""
from __future__ import annotations

import hashlib
import math
import re
from collections import defaultdict

from ..codeset import edition_for
from ..safety import injection_signals
from .bm25 import BM25
from .cite import citation
from .cubes import CUBES
from .ingest import RetrievalIndex
from .rerank import HeuristicReranker

_WORD = re.compile(r"[a-z0-9]+")
_STALE_STATUSES = {"superseded", "retired", "deprecated", "expired", "inactive", "withdrawn"}


def parse_query(q) -> dict:
    if isinstance(q, str):
        return {"task": q, "tenant": None, "payer": None, "market": None, "product": None,
                "service_date": None, "effective_from": None, "effective_to": None, "cubes": None,
                "include_stale": False, "metadata": {}, "k": 5}
    raw = dict(q or {})
    filters = dict(raw.get("filters") or {})

    def pick(*names, default=None):
        for name in names:
            if name in raw and raw.get(name) is not None:
                return raw.get(name)
            if name in filters and filters.get(name) is not None:
                return filters.get(name)
        return default

    cubes = pick("cubes")
    if cubes is None:
        cube = pick("cube")
        if cube:
            cubes = [cube] if isinstance(cube, str) else list(cube)
    elif isinstance(cubes, str):
        cubes = [cubes]
    else:
        cubes = list(cubes)
    metadata = dict(pick("metadata", default={}) or {})
    return {
        "task": str(pick("task", "query", "text", default="")),
        "tenant": pick("tenant"),
        "payer": pick("payer"),
        "market": pick("market"),
        "product": pick("product"),
        "service_date": pick("service_date", "date", "as_of"),
        "effective_from": pick("effective_from"),
        "effective_to": pick("effective_to"),
        "cubes": cubes,
        "include_stale": bool(pick("include_stale", default=False)),
        "metadata": metadata,
        "k": int(pick("k", default=5) or 5),
    }


def _tokens(text: str) -> list[str]:
    return _WORD.findall(str(text or "").lower())


def _norm(value) -> str:
    return str(value).strip().lower() if value is not None else ""


def _in_scope(ch: dict, query: dict) -> bool:
    if not ch.get("licensed") or not ch.get("license"):
        return False
    if ch.get("cube") not in CUBES:
        return False
    cubes = query.get("cubes")
    if cubes and ch.get("cube") not in cubes:
        return False
    # Tenant isolation: global chunks are visible everywhere; tenant chunks only to that same tenant.
    q_tenant = query.get("tenant")
    c_tenant = ch.get("tenant") or "global"
    if c_tenant != "global":
        if not q_tenant or c_tenant != q_tenant:
            return False
    for key in ("payer", "market", "product"):
        want = query.get(key)
        if not want:
            continue
        got = ch.get(key)
        if got is None:
            got = (ch.get("metadata") or {}).get(key)
        if got is not None and _norm(got) != _norm(want):
            return False
    for key, want in (query.get("metadata") or {}).items():
        got = ch.get(key)
        if got is None:
            got = (ch.get("metadata") or {}).get(key)
        if got is None or _norm(got) != _norm(want):
            return False

    # Effective-date window overlap filters (in addition to the exact service-date filter).
    ch_start = str(ch.get("effective_from") or "")[:10]
    ch_end = str(ch.get("effective_to") or "")[:10]
    q_from = str(query.get("effective_from") or "")[:10]
    q_to = str(query.get("effective_to") or "")[:10]
    if q_from and ch_end and ch_end < q_from:
        return False
    if q_to and ch_start and ch_start > q_to:
        return False

    service_date = query.get("service_date")
    if service_date:
        day = str(service_date)[:10]
        start = ch.get("effective_from")
        end = ch.get("effective_to")
        if start and str(start)[:10] > day:
            return False
        expired = bool(end and str(end)[:10] < day)
        if expired:
            if not query.get("include_stale"):
                return False
        else:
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
    score = (year - 2000) / 30.0 + (month - 1) / 120.0
    return max(0.0, min(1.0, score))


def reciprocal_rank_fusion(rankings, *, k: int = 60, weights=None) -> list[tuple]:
    """Fuse ranked lists (ids or (id, score) pairs) by sum(weight / (k + rank))."""
    fused: dict = {}
    for idx, ranking in enumerate(rankings):
        weight = float(weights[idx]) if weights is not None else 1.0
        if isinstance(ranking, dict):
            items = sorted(ranking.items(), key=lambda kv: (-float(kv[1]), str(kv[0])))
        else:
            items = list(ranking)
        for rank, item in enumerate(items, 1):
            cid = item[0] if isinstance(item, (tuple, list)) else item
            fused[cid] = fused.get(cid, 0.0) + weight / (k + rank)
    return sorted(fused.items(), key=lambda kv: (-kv[1], str(kv[0])))


rrf = reciprocal_rank_fusion


def _stale_info(ch: dict, query: dict) -> tuple[bool, str | None]:
    meta = ch.get("metadata") or {}
    status = _norm(meta.get("status") or ch.get("status"))
    superseded_by = ch.get("superseded_by") or meta.get("superseded_by")
    if superseded_by:
        return True, f"superseded_by {superseded_by}"
    if ch.get("stale") is True or meta.get("stale") is True or meta.get("superseded") is True or status in _STALE_STATUSES:
        return True, str(meta.get("stale_reason") or f"status {status or 'stale'}")
    if meta.get("stale_reason"):
        return True, str(meta["stale_reason"])
    ref = query.get("service_date")
    if ref:
        end = ch.get("effective_to")
        if end and str(end)[:10] < str(ref)[:10]:
            return True, f"effective_to {end} precedes service_date {ref}"
    return False, None


def _conflict_keys(ch: dict) -> list[tuple]:
    meta = ch.get("metadata") or {}
    scope = (str(ch.get("cube") or ""), _norm(ch.get("payer")), _norm(ch.get("market")),
             _norm(ch.get("product")), str(ch.get("tenant") or "global"))
    keys = []
    clause = ch.get("clause") or meta.get("clause")
    if clause:
        keys.append(("clause",) + scope + (_norm(clause),))
    topic = meta.get("conflict_key") or meta.get("topic")
    if topic:
        keys.append(("topic",) + scope + (_norm(topic),))
    return keys


def _content_sig(ch: dict) -> str:
    text = " ".join(str(ch.get("text") or "").lower().split())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _find_conflicts(pairs: list[tuple[str, dict]]) -> dict[str, tuple[bool, list[str], str | None]]:
    conflict: dict[str, set[str]] = {cid: set() for cid, _ in pairs}
    reasons: dict[str, list[str]] = {cid: [] for cid, _ in pairs}
    standalone: set[str] = set()
    by_ref: dict[str, set[str]] = defaultdict(set)
    groups: dict[tuple, list[tuple[str, str]]] = defaultdict(list)
    for cid, ch in pairs:
        for ref in (cid, ch.get("doc_id"), ch.get("source")):
            if ref:
                by_ref[str(ref)].add(cid)
        meta = ch.get("metadata") or {}
        if meta.get("conflict") is True:
            standalone.add(cid)
            reasons[cid].append("marked conflicting")
        sig = _content_sig(ch)
        for key in _conflict_keys(ch):
            groups[key].append((cid, sig))
    for key, members in groups.items():
        sigs = {sig for _, sig in members}
        if len(sigs) <= 1:
            continue
        for cid, sig in members:
            others = sorted(o for o, s in members if o != cid and s != sig)
            if others:
                conflict[cid].update(others)
                reasons[cid].append(f"conflicting sources share {key[0]} {key[-1]}")
    for cid, ch in pairs:
        meta = ch.get("metadata") or {}
        refs = meta.get("conflicts_with")
        if isinstance(refs, str):
            refs = [refs]
        for ref in refs or []:
            for other in sorted(by_ref.get(str(ref), set())):
                if other == cid:
                    continue
                conflict[cid].add(other)
                conflict[other].add(cid)
                reasons[cid].append(f"explicit conflict with {ref}")
                reasons[other].append(f"explicit conflict with {ref}")
    out = {}
    for cid, _ in pairs:
        joined = "; ".join(dict.fromkeys(reasons[cid]))
        is_conflict = bool(conflict[cid]) or cid in standalone
        out[cid] = (is_conflict, sorted(conflict[cid]), joined or None)
    return out


class CubeRetriever:
    def __init__(self, index: RetrievalIndex, tenant: str | None = None, reranker=None, rrf_k: int = 60):
        if index.tenant and tenant and index.tenant != tenant:
            raise PermissionError("retriever tenant does not match its index")
        self.index = index
        self.tenant = tenant or index.tenant
        self.reranker = reranker if reranker is not None else HeuristicReranker()
        self.rrf_k = int(rrf_k)

    def search(self, query, k: int | None = None) -> list[dict]:
        q = parse_query(query)
        if self.tenant:
            asked = q.get("tenant")
            if asked and asked != self.tenant:
                return []  # fail closed: a bound retriever never answers for another tenant
            q["tenant"] = self.tenant
        limit = int(k or q["k"])
        if limit <= 0:
            return []
        candidates = [(cid, ch) for cid, ch in self.index.chunks.items() if _in_scope(ch, q)]
        if not candidates:
            return []
        cids = [cid for cid, _ in candidates]
        task = q["task"]

        bm25_obj = getattr(self.index, "bm25", None)
        if bm25_obj is None:
            bm25_obj = BM25({cid: ch["text"] for cid, ch in candidates})
        bm25_raw = bm25_obj.scores(task)
        bm25_scores = {cid: float(bm25_raw.get(cid, 0.0)) for cid in cids}
        bm25_ranked = sorted(cids, key=lambda cid: (-bm25_scores[cid], str(cid)))

        q_vec = self.index.embedder.embed(task)
        vec_scores: dict[str, float] = {}
        for cid in cids:
            if cid in self.index.vectors:
                vec_scores[cid] = float(self.index.vectors[cid] @ q_vec)
            else:
                vec_scores[cid] = 0.0
        vec_ranked = sorted(cids, key=lambda cid: (-max(0.0, vec_scores[cid]), -vec_scores[cid], str(cid)))

        fused = reciprocal_rank_fusion([bm25_ranked, vec_ranked], k=self.rrf_k)
        fused_raw = {cid: score for cid, score in fused}
        max_rrf = max(fused_raw.values()) if fused_raw else 0.0
        conflicts = _find_conflicts(candidates)
        q_tokens = set(_tokens(task))
        scored = []
        for cid, ch in candidates:
            d_tokens = set(_tokens(ch["text"]))
            lexical = len(q_tokens & d_tokens) / len(q_tokens) if q_tokens else 0.0
            vec = vec_scores.get(cid, 0.0)
            raw_rrf = fused_raw.get(cid, 0.0)
            rrf_norm = raw_rrf / max_rrf if max_rrf else 0.0
            cdef = CUBES[ch["cube"]]
            authority = cdef.authority_rank / 5.0
            freshness = _freshness(ch, q.get("service_date"))
            base_score = rrf_norm + 0.05 * authority + 0.02 * freshness
            stale, stale_reason = _stale_info(ch, q)
            conflict, conflict_ids, conflict_reason = conflicts.get(cid, (False, [], None))
            cite_block = citation(ch)
            res = {
                **cite_block,
                "citation": cite_block,
                "text": ch["text"],
                "score": round(base_score, 6),
                "base_score": round(base_score, 6),
                "hybrid": round(rrf_norm, 6),
                "rrf": round(raw_rrf, 6),
                "bm25": round(bm25_scores.get(cid, 0.0), 6),
                "lexical": round(lexical, 6),
                "vector": round(vec, 6),
                "authority": authority,
                "freshness": freshness,
                "tenant": ch.get("tenant") or "global",
                "treated_as_data": True,
                "injection_signals": injection_signals(ch["text"]),
                "trusted_instructions": False,
                "stale": stale,
                "stale_reason": stale_reason,
                "conflict": conflict,
                "conflicting_chunk_ids": conflict_ids,
                "conflict_reason": conflict_reason,
                "retrievers": ["bm25", "semantic"],
            }
            scored.append(res)
        scored.sort(key=lambda r: (-float(r["base_score"]), str(r["chunk_id"])))
        ranked = self.reranker.rerank(q, scored) if self.reranker is not None else scored
        return ranked[:limit]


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


def mrr_at_k(retrieved_ids: list[str], relevant_ids, k: int | None = None) -> float:
    relevant = set(relevant_ids)
    top = retrieved_ids[:k] if k is not None else list(retrieved_ids)
    for rank, cid in enumerate(top, 1):
        if cid in relevant:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(retrieved_ids: list[str], relevant_ids, k: int) -> float:
    top = list(retrieved_ids[:k])
    if isinstance(relevant_ids, dict):
        gains = {cid: float(g) for cid, g in relevant_ids.items()}
    else:
        gains = {cid: 1.0 for cid in relevant_ids}
    if not gains:
        return 0.0

    def dcg(ids):
        return sum(gains.get(cid, 0.0) / math.log2(i + 2) for i, cid in enumerate(ids))

    ideal = sorted(gains.values(), reverse=True)[:k]
    idcg = sum(g / math.log2(i + 2) for i, g in enumerate(ideal))
    return (dcg(top) / idcg) if idcg else 0.0


def citation_precision_at_k(retrieved: list, relevant_ids, k: int) -> float:
    """Fraction of returned citations that are relevant and carry complete provenance."""
    relevant = set(relevant_ids)
    top = list(retrieved[:k])
    if not top:
        return 0.0
    good = 0
    for item in top:
        if isinstance(item, dict):
            cid = item.get("chunk_id")
            prov = item.get("citation") if isinstance(item.get("citation"), dict) else item
            complete = bool(prov.get("doc_id") and prov.get("source")
                            and (prov.get("page") is not None or prov.get("clause")))
        else:
            cid, complete = item, False
        if cid in relevant and complete:
            good += 1
    return good / len(top)


mrr = mrr_at_k
citation_precision = citation_precision_at_k


__all__ = [
    "CubeRetriever", "citation_precision", "citation_precision_at_k", "mrr", "mrr_at_k",
    "ndcg_at_k", "parse_query", "precision_at_k", "recall_at_k", "reciprocal_rank_fusion", "rrf",
]
