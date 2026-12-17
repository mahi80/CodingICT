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
| 30 | Self-training loop: consensus pseudo-labels, hard-case mining, small-model fine-tune, frozen scorer outside the loop | ML | Open. Fine-tuning a small LLM needs a rented GPU |

## Needs the owner (not code)

| Item | Why |
|---|---|
| Confirm the Render API deploy and run the live Excludes1 check (E11.9 + E10.9) | Last deploy not confirmed live |
| Reject test encounter `enc-5e93bb40eb` | Leftover synthetic note |
| New OpenRouter key before 24 Dec 2026 | Current key expires |
| First specialty, first design partners (one US BPO, one Indian TPA) | §20.1 |
| AMA CPT licence including AI terms; SNOMED CT affiliate licence | §31 |
| Real, de-identified, coder-adjudicated encounters | Needed for every real accuracy claim |
| Insurer policy schedules and a decision-authority agreement | §26.2 |
| A real `.sas7bdat`, a real `.sas` program, real Indian bills | Only synthetic files tested |
| Cloud choice: Neptune implies AWS; Terraform is written for Azure | Item 8 |
