# Implementation plan: next release

Principle (from the 17 Dec repository review): keep the working core (transformer, TF-IDF, AutoML router, deterministic rules, LangGraph review flow, pre-bill edits, audit model) and build the missing enterprise parts around it, each behind an interface so the core does not change. Every numbered work package below ships only when its acceptance tests pass in CI. All numbers so far are synthetic; nothing here claims real-world accuracy.

## Order of work

| # | Work package | Why this order | Blocked on |
|---|---|---|---|
| 1 | Real validation harness | Every later claim depends on it | Real adjudicated encounters (owner) |
| 2 | Graph interface + NetworkX adapter, then Neptune adapter | Retrieval and policy both need it | Cloud choice (owner) for Neptune only |
| 3 | Retrieval service (MultiCubeRAG) | Needs the graph interface and source authority | none for the lexical/vector core |
| 4 | Policy authoring lifecycle | Makes the India estimate governable | Insurer schedules (owner) |
| 5 | Document intake and layout OCR | Feeds real bills and notes into 1 and 4 | none for the pipeline; real scans (owner) |
| 6 | Outbox + signed webhooks | Safe claim hand-off | Partner endpoint (owner) for live test |
| 7 | Tenant security hardening | Before any real PHI | none |

## 1. Real validation harness (`ml/codingict/validate/`)

| Module | Responsibility | Interface |
|---|---|---|
| `splits.py` | Patient, site and time-aware splits; refuses a split where a patient appears on both sides | `split(encs, by=("patient","site","time")) -> Train, Dev, Test` |
| `evidence_check.py` | Evidence correctness, not just coverage: does the cited span support the code, is it affirmed, current and about the patient | `score_spans(encounter, codes) -> per-code verdicts` |
| `riskcov.py` | Risk-coverage curve with Wilson bounds per specialty and payer (extends `stp.py`) | `curve(rows, by) -> table` |
| `adjudication.py` | Import of two-coder adjudicated labels with disagreement reasons | `load(path) -> Encounter[]` |

Acceptance tests: A1 a split with the same patient in train and test raises; A2 a span that only mentions a family member's condition scores "unsupported"; A3 the curve for a fixed synthetic set matches a hand-computed table; A4 the frozen test split is never read by training code (static check plus a runtime guard on the file path).

## 2. Graph interface (`ml/codingict/graphstore/`)

| Module | Responsibility |
|---|---|
| `base.py` | `GraphStore` protocol: `upsert(nodes, edges)`, `neighbors(id, rel, as_of)`, `path(a, b)`, `evidence_for(encounter, code)` |
| `networkx_store.py` | Local adapter (today's `kgraph.py` behaviour behind the protocol) |
| `neptune_store.py` | openCypher adapter; built after the cloud decision |
| `schema.py` | Node and edge types per domain: terminology, concepts, coding, payer policy, evidence; every patient-specific edge carries an encounter id |

Acceptance tests: G1 both adapters pass one shared contract test suite; G2 an edge without an effective date is rejected for coding and payer domains; G3 `neighbors(..., as_of=date)` returns the FY edition in force on that date (uses `codeset.py`); G4 no patient-specific edge exists without evidence.

## 3. Retrieval service (`ml/codingict/retrieval/`, later its own service)

| Module | Responsibility |
|---|---|
| `cubes.py` | Cube definitions: clinical evidence, terminology, coding guidance, payer policy, workflow history, outcomes. Each has owner, source authority rank, version, effective dates, tenant scope |
| `ingest.py` | Chunk, embed, store with provenance and licence flag |
| `search.py` | Parse task, tenant, payer, service date; filter; hybrid lexical plus vector; rerank by authority, freshness, scope |
| `cite.py` | Return citations with version metadata |

Rule kept from the review: retrieval only proposes; deterministic validation still decides, and similarity never overrides an official rule.

Acceptance tests: R1 recall@k and precision@k on a hard-negative set; R2 a query for a past service date returns the edition valid then; R3 tenant A can never retrieve tenant B chunks (cross-tenant red-team test); R4 a retrieved chunk containing instructions is treated as data (injection test); R5 unlicensed content is never indexed.

## 4. Policy authoring lifecycle (`ml/codingict/policies/`)

| Module | Responsibility |
|---|---|
| `store.py` | Versioned policies: draft, review, approved, published, superseded; immutable once published |
| `schedule_ingest.py` | Read a schedule or endorsement into the `policy.py` format, each value linked to its clause and page |
| `simulate.py` | Run a policy version against a set of past bills and show the difference from the published version |
| `rules_extra.py` | Waiting periods, pre-existing disease, ICU and disease sublimits, package tariffs (the calculator stays deterministic) |

Acceptance tests: P1 a published version cannot be edited, only superseded; P2 publishing needs an approver different from the author; P3 an estimate shows inputs, clause, formula, rounding and excluded lines; P4 simulation of a change over fixture bills matches an independent hand recalculation; P5 estimate is labelled "estimate", never "decision".

## 5. Document intake (`ml/codingict/ingest/`)

| Module | Responsibility |
|---|---|
| `secure.py` | MIME and size checks, malware scan hook, source hash, original kept immutable |
| `layout.py` | Rotation, deskew, reading order, tables, key-value fields with confidence (engine behind an interface) |
| `classify.py` | Clinical note, discharge, invoice, policy, prescription, lab, authorisation |
| `normalise.py` | Canonical encounter and bill lines with page and box provenance |

Acceptance tests: D1 an unsafe file is rejected and nothing is stored; D2 the original hash is unchanged after processing; D3 field accuracy and character error rate reported per document class on a labelled fixture set; D4 low confidence goes to a human queue, not through.

## 6. Outbox and signed webhooks (`ml/codingict/outbox/`)

| Module | Responsibility |
|---|---|
| `outbox.py` | Durable table written in the same transaction as the claim state change |
| `worker.py` | Send, retry with backoff, dead-letter, reconcile unknown states |
| `sign.py` | HMAC-signed payloads with timestamp and replay window |

Acceptance tests: O1 a crash between state change and send still delivers exactly once to an idempotent receiver; O2 duplicate, timeout and out-of-order acknowledgement drills end in a consistent state; O3 a tampered or replayed payload fails verification; O4 a model output alone can never create an outbox message (a human or rule-approved state is required).

## 7. Tenant security

| Area | Change | Acceptance test |
|---|---|---|
| Queries and keys | Tenant id on every query, cache key and object prefix | T1 cross-tenant API, database, vector, graph, object and cache tests all fail closed (extends `test_T007`) |
| Database | Row-level security | T2 a query without a tenant setting returns nothing |
| PHI in logs | Redaction filter on application logs | T3 a log line from a note-processing path contains no note text |
| Roles | Coder, auditor, supervisor, tenant admin, platform admin | T4 each role is denied what it should not do |
| Model files | Signed artifacts and recorded lineage | T5 an unsigned or altered model file refuses to load |

## Not part of this release

GRPO and self-training stay experiments until package 1 gives trustworthy labels (`selftrain.py` is not wired into the live loop). Replacing the core with a rewrite is not justified by the evidence. ICD-10-PCS inpatient coding, real payer connections and certification need partner agreements first.

## Owner decisions that unblock this plan

Cloud and data residency (decides Neptune versus a managed alternative); first specialty and design partners; CPT and SNOMED licences; real de-identified adjudicated encounters; insurer policy schedules; whether production GRPO auto-retraining stays on.
