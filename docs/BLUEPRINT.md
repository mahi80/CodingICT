# Blueprint traceability

How CodingICT maps to the *Clinical Coding Intelligence Platform — Product Requirements, Solution
Architecture and Implementation Blueprint, v2.0 (17 December 2026)*. The blueprint describes a multi-tenant,
dual-market (US RCM and India TPA) enterprise platform. CodingICT is a working implementation of its core
principle and MVP slice:

> Probabilistic models propose and rank candidates. Deterministic rules validate them. Human reviewers
> resolve ambiguity. A separate workflow controls claim transactions.

Status: **Done** = implemented and tested here. **Partial** = the mechanism exists with a narrower scope
than the blueprint. **Roadmap** = needs data, licences, partners or infrastructure this repository does not
have; the design note says where it plugs in.

## MVP acceptance criteria (§19.1)

| Criterion | Status | Where |
|---|---|---|
| De-identified/synthetic pilot data ingested reproducibly | Done | `synth.py` (seeded), `data.py` (CSV/JSON/JSONL), saved splits in `models/<v>/data/` |
| Every extracted fact links to source span and model version | Done | label-attention evidence spans (`models/transformer.py`), `provenance.model_version` on every result |
| Every candidate links to evidence and code-set version | Done | `codes[].evidence`, `provenance.code_set` (`safety.CODE_SET`) |
| Mandatory coding checks execute deterministically and are tested | Done | `rules.py` R1–R12 (`tests/test_rules.py`), graded findings in `safety.validate` |
| Ambiguous and out-of-scope cases abstain or escalate | Done | AutoML router threshold, hard findings (rule conflicts, invalid codes, out-of-distribution vocabulary, injected instructions), `gate.validation`, `gate.consensus`, `llm.review` |
| Coder can accept/edit/reject with audit history | Done | review actions approve / edit (reason required) / reject (provider query, no claim) / escalate (supervisor queue); `events` table, `GET /encounters/{id}/audit`, audit trail in the review queue |
| Patient-level and out-of-time reports reproducible | Partial | fixed splits and `python -m codingict.train reevaluate`; synthetic data has no patients or service dates, so patient-level and temporal splits apply once real data has those fields |
| Tenant isolation and PHI-safe logging tests pass | Partial | single tenant; approval-only sign-in, private API with a shared token, audit events hold codes, decisions and findings (findings may quote up to 60 characters of evidence), never the full note |
| Claim workflow idempotent and reconciled; model cannot submit claims | Done | `output.webhook` sends an `Idempotency-Key` derived from the claim content, records prepared / acknowledged / unknown, never prepares a rejected claim; models only produce proposals |
| Model, dataset, ontology and rule versions recorded per decision | Done | `provenance` (model, code set, rules hash, safety hash, flow id and version, LLM) on every result and every audit event |

## Appendix B test scenarios

All in `ml/tests/test_blueprint_scenarios.py` unless noted.

| ID | Scenario | Status | How it is handled |
|---|---|---|---|
| T-001 | Negated diagnosis | Done | assertion context `negated` → soft finding; LLM instructed not to code negated conditions |
| T-002 | Historical condition only | Done | `historical` (PMH section + "resolved", "history of", "s/p") → soft finding |
| T-003 | Uncertain diagnosis | Done | `uncertain` ("possible", "probable", "rule out", "?") → soft finding |
| T-004 | Insufficient specificity | Done | R11 laterality query → hard finding, never auto-coded |
| T-005 | Ontology relation without encounter evidence | Done by design | codes come only from evidence-backed concepts plus guideline rules that require both documented conditions (e.g. R1 needs HTN and CKD in the note) |
| T-006 | Expired code / policy version | Partial | invalid format → hard; valid code outside the loaded release → soft; per-date code-set selection needs the full CMS release files |
| T-007 | Cross-tenant retrieval | Roadmap | single tenant today |
| T-008 | Prompt injection in source document | Done | `safety.injection_signals` → hard finding; note fenced in `<clinical_note>` tags the note cannot close; the LLM verdict is forced to "disagree"; the LLM can never add or approve codes |
| T-009 | Model timeout | Done | `llm.review` fails safe to a human (`tests/test_cognitive.py`) |
| T-010 | Claim timeout | Done | idempotency key reused on retry; `unknown` state recorded for reconciliation |
| T-011 | Unseen provider style | Done | out-of-vocabulary rate > 10 % → hard, > 3 % → soft; unseen specialty → soft |
| T-012 | Rare code | Done | per-code precision/recall/F1 in every report and on the Metrics page |
| T-013 | Conflicting models | Done | transformer vs TF-IDF disagreement is a router feature and a `gate.consensus` exception |
| T-014 | Unlicensed CPT training data | Done by scope | no CPT content is used; E/M levels are assigned by MDM rules, not trained on CPT text |
| T-015 | Model regression | Done | `rl.promotion_decision`: any drop on the frozen test set or held-out feedback blocks promotion; the champion stays live |

## Sections

| § | Topic | Status | Notes |
|---|---|---|---|
| 1 | Executive summary, outcomes, non-goals | Done | evidence for every code, escalation, versioned decisions; LLM is never the coding authority; feedback is governed, not learned from blindly |
| 3 | Users and journey | Partial | coder, supervisor (escalation queue), admin (approvals). CDI query drafting. Billing operator, terminology and tenant admins are roadmap |
| 4 | Screens UI-01…UI-07 | Partial | UI-01 review queue · UI-02 note with highlighted evidence and assertion context · UI-03 codes with evidence, confidence, rule source · UI-04 validation findings (blocks vs check) · UI-05 escalation reason, reason codes, provider query · UI-06 claim state and idempotency key · UI-07 Metrics (coverage, selective risk, calibration, per-code, per-specialty, AutoML leaderboards) |
| 5 | Service boundaries | Done | extraction proposes, rules validate, gates decide, the workflow (LangGraph) controls the claim, feedback cannot change the live model without the promotion gate |
| 6 | Canonical encounter, interoperability | Partial | encounter state + claim + provenance; FHIR / HL7 v2 adapters are roadmap |
| 7 | Ontology and two-graph model | Roadmap | the concept → code split already separates "what was documented" from "what is billed"; SNOMED/UMLS need licences. Plug-in point: `rules.py` and a terminology service behind `codes.py` |
| 8, 25 | MultiCubeRAG, hybrid search | Roadmap | evidence today is encounter-local (label attention). Retrieval cubes would feed candidate generation before `model.ensemble` |
| 9 | ML architecture | Done | multi-label transformer + TF-IDF, AutoML-calibrated ensemble, gradient-boosting (LightGBM, chosen by AutoML among 6 families) for the claim-level decision; rules gate every score |
| 10 | JEPA research track | Done as optional | `models/jepa.py`, `--jepa-epochs`; off by default, as the blueprint advises; go/no-go by held-out comparison |
| 11 | GRPO, DPO, RL | Done for the narrow task | GRPO on concept selection with a deterministic verifier (guideline rules + coder codes), false positives penalised 2× ("do not reward unsupported extra codes"), KL to reference, offline runs, promotion gate. DPO is roadmap |
| 12 | Rules, safety, human review | Done | hard / soft / info findings; `gate.validation`; calibrated router; abstention |
| 13 | Data strategy and feedback | Done | reason codes; only approvals and corrections marked `model_error`, `guideline` or `specificity` are trainable; preference, payer-policy and documentation-gap edits are logged but never train |
| 14 | Evaluation | Done | micro/macro F1, exact match, per-code, per-specialty, coverage, selective risk, ECE, Brier, reliability table; frozen test split |
| 15, 30 | Security, privacy | Partial | Google/Microsoft sign-in, admin approval, verified-domain approval, private API with shared token, no secrets in the repo, OpenRouter-vs-Ollama privacy note. Regional data planes, KMS, tokenization vault are roadmap |
| 16 | MLOps | Partial | model registry by directory, champion alias, rollback by editing `champion.json`, CI (pytest, typecheck, build), Docker, Render Blueprint |
| 17 | APIs and events | Partial | REST endpoints for encounters, review, audit, flows, models, training, RL; events follow the envelope (event id, type, encounter, time, producer, actor, versions). `/v1` prefix and claim submit/acknowledge endpoints are roadmap |
| 21–23 | Dual-market platform | Roadmap | the shared core here is the US outpatient path |
| 24 | Amazon Neptune graph | Roadmap | depends on licensed terminology releases |
| 26 | US NCCI/MUE, India TPA adjudication | Partial | `edits.py`: versioned claim-edit packs with sources, effective dates, payer scope, versions and replay (`edits.prebill` node, `/edits/check`). The core pack has structural ICD-10-CM / E/M edits; the `ncci-<quarter>` pack (version = quarter, `medicare` payer) applies real CMS NCCI practitioner PTP pairs (modifier indicators 0/1) and MUE unit limits loaded from `scripts/fetch_ncci.py` (tables kept local, git-ignored). Fictional demo packs remain only where no real NCCI/MUE rule exists. Facility/hospital NCCI files, LCD/NCD and India TPA policy computation are roadmap |
| 27 | Zero-touch gates, bounded correction loop | Done for coding | STP only when router, validation, pre-bill edits, LLM and consensus gates all pass (cognitive flow); a failed hard rule is never overridden by an LLM; per-flow autonomy with shadow mode and a Wilson lower bound on coder agreement |
| 28 | Canonical evidence-linked claim | Partial | codes with evidence spans, rule results, provenance and review history; billing line items are roadmap |
| 29 | Output contracts (FHIR, X12 837, NHCX) | Roadmap | `output.webhook` is the hand-off point |
| 31 | Licensing | Done by scope | ICD-10-CM titles are public domain; no CPT, SNOMED or LOINC content is shipped |
