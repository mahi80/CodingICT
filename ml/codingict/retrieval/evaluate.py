"""Synthetic RAG evaluation benchmark: baseline vs BM25 + semantic + RRF + reranker.

IMPORTANT: every query and judged chunk in ``SYNTHETIC_QUERIES`` is authored for this repository and is
synthetic. It is useful for regression testing and relative comparisons, not for claiming production accuracy.
A real evaluation set needs queries and relevance judgements labelled by certified coders on licensed content.
"""
from __future__ import annotations

import json
from statistics import mean

from .cite import citation
from .cubes import CUBES
from .ingest import HashingEmbedder, RetrievalIndex, make_embedder
from .rerank import CrossEncoderReranker, HeuristicReranker
from .search import (
    CubeRetriever,
    _freshness,
    _in_scope,
    _tokens,
    citation_precision_at_k,
    mrr_at_k,
    ndcg_at_k,
    parse_query,
    recall_at_k,
)

SYNTHETIC_NOTE = (
    "Synthetic evaluation set authored in-repo; not coder-labelled production data. "
    "A real benchmark requires certified coders to label queries against licensed documents."
)

# Each entry: (doc_id, text, kwargs for RetrievalIndex.add_document)
SYNTHETIC_DOCUMENTS = [
    ("cg_htn", "Hypertension coding guidance: report essential hypertension as I10 when documented as active "
               "and use additional codes for heart failure or chronic kidney disease.",
     dict(cube="coding_guidance", source="CMS Coding Clinic (synthetic sample)", license="public-domain",
          version="2026.4", effective_from="2026-01-01", clause="4.2", page=12)),
    ("cg_dm", "Diabetes mellitus coding: type 2 diabetes without complications is E11.9; link insulin use to "
              "E11.9 when the documentation supports it.",
     dict(cube="coding_guidance", source="CMS Coding Clinic (synthetic sample)", license="public-domain",
          version="2026.4", effective_from="2026-01-01", clause="4.5", page=18)),
    ("cg_asthma", "Asthma coding guidance: use J45.909 for unspecified asthma with uncomplicated severity and "
                  "document any acute exacerbation.",
     dict(cube="coding_guidance", source="CMS Coding Clinic (synthetic sample)", license="public-domain",
          version="2026.4", effective_from="2026-01-01", clause="6.1", page=31)),
    ("cg_sepsis", "Sepsis coding requires documented systemic infection and organ dysfunction; sequence severe "
                  "sepsis with R65.20 when acute organ dysfunction is present.",
     dict(cube="coding_guidance", source="CMS Coding Clinic (synthetic sample)", license="public-domain",
          version="2026.4", effective_from="2026-01-01", clause="8.4", page=44)),
    ("cg_stale", "Hypertension coding guidance: use 401.9 for essential hypertension.",
     dict(cube="coding_guidance", source="Old manual (synthetic sample)", license="public-domain",
          version="2024.1", effective_from="2024-01-01", effective_to="2025-12-31", clause="4.2", page=9)),
    ("pp_room_aetna", "Aetna room rent cap is 1% of sum insured per day for shared room; ICU stays are subject "
                      "to the ICU sub-limit.",
     dict(cube="payer_policy", source="Aetna schedule (synthetic sample)", license="licensed", tenant="tenant-a",
          payer="Aetna", market="US", product="inpatient", version="2026.1", effective_from="2026-01-01",
          clause="3.1", page=4)),
    ("pp_room_aetna_in", "Aetna India room rent cap is 1% of sum insured per day for shared room; ICU cap is "
                         "2% per day.",
     dict(cube="payer_policy", source="Aetna India schedule (synthetic sample)", license="licensed",
          tenant="tenant-a", payer="Aetna", market="IN", product="inpatient", version="2026.1",
          effective_from="2026-01-01", clause="3.1", page=3)),
    ("pp_room_bcbs", "BlueCross room rent cap is 2% of sum insured per day; a single private room is allowed "
                     "when medically necessary.",
     dict(cube="payer_policy", source="BlueCross schedule (synthetic sample)", license="licensed",
          tenant="tenant-a", payer="BlueCross", market="US", product="inpatient", version="2026.1",
          effective_from="2026-01-01", clause="3.1", page=6)),
    ("pp_room_medicare", "Medicare room rent cap is $0 for semi-private accommodation; a deductible applies "
                         "per benefit period.",
     dict(cube="payer_policy", source="Medicare schedule (synthetic sample)", license="licensed",
          tenant="tenant-a", payer="Medicare", market="US", product="inpatient", version="2026.1",
          effective_from="2026-01-01", clause="4.2", page=7)),
    ("pp_deductible_us", "Aetna annual deductible is $1,500 per member and the out-of-pocket maximum is $6,000.",
     dict(cube="payer_policy", source="Aetna schedule (synthetic sample)", license="licensed",
          tenant="tenant-a", payer="Aetna", market="US", product="inpatient", version="2026.1",
          effective_from="2026-01-01", clause="2.2", page=2)),
    ("pp_waiting_aetna", "Aetna waiting period for pre-existing conditions is 24 months; emergency admissions "
                         "are exempt from the waiting period.",
     dict(cube="payer_policy", source="Aetna India schedule (synthetic sample)", license="licensed",
          tenant="tenant-a", payer="Aetna", market="IN", product="inpatient", version="2026.1",
          effective_from="2026-01-01", clause="5.1", page=8)),
    ("pp_cataract_aetna", "Aetna cataract surgery daycare benefit is capped at INR 75,000 per eye and requires "
                          "pre-authorisation.",
     dict(cube="payer_policy", source="Aetna India schedule (synthetic sample)", license="licensed",
          tenant="tenant-a", payer="Aetna", market="IN", product="daycare", version="2026.1",
          effective_from="2026-01-01", clause="7.3", page=11)),
    ("pp_maternity_aetna", "Aetna maternity benefit waiting period is 9 months and covers normal delivery at "
                           "INR 50,000.",
     dict(cube="payer_policy", source="Aetna India schedule (synthetic sample)", license="licensed",
          tenant="tenant-a", payer="Aetna", market="IN", product="inpatient", version="2026.1",
          effective_from="2026-01-01", clause="5.4", page=9)),
    ("pp_room_aetna_old", "Aetna room rent cap is 0.5% of sum insured per day for shared room.",
     dict(cube="payer_policy", source="Aetna schedule 2024 (synthetic sample)", license="licensed",
          tenant="tenant-a", payer="Aetna", market="US", product="inpatient", version="2024.1",
          effective_from="2024-01-01", effective_to="2024-12-31", clause="3.1", page=1)),
    ("pp_room_tenant_b", "Tenant B confidential Aetna room rent cap is 9% of sum insured per day for shared room.",
     dict(cube="payer_policy", source="Tenant B schedule (synthetic sample)", license="licensed",
          tenant="tenant-b", payer="Aetna", market="US", product="inpatient", version="2026.1",
          effective_from="2026-01-01", clause="3.1", page=5)),
]

SYNTHETIC_QUERIES = [
    {"id": "q01", "task": "essential hypertension ICD-10 code active", "cube": "coding_guidance",
     "service_date": "2026-06-01", "relevant": ["cg_htn#000"]},
    {"id": "q02", "task": "type 2 diabetes without complications insulin coding", "cube": "coding_guidance",
     "service_date": "2026-06-01", "relevant": ["cg_dm#000"]},
    {"id": "q03", "task": "unspecified asthma acute exacerbation coding", "cube": "coding_guidance",
     "service_date": "2026-06-01", "relevant": ["cg_asthma#000"]},
    {"id": "q04", "task": "sepsis organ dysfunction sequencing R65.20", "cube": "coding_guidance",
     "service_date": "2026-06-01", "relevant": ["cg_sepsis#000"]},
    {"id": "q05", "task": "patient with high blood pressure what diagnosis code", "cube": "coding_guidance",
     "service_date": "2026-06-01", "relevant": ["cg_htn#000"]},
    {"id": "q06", "task": "sugar disease with insulin documentation", "cube": "coding_guidance",
     "service_date": "2026-06-01", "relevant": ["cg_dm#000"]},
    {"id": "q07", "task": "breathing attack unspecified asthma", "cube": "coding_guidance",
     "service_date": "2026-06-01", "relevant": ["cg_asthma#000"]},
    {"id": "q08", "task": "room rent cap Aetna shared room", "cube": "payer_policy", "tenant": "tenant-a",
     "payer": "Aetna", "market": "US", "service_date": "2026-06-01", "relevant": ["pp_room_aetna#000"]},
    {"id": "q09", "task": "Aetna annual deductible out of pocket maximum", "cube": "payer_policy",
     "tenant": "tenant-a", "payer": "Aetna", "market": "US", "service_date": "2026-06-01",
     "relevant": ["pp_deductible_us#000"]},
    {"id": "q10", "task": "Aetna pre-existing condition waiting period India", "cube": "payer_policy",
     "tenant": "tenant-a", "payer": "Aetna", "market": "IN", "service_date": "2026-06-01",
     "relevant": ["pp_waiting_aetna#000"]},
    {"id": "q11", "task": "cataract eye surgery daycare coverage limit", "cube": "payer_policy",
     "tenant": "tenant-a", "payer": "Aetna", "market": "IN", "product": "daycare", "service_date": "2026-06-01",
     "relevant": ["pp_cataract_aetna#000"]},
    {"id": "q12", "task": "maternity normal delivery waiting period", "cube": "payer_policy",
     "tenant": "tenant-a", "payer": "Aetna", "market": "IN", "service_date": "2026-06-01",
     "relevant": ["pp_maternity_aetna#000"]},
    {"id": "q13", "task": "Medicare semi-private room deductible", "cube": "payer_policy", "tenant": "tenant-a",
     "payer": "Medicare", "market": "US", "service_date": "2026-06-01", "relevant": ["pp_room_medicare#000"]},
    {"id": "q14", "task": "Tenant B confidential Aetna room rent cap 9%", "cube": "payer_policy",
     "tenant": "tenant-a", "payer": "Aetna", "market": "US", "service_date": "2026-06-01",
     "relevant": ["pp_room_aetna#000"]},
]


def build_index(embedder=None) -> RetrievalIndex:
    idx = RetrievalIndex(embedder=embedder)
    for doc_id, text, kwargs in SYNTHETIC_DOCUMENTS:
        idx.add_document(doc_id, text, **kwargs)
    return idx


def _legacy_in_scope(ch: dict, query: dict) -> bool:
    """The pre-upgrade scope filter: licence, tenant, payer, service date/edition only."""
    if not ch.get("licensed") or not ch.get("license"):
        return False
    if ch.get("cube") not in CUBES:
        return False
    if query.get("cubes") and ch.get("cube") not in query["cubes"]:
        return False
    q_tenant = query.get("tenant")
    c_tenant = ch.get("tenant") or "global"
    if c_tenant != "global" and (not q_tenant or c_tenant != q_tenant):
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
        from ..codeset import edition_for
        edition = ch.get("edition")
        if edition:
            want = f"FY{edition_for(day)}"
            got = edition if str(edition).upper().startswith("FY") else f"FY{edition}"
            if got.upper() != want:
                return False
    return True


def baseline_search(index: RetrievalIndex, query, k: int | None = None) -> list[dict]:
    """Reproduce the pre-upgrade lexical + HashingEmbedder scoring as the benchmark baseline."""
    q = parse_query(query)
    limit = int(k or q["k"])
    q_tokens = _tokens(q["task"])
    hashing = HashingEmbedder()
    q_vec = hashing.embed(q["task"])
    scored = []
    for cid, ch in index.chunks.items():
        if not _legacy_in_scope(ch, q):
            continue
        d_tokens = _tokens(ch["text"])
        lexical = (len(set(q_tokens) & set(d_tokens)) / len(set(q_tokens))) if q_tokens else 0.0
        vec = float(hashing.embed(ch["text"]) @ q_vec)
        hybrid = 0.5 * lexical + 0.5 * max(0.0, vec)
        cdef = CUBES[ch["cube"]]
        authority = cdef.authority_rank / 5.0
        freshness = _freshness(ch, q.get("service_date"))
        scored.append({
            **citation(ch),
            "text": ch["text"],
            "score": round(hybrid + 0.05 * authority + 0.02 * freshness, 6),
            "hybrid": round(hybrid, 6),
        })
    scored.sort(key=lambda r: (-r["score"], str(r["chunk_id"])))
    return scored[:limit]


def _mean_metrics(results_by_query: dict[str, list[dict]], queries: list[dict]) -> dict:
    rows = []
    for q in queries:
        results = results_by_query[q["id"]]
        ids = [r["chunk_id"] for r in results]
        relevant = q["relevant"]
        rows.append({
            "query": q["id"],
            "recall@5": recall_at_k(ids, relevant, 5),
            "recall@10": recall_at_k(ids, relevant, 10),
            "mrr@10": mrr_at_k(ids, relevant, 10),
            "ndcg@10": ndcg_at_k(ids, relevant, 10),
            "citation_precision@5": citation_precision_at_k(results, relevant, 5),
            "citation_precision@10": citation_precision_at_k(results, relevant, 10),
        })
    keys = ["recall@5", "recall@10", "mrr@10", "ndcg@10", "citation_precision@5", "citation_precision@10"]
    return {
        "aggregate": {key: round(mean(row[key] for row in rows), 4) for key in keys},
        "per_query": rows,
    }


def run_benchmark(embedder=None, *, embedder_name: str | None = None, model_name: str | None = None,
                  reranker=None, reranker_name: str = "heuristic",
                  reranker_model: str = "BAAI/bge-reranker-v2-m3") -> dict:
    """Evaluate baseline and upgraded retrievers on the synthetic set and check tenant leakage."""
    if embedder is None:
        emb = make_embedder(embedder_name or "hashing", model_name=model_name)
    else:
        emb = embedder
    if reranker is None:
        if reranker_name == "cross-encoder":
            reranker = CrossEncoderReranker(reranker_model, device="cpu")
        else:
            reranker = HeuristicReranker()
    upgraded_index = build_index(emb)
    baseline_index = build_index(HashingEmbedder())
    retriever = CubeRetriever(upgraded_index, reranker=reranker)
    baseline_results = {q["id"]: baseline_search(baseline_index, {**q, "k": 10}) for q in SYNTHETIC_QUERIES}
    upgraded_results = {q["id"]: retriever.search({**q, "k": 10}) for q in SYNTHETIC_QUERIES}
    leakage_probe = {"task": "Tenant B confidential Aetna room rent cap 9%", "cube": "payer_policy",
                     "tenant": "tenant-a", "k": 20}
    baseline_leaks = [r["chunk_id"] for r in baseline_search(baseline_index, leakage_probe)
                      if r.get("tenant") not in ("global", "tenant-a")]
    upgraded_leaks = [r["chunk_id"] for r in retriever.search(leakage_probe)
                      if r.get("tenant") not in ("global", "tenant-a")]
    return {
        "dataset": "synthetic",
        "note": SYNTHETIC_NOTE,
        "embedder": getattr(emb, "model_name", type(emb).__name__),
        "reranker": getattr(reranker, "name", type(reranker).__name__),
        "baseline": _mean_metrics(baseline_results, SYNTHETIC_QUERIES),
        "upgraded": _mean_metrics(upgraded_results, SYNTHETIC_QUERIES),
        "cross_tenant_leakage": {
            "rows_total": sum(1 for q in SYNTHETIC_QUERIES if q.get("tenant")),
            "baseline_leaks": baseline_leaks,
            "upgraded_leaks": upgraded_leaks,
            "passed": not baseline_leaks and not upgraded_leaks,
        },
        "stale_conflict_flags": _flag_probe(upgraded_index),
    }


def _flag_probe(index: RetrievalIndex) -> dict:
    """Small deterministic probes for stale and conflict flags on synthetic copies."""
    probe = RetrievalIndex(embedder=index.embedder)
    for cid, ch in index.chunks.items():
        if cid in {d[0] + "#000" for d in SYNTHETIC_DOCUMENTS}:
            probe.add(dict(ch))
    probe.add_document(
        "conflict_v2", "Aetna room rent cap is 1.5% of sum insured per day for shared room.",
        cube="payer_policy", source="Aetna schedule (synthetic sample)", license="licensed", tenant="tenant-a",
        payer="Aetna", market="US", product="inpatient", version="2026.1", effective_from="2026-01-01",
        clause="3.1", page=4,
    )
    ret = CubeRetriever(probe)
    conflict_hits = ret.search({"task": "Aetna room rent cap shared room", "tenant": "tenant-a", "payer": "Aetna",
                                "market": "US", "service_date": "2026-06-01", "k": 5})
    stale_hits = ret.search({"task": "hypertension coding guidance", "service_date": "2026-06-01",
                             "include_stale": True, "k": 10})
    return {
        "conflict_flagged": any(r.get("conflict") for r in conflict_hits),
        "conflict_chunk_ids": sorted({cid for r in conflict_hits if r.get("conflict")
                                      for cid in r.get("conflicting_chunk_ids", [])}),
        "stale_flagged": any(r.get("stale") for r in stale_hits if r.get("chunk_id") == "cg_stale#000"),
    }


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Run the synthetic retrieval benchmark")
    parser.add_argument("--embedder", default="sentence", choices=["hashing", "sentence"])
    parser.add_argument("--model", default="Stern5497/sbert-legal-xlm-roberta-base")
    parser.add_argument("--reranker", default="heuristic", choices=["heuristic", "cross-encoder"])
    parser.add_argument("--reranker-model", default="BAAI/bge-reranker-v2-m3")
    args = parser.parse_args(argv)
    result = run_benchmark(embedder_name=args.embedder, model_name=args.model, reranker_name=args.reranker,
                           reranker_model=args.reranker_model)
    print(json.dumps(result, indent=2))
    return 0 if result["cross_tenant_leakage"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
