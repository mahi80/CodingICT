# Backlog (from Blueprint v2 and the Optum benchmark, 17 Dec 2026)

Status key: **Done** built and tested on synthetic data. **Open** not started. **Partial** some of it exists.
Everything measured so far is synthetic. Nothing here claims real-world accuracy.

## Build items

| # | Item | Ref | Status |
|---|---|---|---|
| 1 | Blueprint scenarios T-001..T-015 each have a test | App. B | **Done** (`test_blueprint_scenarios.py`, `test_blueprint_gaps.py`) |
| 2 | India payable estimate: room cap, proportionate deduction, sub-limits, co-pay, sum insured, every step shown | §26.2 | **Done**, `policy.py`, `POST /intake/policy-calc`, demo `data/demo/policy_1.json` |
| 3 | Policy catalogue UI: author, version and approve policies (rules are JSON today) | §24 `:PolicyRule` | Open |
| 4 | Documentation query (CDI) workflow: draft, send, answer, resume (UI-05) | §4, Optum Integrity One | **Done** (`queries.py`, queue "Queries" tab; reply becomes a linked follow-up encounter) |
| 5 | STP report: coverage, selective risk, false-accept by risk tier | §14, §27 | **Done** (`stp.py`, metrics page panel, `/stp/{model}`); tier rule needs sign-off from coding governance |
| 6 | Drift monitoring and conformal prediction | §9, §12 | Open |
| 7 | Out-of-time and patient-level validation reports on real data | §14 | Open (needs real data) |
| 8 | Neptune loader and benchmark (graph is NetworkX today) | §24 | Open (needs a decision on AWS) |
| 9 | Tokenization vault, Presidio PHI detection, regional data planes | §23, §30 | Open |
| 10 | Layout-aware OCR (Docling / PaddleOCR) benchmarked on Indian and US documents | §23 | Open |
| 11 | NHCX / ABDM FHIR profiles for pre-auth, claim, discharge | §29 | Open (needs the official guide and sandbox) |
| 12 | X12 837I, HL7 v2, SFTP intake with malware scan | §29 | Open |
| 13 | LCD/NCD medical-necessity checks | §26.1 | Open |
| 14 | Modifier logic checked against documentation support | §26.1 | Partial (NCCI modifier indicators only) |
| 15 | Pre-bill claim completeness check (unbilled services, missing fields) | Optum Claims Manager | Partial (`missing` list on FHIR/X12) |
| 16 | Model registry, signed artifacts, shadow/canary, rollback | §16 | Partial (flow versions, shadow flow) |
| 17 | SBOM, dependency scanning, signed images | §15 | Open (versions are pinned) |
| 18 | Backup/restore drill with RTO/RPO written down | §16 | Partial (scripts exist, no drill) |
| 19 | Two-domain multi-tenant test in production, cross-tenant red-team set | §15.1 | Partial (T-007 passes locally) |
| 20 | Date-of-service-aware code sets (e.g. L30.81 and L30.89 valid from 2027-04-01) | §12 | Partly done: edition lookup by service date + /codeset/check; only FY2027 is loaded, FY2026 must be fetched |
| 21 | Better retrieval ranking, or pgvector with an embedding model | §8 | Partial (TF-IDF plus graph) |
| 22 | Upload screen for the bill extractor and policy calculator | UI | **Done** (`web/app/billing`) |
| 23 | Benchmark against a baseline before any "better than X" claim | Optum §8 | Open |
| 24 | Real-time eligibility, claim status, prior auth adapters | Optum Real | Open (`ELIGIBILITY_URL` seam) |
| 25 | Terraform and Kubernetes files applied once to a real subscription or cluster | docs/DEPLOY.md | Open (syntax checked only) |
| 26 | JEPA, DPO, GRPO R&D track | §10, §11 | Open, gated by design |
| 27 | Welcome page: looping demo video beside the headline | UI | Done (by the other bot: 75 s walkthrough filmed from the live app, loops, optional browser voice, shown in the film section under the ticker, not beside the headline) |
| 28 | End-to-end call: note (+ bill) to claim and policy estimate, stops at a coder only when unsure (`POST /e2e/run`, `GET /e2e/{eid}`, `GET /policies`) | Product | Done (API + tests); no UI yet; eligibility still "not_configured"; policies are synthetic |
| 29 | AutoML zoo: Random Forest, Extra Trees, CatBoost beside logreg + transformer (`automl_zoo.py`) | ML | Experiment only. Random Forest measured: adds nothing (alone 0.18 dev claim match; blend weight 0). CatBoost MultiLogloss (287 labels) ran over 33 min on 1 CPU thread without finishing, so it is not practical here; Extra Trees not measured. Not wired into training |
| 30 | Self-training round (`selftrain.py`): consensus pseudo-labels + hard-case repeat + refit + frozen test + promotion gate | ML | Experiment only, not wired into the live loop. Synthetic round: claim accuracy 85.05% to 87.0%, automation 75.9% to 77.4%, pseudo-label precision 97.8% vs hidden gold, but auto-coded precision 97.87% < 98% so the gate REJECTED it. A stricter router margin (+0.5pt) did not fix it (automation fell to 34.5%). Real-data value unknown; transformer refit and small-LLM fine-tune need a GPU |
| 31 | Review report gaps (17 Dec): MultiCubeRAG as a separate service; graph interface with Neptune adapter; layout OCR; policy authoring lifecycle (draft, approve, effective-date, simulate, publish, rollback); outbox + signed webhooks; patient/site/time-split validation; evidence-correctness metric | Review | Open. Biggest first: real adjudicated data, then retrieval + graph interface |
| 32 | Validation harness, package 1 (`ml/codingict/validate/`): patient/site/time splits with leakage check, evidence correctness per code, risk-coverage per cohort; `GET /encounters/{eid}/evidence-check` | ML | Done (tests A1-A3). On 300 synthetic test notes: 98.1% of billed codes cite an affirmed span; 10 BMI (Z68) codes have no span because a rule derives them from vitals. Real accuracy still needs adjudicated data. Frozen-test runtime guard (A4) still open |
| 33 | Package 5, document intake (`ml/codingict/ingest/`, `POST /ingest/document`): type/size/extension checks, malware hook (clamd), write-once original by SHA-256, layout engine interface, transparent document classifier, canonical records with page provenance, route auto/human | Ingest | Done (tests D1-D4). Scans and images now use a layout engine: orientation fix, per-line boxes and confidence, 'Label: value' fields. Still no tables or word-level boxes; no malware scanner on Render (reported in every result) |
| 34 | Package 6, outbox (`ml/codingict/outbox/`, `POST /encounters/{eid}/send`, `/outbox`): durable queue, HMAC-signed requests with replay window, backoff, crash reclaim, dead letter, requeue | Claims | Done (tests O1-O4). Needs BILLING_WEBHOOK_URL and OUTBOX_SIGNING_SECRET on Render, and a receiver that honours Idempotency-Key |
| 35 | End-to-end run page (`/run`): upload note and bill files, run, check again after review; a completed run queues the claim for billing when configured, and a background worker sends it | UI | Done |
| 36 | Vision-LLM OCR engine (`ingest/llm_ocr.py`): Ollama (stays on your servers) or OpenRouter (off-site, needs explicit ALLOW_OFFSITE=1); engine `both` cross-checks against Tesseract and sends disagreements to a person; LLM-only readings always go to a person | Ingest | Done with a mocked model in tests; not run against a real vision model yet; off on Render by default |

## Needs the owner (not code)

| Item | Why |
|---|---|
| Decide whether GRPO auto-retraining stays on in production (`CODINGICT_AUTOLEARN_EVERY=50` in render.yaml); the review says do not productionise until labels and reward are validated; the promotion gate still applies |
| Fix Microsoft sign-in: `AUTH_MICROSOFT_ENTRA_ID_ID` holds a Google secret on Render | Smoke test found it |
| Confirm the Render API deploy and run the live Excludes1 check (E11.9 + E10.9) | Last deploy not confirmed live |
| Reject test encounter `enc-5e93bb40eb` | Leftover synthetic note |
| New OpenRouter key before 24 Dec 2026 | Current key expires |
| First specialty, first design partners (one US BPO, one Indian TPA) | §20.1 |
| AMA CPT licence including AI terms; SNOMED CT affiliate licence | §31 |
| Real, de-identified, coder-adjudicated encounters | Needed for every real accuracy claim |
| Insurer policy schedules and a decision-authority agreement | §26.2 |
| A real `.sas7bdat`, a real `.sas` program, real Indian bills | Only synthetic files tested |
| Cloud choice: Neptune implies AWS; Terraform is written for Azure | Item 8 |
