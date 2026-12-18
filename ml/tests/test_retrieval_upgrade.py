"""Milestone 3: BM25 + semantic embeddings + RRF + reranker + filters + provenance flags + tools."""

from __future__ import annotations

import pytest
import numpy as np

from codingict import tenant as tenancy
from codingict.intelligence import tools
from codingict.intelligence.schemas import SideEffect, ToolError
from codingict.intelligence.trace import Trace
from codingict.retrieval import (
    BM25,
    CubeRetriever,
    CrossEncoderReranker,
    HashingEmbedder,
    HeuristicReranker,
    RetrievalIndex,
    RetrievalService,
    SentenceTransformerEmbedder,
    citation_precision_at_k,
    make_embedder,
    mrr_at_k,
    ndcg_at_k,
    reciprocal_rank_fusion,
    reset_service,
)
from codingict.retrieval.evaluate import SYNTHETIC_NOTE, run_benchmark


def _corpus():
    idx = RetrievalIndex()
    ids = {}
    ids["guide"] = idx.add_document(
        "guide", "Hypertension coding guidance: code essential hypertension as I10 when active.",
        cube="coding_guidance", source="Coding manual", license="public-domain", version="2026.4",
        effective_from="2026-01-01", clause="4.2", page=12, market="US", product="inpatient")[0]["chunk_id"]
    ids["asthma"] = idx.add_document(
        "asthma", "Asthma coding guidance: use J45.909 for unspecified asthma.",
        cube="coding_guidance", source="Coding manual", license="public-domain", version="2026.4",
        effective_from="2026-01-01", clause="6.1", page=31, market="US")[0]["chunk_id"]
    ids["aetna_us"] = idx.add_document(
        "aetna-us", "Aetna room rent cap is 1% of sum insured per day for a shared room.",
        cube="payer_policy", source="Aetna US schedule", license="licensed", tenant="tenant-a",
        payer="Aetna", market="US", product="inpatient", effective_from="2026-01-01", clause="3.1", page=4)[0]["chunk_id"]
    ids["aetna_in"] = idx.add_document(
        "aetna-in", "Aetna India room rent cap is 1% of sum insured per day for a shared room.",
        cube="payer_policy", source="Aetna India schedule", license="licensed", tenant="tenant-a",
        payer="Aetna", market="IN", product="inpatient", effective_from="2026-01-01", clause="3.1", page=3)[0]["chunk_id"]
    ids["aetna_daycare"] = idx.add_document(
        "aetna-daycare", "Aetna cataract daycare benefit is capped at INR 75,000 per eye.",
        cube="payer_policy", source="Aetna India schedule", license="licensed", tenant="tenant-a",
        payer="Aetna", market="IN", product="daycare", effective_from="2026-01-01", clause="7.3", page=11)[0]["chunk_id"]
    ids["aetna_old"] = idx.add_document(
        "aetna-old", "Aetna room rent cap was 0.5% of sum insured per day for a shared room.",
        cube="payer_policy", source="Aetna US old schedule", license="licensed", tenant="tenant-a",
        payer="Aetna", market="US", product="inpatient", effective_from="2024-01-01",
        effective_to="2024-12-31", clause="3.0", page=1)[0]["chunk_id"]
    ids["tenant_b"] = idx.add_document(
        "tenant-b", "Tenant B confidential Aetna room rent cap 9% shared room secretword.",
        cube="payer_policy", source="Tenant B schedule", license="licensed", tenant="tenant-b",
        payer="Aetna", market="US", product="inpatient", effective_from="2026-01-01", page=9)[0]["chunk_id"]
    return idx, ids


# --------------------------------------------------------------------------- lexical/semantic/fusion components
def test_bm25_ranks_matching_documents_and_handles_empty_corpus():
    bm = BM25()
    assert bm.scores("anything") == {}
    bm.add("a", "hypertension coding guidance I10")
    bm.add("b", "asthma coding guidance J45.909")
    bm.add("c", "unrelated administrative memo")
    scores = bm.scores("hypertension I10")
    assert scores["a"] > scores["b"] == 0.0
    assert [cid for cid, _ in bm.search("hypertension I10", k=2)] == ["a"]


def test_sentence_transformer_embedder_is_lazy_normalised_and_injectable():
    class FakeModel:
        def __init__(self):
            self.calls = 0

        def get_sentence_embedding_dimension(self):
            return 4

        def encode(self, texts, normalize_embeddings=True, show_progress_bar=False):
            self.calls += 1
            return np.array([[3.0, 4.0, 0.0, 0.0] if "hypertension" in t else [0.0, 0.0, 1.0, 0.0]
                             for t in texts], dtype=np.float32)

    fake = FakeModel()
    emb = SentenceTransformerEmbedder("fake/model", model=fake)
    assert fake.calls == 0  # lazy: constructing does not load/encode
    v = emb.embed("hypertension coding")
    assert np.allclose(v, [0.6, 0.8, 0.0, 0.0])
    assert emb.dim == 4
    many = emb.embed_many(["hypertension", "asthma"])
    assert many.shape == (2, 4) and np.allclose(np.linalg.norm(many, axis=1), 1.0)
    assert emb.embed_many([]).shape == (0, 4)


def test_make_embedder_uses_hashing_by_default_and_env_override(monkeypatch):
    assert isinstance(make_embedder(), HashingEmbedder)
    monkeypatch.setenv("CODINGICT_EMBEDDER", "sentence")
    monkeypatch.setenv("CODINGICT_EMBEDDER_MODEL", "some/model")
    emb = make_embedder()
    assert isinstance(emb, SentenceTransformerEmbedder) and emb.model_name == "some/model"
    with pytest.raises(ValueError):
        make_embedder("unknown", model_name="x")


def test_reciprocal_rank_fusion_merges_rankings_with_weights():
    fused = dict(reciprocal_rank_fusion([["a", "b"], ["b", "c"]], k=1))
    # b: 1/3 + 1/2 = 5/6; a: 1/2; c: 1/3
    assert fused["b"] > fused["a"] > fused["c"]
    weighted = dict(reciprocal_rank_fusion([["a"], ["b"]], k=0, weights=[0.25, 1.0]))
    assert weighted["b"] > weighted["a"]


def test_cube_retriever_fuses_bm25_semantic_and_applies_custom_reranker():
    idx, ids = _corpus()
    ret = CubeRetriever(idx)
    res = ret.search({"task": "hypertension essential I10", "k": 5})
    assert res and res[0]["chunk_id"] == ids["guide"]
    hit = res[0]
    assert hit["bm25"] > 0.0 and hit["rrf"] > 0.0
    assert hit["retrievers"] == ["bm25", "semantic"]
    assert hit["doc_id"] == "guide" and hit["page"] == 12 and hit["clause"] == "4.2"
    assert hit["citation"]["doc_id"] == "guide" and hit["citation"]["content_sha256"]
    assert hit["stale"] is False and hit["conflict"] is False

    class ReverseReranker:
        def rerank(self, query, results):
            return [dict(r, score=-i) for i, r in enumerate(reversed(results))]

    reversed_hits = CubeRetriever(idx, reranker=ReverseReranker()).search(
        {"task": "hypertension essential I10", "cube": "coding_guidance", "k": 5})
    assert reversed_hits[0]["chunk_id"] == ids["asthma"]


def test_cross_encoder_reranker_uses_injected_model_and_orders_by_score():
    class FakeCE:
        def predict(self, pairs):
            return [0.1 if "asthma" in doc else 0.9 for _, doc in pairs]

    reranker = CrossEncoderReranker("fake/ce", model=FakeCE())
    results = [
        {"chunk_id": "a", "text": "asthma guidance", "base_score": 0.9, "score": 0.9},
        {"chunk_id": "b", "text": "hypertension guidance", "base_score": 0.5, "score": 0.5},
    ]
    out = reranker.rerank({"task": "q"}, results)
    assert [r["chunk_id"] for r in out] == ["b", "a"]
    assert out[0]["rerank_score"] == 0.9


# --------------------------------------------------------------------------- metadata filters and provenance
def test_metadata_filters_market_payer_product_dates_and_tenant():
    idx, ids = _corpus()
    ret = CubeRetriever(idx)
    q = {"task": "Aetna room rent cap shared room", "cube": "payer_policy", "tenant": "tenant-a",
         "payer": "Aetna", "market": "US", "product": "inpatient", "service_date": "2026-06-01", "k": 10}
    got = ret.search(q)
    got_ids = {r["chunk_id"] for r in got}
    assert ids["aetna_us"] in got_ids
    assert ids["aetna_in"] not in got_ids and ids["aetna_daycare"] not in got_ids
    assert ids["aetna_old"] not in got_ids and ids["tenant_b"] not in got_ids
    assert all(r["market"] in (None, "US") for r in got)
    assert all(r["tenant"] in ("global", "tenant-a") for r in got)

    in_only = ret.search({**q, "market": "IN"})
    assert {r["chunk_id"] for r in in_only} == {ids["aetna_in"]}
    daycare = ret.search({**q, "market": "IN", "product": "daycare"})
    assert {r["chunk_id"] for r in daycare} == {ids["aetna_daycare"]}
    # effective_from/effective_to window overlap
    early = ret.search({**q, "effective_to": "2023-12-31", "service_date": None})
    assert early == []
    in_window = ret.search({**q, "effective_from": "2025-06-01", "effective_to": "2025-12-31",
                            "service_date": None})
    assert in_window == []  # 2026 policy starts after requested window
    old_window = ret.search({**q, "effective_from": "2024-06-01", "service_date": None})
    assert ids["aetna_old"] in {r["chunk_id"] for r in old_window} or ids["aetna_us"] in {
        r["chunk_id"] for r in old_window}


def test_stale_sources_are_filtered_by_default_and_flagged_when_included():
    idx = RetrievalIndex()
    stale_meta = idx.add_document(
        "stale-meta", "Hypertension coding guidance superseded wording.",
        cube="coding_guidance", source="old", license="public-domain", effective_from="2026-01-01",
        metadata={"status": "superseded", "superseded_by": "v2"})[0]["chunk_id"]
    expired = idx.add_document(
        "expired", "Hypertension coding guidance expired wording.",
        cube="coding_guidance", source="old", license="public-domain",
        effective_from="2024-01-01", effective_to="2025-12-31")[0]["chunk_id"]
    current = idx.add_document(
        "current", "Hypertension coding guidance current wording.",
        cube="coding_guidance", source="new", license="public-domain",
        effective_from="2026-01-01")[0]["chunk_id"]
    ret = CubeRetriever(idx)
    normal = ret.search({"task": "hypertension coding guidance", "service_date": "2026-06-01", "k": 10})
    normal_ids = {r["chunk_id"] for r in normal}
    assert expired not in normal_ids and current in normal_ids
    stale_hit = next(r for r in normal if r["chunk_id"] == stale_meta)
    assert stale_hit["stale"] is True and "superseded_by" in (stale_hit["stale_reason"] or "")

    with_old = ret.search({"task": "hypertension coding guidance", "service_date": "2026-06-01",
                           "include_stale": True, "k": 10})
    old_hit = next(r for r in with_old if r["chunk_id"] == expired)
    assert old_hit["stale"] is True and "effective_to" in (old_hit["stale_reason"] or "")


def test_conflicting_sources_are_flagged_and_both_sides_linked():
    idx = RetrievalIndex()
    first = idx.add_document(
        "policy-v1", "Aetna room rent cap is 1% of sum insured per day for shared room.",
        cube="payer_policy", source="Aetna schedule", license="licensed", tenant="tenant-a",
        payer="Aetna", market="US", product="inpatient", effective_from="2026-01-01", clause="3.1")[0]["chunk_id"]
    second = idx.add_document(
        "policy-v2", "Aetna room rent cap is 1.5% of sum insured per day for shared room.",
        cube="payer_policy", source="Aetna schedule update", license="licensed", tenant="tenant-a",
        payer="Aetna", market="US", product="inpatient", effective_from="2026-01-01", clause="3.1")[0]["chunk_id"]
    same_text = idx.add_document(
        "policy-duplicate", "Aetna room rent cap is 1% of sum insured per day for shared room.",
        cube="payer_policy", source="Aetna duplicate", license="licensed", tenant="tenant-a",
        payer="Aetna", market="US", product="inpatient", effective_from="2026-01-01", clause="3.1")[0]["chunk_id"]
    other_scope = idx.add_document(
        "policy-in", "Aetna room rent cap is 2% of sum insured per day for shared room.",
        cube="payer_policy", source="Aetna India schedule", license="licensed", tenant="tenant-a",
        payer="Aetna", market="IN", product="inpatient", effective_from="2026-01-01", clause="3.1")[0]["chunk_id"]
    res = CubeRetriever(idx).search({"task": "Aetna room rent cap shared room", "tenant": "tenant-a",
                                     "payer": "Aetna", "market": "US", "product": "inpatient",
                                     "effective_from": "2026-01-01", "k": 10})
    by_id = {r["chunk_id"]: r for r in res}
    assert by_id[first]["conflict"] is True and second in by_id[first]["conflicting_chunk_ids"]
    assert by_id[second]["conflict"] is True and first in by_id[second]["conflicting_chunk_ids"]
    assert by_id[same_text]["conflict"] is True  # differs from policy-v2 in the same scope
    assert other_scope not in by_id  # filtered by market; different scope would not conflict anyway
    assert all("conflicting sources" in (r["conflict_reason"] or "") for r in res if r["conflict"])
    assert by_id[first]["stale"] is False


def test_explicit_conflicts_with_metadata_marks_both_sources():
    idx = RetrievalIndex()
    a = idx.add_document("a", "Policy A says room rent is capped at one percent.", cube="payer_policy",
                         source="src-a", license="licensed", tenant="tenant-a", payer="Aetna", market="US",
                         effective_from="2026-01-01")[0]["chunk_id"]
    b = idx.add_document("b", "Policy B describes an unrelated vision benefit.", cube="payer_policy",
                         source="src-b", license="licensed", tenant="tenant-a", payer="Aetna", market="US",
                         effective_from="2026-01-01", metadata={"conflicts_with": "a"})[0]["chunk_id"]
    res = CubeRetriever(idx).search({"task": "policy room rent vision benefit", "tenant": "tenant-a",
                                     "payer": "Aetna", "market": "US", "k": 5})
    by_id = {r["chunk_id"]: r for r in res}
    assert by_id[b]["conflict"] and a in by_id[b]["conflicting_chunk_ids"]
    assert by_id[a]["conflict"] and b in by_id[a]["conflicting_chunk_ids"]


# --------------------------------------------------------------------------- read-only typed tools
def test_retrieval_tools_are_registered_read_only_and_typed():
    described = {t["name"]: t for t in tools.describe()}
    for name in ("coding_guideline_retrieval", "payer_policy_retrieval"):
        assert name in described
        assert described[name]["side_effect"] == SideEffect.READ.value
        assert described[name]["permission"] == "read"
        assert described[name]["markets"] == ["US", "IN"]
        assert described[name]["retries"] == 1
        assert described[name]["input"]["type"] == "object" and described[name]["output"]["type"] == "object"
    tr = Trace("t", "a@x")
    with pytest.raises(ToolError) as err:
        tools.run("coding_guideline_retrieval", {"query": ""}, permissions={"read"}, market="US", trace=tr)
    assert err.value.kind == "invalid_input"
    with pytest.raises(ToolError) as err:
        tools.run("payer_policy_retrieval", {"query": "room rent", "k": 99}, permissions={"read"},
                  market="US", trace=tr)
    assert err.value.kind == "invalid_input"


def test_retrieval_tools_enforce_tenant_cube_filters_and_return_citations():
    svc = reset_service()
    try:
        svc.add_document("guide", "Hypertension coding guidance: report I10 when active.",
                         cube="coding_guidance", source="Manual", license="public-domain",
                         effective_from="2026-01-01", clause="4.2", page=12, market="US")
        svc.add_document("aetna", "Aetna room rent cap is 1% per day for shared room.",
                         cube="payer_policy", source="Aetna schedule", license="licensed", tenant="tenant-a",
                         payer="Aetna", market="US", product="inpatient", effective_from="2026-01-01",
                         clause="3.1", page=4)
        svc.add_document("secret", "Tenant B secretword Aetna room rent cap 9%.",
                         cube="payer_policy", source="Tenant B", license="licensed", tenant="tenant-b",
                         payer="Aetna", market="US", product="inpatient", effective_from="2026-01-01",
                         clause="3.1", page=5)
        tr = Trace("t", "a@x")
        out = tools.run("coding_guideline_retrieval", {"query": "hypertension coding guidance"},
                        permissions={"read"}, market="US", trace=tr)
        assert out.count == 1 and out.results[0].chunk_id == "guide#000"
        assert out.results[0].citation["page"] == 12 and out.results[0].cube == "coding_guidance"
        assert tr.steps[-1]["tool"] == "coding_guideline_retrieval" and tr.steps[-1]["error"] is None

        payer = tools.run("payer_policy_retrieval",
                          {"query": "secretword room rent cap", "tenant": "tenant-a", "payer": "Aetna",
                           "market": "US", "service_date": "2026-06-01"},
                          permissions={"read"}, market="US", trace=Trace("t", "a@x"))
        ids = [r.chunk_id for r in payer.results]
        assert "aetna#000" in ids and "secret#000" not in ids
        assert payer.results[0].citation["clause"] == "3.1"
        assert payer.results[0].citation["source"] == "Aetna schedule"

        in_market = tools.run("payer_policy_retrieval",
                              {"query": "Aetna room rent cap", "tenant": "tenant-a", "payer": "Aetna",
                               "market": "IN"},
                              permissions={"read"}, market="IN", trace=Trace("t", "a@x"))
        assert in_market.count == 0

        tok = tenancy.current.set("tenant-a")
        try:
            # Context tenant is used when omitted, and an explicit other tenant is refused.
            ctx_out = tools.run("payer_policy_retrieval", {"query": "room rent cap Aetna"},
                                permissions={"read"}, market="US", trace=Trace("t", "a@x"))
            assert [r.chunk_id for r in ctx_out.results] == ["aetna#000"]
            override = tools.run("payer_policy_retrieval",
                                 {"query": "room rent cap Aetna", "tenant": "tenant-b"},
                                 permissions={"read"}, market="US", trace=Trace("t", "a@x"))
            assert override.count == 0
        finally:
            tenancy.current.reset(tok)
    finally:
        reset_service()


# --------------------------------------------------------------------------- metrics and synthetic evaluation
def test_metrics_mrr_ndcg_and_citation_precision():
    assert mrr_at_k(["x", "a", "b"], {"a"}) == 0.5
    assert mrr_at_k(["a", "b"], {"a"}) == 1.0
    assert ndcg_at_k(["a", "b"], {"a"}, 10) == pytest.approx(1.0)
    assert ndcg_at_k(["b", "a"], {"a"}, 10) == pytest.approx(1 / np.log2(3))
    results = [
        {"chunk_id": "a", "citation": {"doc_id": "d", "source": "s", "page": 1}},
        {"chunk_id": "b", "citation": {"doc_id": "d", "source": "s"}},
    ]
    assert citation_precision_at_k(results, {"a", "b"}, 2) == 0.5


def test_synthetic_benchmark_reports_metrics_and_passes_cross_tenant_leakage_test():
    result = run_benchmark(embedder=HashingEmbedder(), reranker_name="heuristic")
    assert result["dataset"] == "synthetic"
    assert "Synthetic" in SYNTHETIC_NOTE and "coder" in SYNTHETIC_NOTE.lower()
    for side in ("baseline", "upgraded"):
        agg = result[side]["aggregate"]
        for key in ("recall@5", "recall@10", "mrr@10", "ndcg@10",
                    "citation_precision@5", "citation_precision@10"):
            assert key in agg and 0.0 <= agg[key] <= 1.0
    assert result["upgraded"]["aggregate"]["mrr@10"] >= result["baseline"]["aggregate"]["mrr@10"]
    leak = result["cross_tenant_leakage"]
    assert leak["passed"] is True and leak["baseline_leaks"] == [] and leak["upgraded_leaks"] == []
    flags = result["stale_conflict_flags"]
    assert flags["conflict_flagged"] is True and flags["stale_flagged"] is True
