# RAG Evaluation

Evaluation of the Milestone 3 retrieval upgrade against the previous baseline in this repository.

## Scope and honesty about the data

**The evaluation set is synthetic.** All 15 chunks and 14 queries live in
`ml/codingict/retrieval/evaluate.py` (`SYNTHETIC_DOCUMENTS`, `SYNTHETIC_QUERIES`) and were written in-repo
for regression testing and relative comparison. No certified coder labelled these queries against licensed
payer or coding documents. A real evaluation set requires certified coders to author and label queries on
licensed content, including specialty mix, paraphrase style, negation and hard negatives from the actual
production corpus.

The synthetic set deliberately includes:

- coding-guidance questions (exact term and paraphrase queries),
- payer-policy questions with `tenant`, `payer`, `market`, `product` and service-date filters,
- an expired 2024 policy and an expired 2025 guideline as hard negatives,
- a tenant-b policy that must never appear in a tenant-a result,
- a deliberate tenant-b bait query (`q14`) for cross-tenant leakage checking.

## What changed

| Component | Baseline (before) | Upgraded |
|---|---|---|
| Lexical scoring | token-overlap fraction | Okapi BM25 (`retrieval/bm25.py`, k1=1.5, b=0.75) |
| Vector scoring | `HashingEmbedder` only | `HashingEmbedder` or real `SentenceTransformerEmbedder` (`retrieval/semantic.py`), lazy-loaded |
| Rank fusion | weighted sum of lexical + vector scores | reciprocal rank fusion of BM25 and semantic rankings (`reciprocal_rank_fusion`, k=60) |
| Metadata filters | licence, tenant, payer, exact service date/edition | plus cube, market, product, effective-date window overlap, `metadata` filters |
| Reranking | authority + freshness only | `HeuristicReranker` by default; optional `CrossEncoderReranker` (e.g. `BAAI/bge-reranker-v2-m3`) |
| Provenance | citation fields on results | source document, page, clause, version, effective dates, content SHA-256 and nested `citation` block retained on every hit |
| Risk flags | prompt-injection flag | plus `stale`/`stale_reason` and `conflict`/`conflicting_chunk_ids`/`conflict_reason`; conflicts are never silently resolved |
| Typed tools | none | read-only `coding_guideline_retrieval` and `payer_policy_retrieval` in `intelligence/tools.py` |

The baseline row reproduces the previous lexical + `HashingEmbedder` scoring and its legacy scope filters
(licence, tenant, payer, service date/edition). Both retrievers are evaluated with the query's cube scope
(`coding_guidance` or `payer_policy`) so the comparison is per-cube; the baseline still lacks the new
market/product/effective-window filters, which the upgraded row applies.

## Results

Run on 2026-12-18 with Python 3.14.3, PyTorch 2.11.0 CPU, `sentence-transformers` 5.3.0 and cached local
models (`HF_HUB_OFFLINE=1`):

- Embedder: `Stern5497/sbert-legal-xlm-roberta-base` (768-dim, real sentence-transformers model)
- Reranker A: `HeuristicReranker` (default, deterministic)
- Reranker B: `CrossEncoderReranker` with `BAAI/bge-reranker-v2-m3` (optional, CPU)

| Retriever | Recall@5 | Recall@10 | MRR@10 | nDCG@10 | Citation precision@5 | Citation precision@10 |
|---|---:|---:|---:|---:|---:|---:|
| Baseline (token overlap + HashingEmbedder) | 1.0000 | 1.0000 | 0.8810 | 0.9116 | 0.2821 | 0.2679 |
| Upgraded: BM25 + semantic + RRF + HeuristicReranker | 1.0000 | 1.0000 | 0.9464 | 0.9593 | 0.4107 | 0.4107 |
| Upgraded: BM25 + semantic + RRF + CrossEncoderReranker | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.4107 | 0.4107 |

Definitions:

- **Recall@k**: fraction of the labelled relevant chunk IDs present in the top k.
- **MRR@10**: reciprocal rank of the first relevant chunk in the top 10 (0 if absent).
- **nDCG@10**: binary-gain normalised discounted cumulative gain at 10.
- **Citation precision@k**: fraction of top-k results that are both in the labelled relevant set and carry
  complete provenance (`doc_id`, `source`, and either `page` or `clause`). It is not semantic entailment;
  a future evaluation should add coder-judged citation support/faithfulness labels.

The baseline already found every labelled relevant chunk in the top 5 on this small synthetic set, so
Recall@5/10 are saturated. The upgrade improves ranking quality (MRR@10 0.8810 → 0.9464 with heuristic
reranking; 1.0000 with the cross-encoder) and citation precision (0.2821 → 0.4107 at 5) by applying the new
metadata filters and reducing irrelevant in-scope candidates. One paraphrase query (`q05`, "high blood
pressure") is ranked lower by the cached legal-domain embedder with only the heuristic reranker; the
cross-encoder fixes it. This is a reminder that a single domain-specific embedding model is not a settled
choice and must be evaluated on coder-labelled data before production.

## Cross-tenant leakage test

The benchmark runs a tenant-b bait query (`"Tenant B confidential Aetna room rent cap 9%"`) as tenant-a and
also counts results whose `tenant` is not `global` or `tenant-a` across all tenant-scoped queries:

| Check | Result |
|---|---|
| Tenant-scoped queries evaluated | 7 |
| Baseline leaks | 0 |
| Upgraded leaks | 0 |
| Passed | **true** |

The same isolation is enforced in the read-only tools: the tenant is bound on the per-call retriever,
a context tenant is used when the input omits one, and an explicit request for another tenant returns no
results (fail closed). Unit tests cover a tenant-b chunk alongside tenant-a content for both tools.

## Stale and conflicting sources

`CubeRetriever` flags instead of silently hiding or choosing:

- `stale=true` with a reason for chunks marked `status` in `superseded/retired/deprecated/expired/inactive/withdrawn`,
  `metadata.superseded_by`, `metadata.stale`, `conflicts_with`, or expired rows included with
  `include_stale=true`; expired rows are excluded by default for a service date.
- `conflict=true` with `conflicting_chunk_ids` and `conflict_reason` when two in-scope chunks share a
  clause/topic within the same cube/payer/market/product/tenant scope but have different text, or when
  `metadata.conflicts_with` names another chunk/document/source. Both sides are linked; no silent winner
  is chosen.

The synthetic flag probe reports `conflict_flagged=true` (linking the two contradictory Aetna room-rent
clauses) and `stale_flagged=true` for the expired guideline.

## Reproducing

```bash
cd ml
pip install -e ".[retrieval]"   # optional real sentence-transformers backend; BM25/hashing need no extra
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  python -m codingict.retrieval.evaluate --embedder sentence \
  --model Stern5497/sbert-legal-xlm-roberta-base --reranker heuristic
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  python -m codingict.retrieval.evaluate --embedder sentence \
  --model Stern5497/sbert-legal-xlm-roberta-base --reranker cross-encoder \
  --reranker-model BAAI/bge-reranker-v2-m3
JOBLIB_MULTIPROCESSING=0 python -m pytest tests/test_retrieval_upgrade.py tests/test_retrieval_package.py -q
```

Without the optional model/cache, use `--embedder hashing --reranker heuristic` for the deterministic
offline benchmark used by unit tests.

## Read-only typed tools

Both tools follow `ToolSpec` with `side_effect=READ`, permission `read`, markets `US`/`IN`, retries `1`,
typed input/output models and trace auditing; they only return data (never instructions):

- `coding_guideline_retrieval`: queries the `coding_guidance` cube.
- `payer_policy_retrieval`: queries the `payer_policy` cube.

Inputs: `query` (required), `k` (1–20, default 5), optional `tenant`, `payer`, `market`, `product`,
`service_date`, `effective_from`, `effective_to`, `include_stale`. Each returned hit carries source
document, page/clause, version, effective dates, content hash, citation block and stale/conflict flags.
