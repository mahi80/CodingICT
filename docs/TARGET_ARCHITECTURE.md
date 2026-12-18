# Target Architecture

This page describes the target production shape of CodingICT and how the current code maps onto it. It
builds on [`ARCHITECTURE.md`](ARCHITECTURE.md) (how the coding steps and flows work) and
[`BASELINE_AUDIT.md`](BASELINE_AUDIT.md) (what exists and where state lives at the handoff baseline).

## 1. Design goals and invariants

1. **One case, many surfaces.** A patient case has one canonical ID and one context (tenant, market,
   country, payer, product, service date, setting, organisation) across intake cases, coding encounters,
   e2e runs, TPA claims, claim exports and outbox messages.
2. **Verified organisations, explicit actors.** Hospitals, TPAs and insurers are verified organisations
   with memberships; actors are authenticated users or service accounts, never free-text names.
3. **Rules are governed data.** Every coding/claim rule carries effective dates, source, licence,
   author, reviewer, approver and status. Published versions are immutable and there is no silent
   fallback to another market's rules.
4. **Models cannot silently replace rules.** Deterministic guideline rules, claim edits, code-set
   checks and safety gates sit beside learned models; every automated decision carries provenance
   (model, code-set edition, rule/safety hashes, flow version, timestamp).
5. **Human review is a first-class path.** Low confidence, rule/safety exceptions, discrepancies and
   requested review pause the LangGraph thread and resume with a coder decision.
6. **PHI stays inside an explicit boundary.** Only the web tier talks to users; the API is private;
   uploads are validated and stored write-once; logging is redacted; external model/alert/billing
   destinations are opt-in configuration.

## 2. Target topology

```
                         ┌──────────────────────────────────────────────┐
 Browser ──HTTPS───────► │ Next.js web (Auth.js)                        │
                         │ sign-in + approval check, /welcome, workbench│
                         │ flow builder, review queue, TPA desk, admin  │
                         │ /api/* proxy → adds BACKEND_TOKEN, user email│
                         └───────────────────────┬──────────────────────┘
                                                 │ private network / mTLS or internal ingress
                                                 ▼
                         ┌──────────────────────────────────────────────┐
                         │ FastAPI API (single writer per state root)   │
                         │  identity: users.py, orgs.py, tenant.py      │
                         │  coding: graph.py, flow.py, flow_steps.py,   │
                         │          safety.py, rules.py, mdm.py,        │
                         │          router.py, edits.py, codeset.py,    │
                         │          policies/ (rule registry, markets)  │
                         │  intake: intake.py, ingest/ (secure, layout, │
                         │          assemble, OCR)                      │
                         │  TPA: tpa/ (claims, alerts), bill.py, policy │
                         │  workflow edges: outbox/, claimout.py, e2e.py│
                         │  learning: train.py, rl.py, automl*, validate│
                         └───────┬───────────────┬──────────────┬───────┘
                                 │               │              │
                    ┌────────────▼────┐  ┌───────▼──────┐  ┌────▼──────────────────┐
                    │ PostgreSQL      │  │ Artifacts    │  │ In-memory per process │
                    │ DATABASE_URL    │  │ disk/volume  │  │ graph + retrieval     │
                    │ encounters,     │  │ models,      │  │ NetworkXStore or      │
                    │ events, check-  │  │ flows,       │  │ NeptuneStore (injected│
                    │ points, users,  │  │ feedback,    │  │ Cypher runner)        │
                    │ orgs            │  │ policies,    │  └───────────────────────┘
                    └─────────────────┘  │ reference    │
                    ┌─────────────────┐  │ data, upload │
                    │ Local SQLite    │  │ originals    │
                    │ fallback + TPA, │  └──────────────┘
                    │ intake cases,   │
                    │ alerts, outbox  │     Optional egress (explicit config):
                    └─────────────────┘     LLM (OpenRouter/Ollama), vision OCR,
                                            SMTP alerts, billing webhook, IdP
```

### Runtime components

| Component | Module(s) | Responsibility | State |
|---|---|---|---|
| Web tier | `web/` (Next.js 16, React 19) | Sign-in and approval gating, UI for workbench, flow editor, queue, data/training, metrics, learning, admin, TPA desk, cases; authenticated API proxy | Session JWT/cookie; no PHI persistence |
| API process | `ml/codingict/api.py` and routers | Single FastAPI app; middleware checks backend token, role permissions, tenant | Stateless apart from caches and background workers |
| Coding workspace | `graph.py`, `flow.py`, `flow_steps.py`, `pipeline.py`, `models/` | Compile flow JSON to LangGraph, run models/rules, pause for review, audit events, feedback | Encounters/events/checkpoints via `db.py`; model files under artifacts |
| Safety and validation | `safety.py`, `validate/`, `codeset.py`, `edits.py`, `preflight.py` | Hard/soft validation findings, evidence checks, code-set edition checks, pre-bill edits with effective dates/replay, readiness report | Stateless; rule packs from files |
| Policies and rules | `policies/` (`store.py`, `registry.py`, `markets.py`, `india.py`, `who_icd10.py`, `rules_extra.py`, `simulate.py`), `policy.py` | Lifecycle and approval for policies/rules, market packs, India rates/WHO ICD-10, simulation | JSON files (`data/policies/`, registry path) |
| Canonical case types | `case_schema.py` | Typed `CanonicalCase`, `CaseLink`, `CaseLinks` for six surfaces | No storage of its own; wiring into stores is owner A |
| Organisation identity | `orgs.py` | Verified organisations, memberships, hashed service-account tokens, hospital auth context | PostgreSQL via `DB` or `artifacts/orgs.sqlite` |
| Reference data and retrieval | `refdata.py`, `codes.py`, `cptdata.py`, `ncci.py`, `kgraph.py`, `graphstore/`, `retrieval/` | ICD-10-CM/WHO/market lookup, graph store and lexical/vector retrieval | Files under `data/reference/`; in-memory or injected Neptune |
| Intake and ingestion | `intake.py`, `intake_api.py`, `ingest/` (`secure.py`, layout/OCR, `assemble.py`), `sas_connector.py`, `bill.py` | Secure upload, text/OCR extraction, page splitting, case assembly, SAS and bill parsing | Write-once originals under artifacts; `cases.sqlite` |
| TPA desk | `tpa/` (`claims.py`, `alerts.py`), `tpa_api.py` | Pre-auth, documents, approval/query/denial/settlement, payments, reconciliation, timelines, alerts | PostgreSQL `tpa_claims`, `tpa_events`, `tpa_outbox`, `tpa_alerts_sent`, or `artifacts/tpa.sqlite`, `artifacts/alerts.sqlite` |
| Outbox and exports | `outbox/`, `outbox_api.py`, `claimout.py`, `outbox/sign.py` | Queue approved claims, signed delivery, dead-letter/requeue, X12/FHIR exports | `artifacts/outbox.sqlite` |
| Identity and access | `users.py`, `tenant.py` | Sign-in approvals, 5 roles and permissions, tenant derivation | PostgreSQL or `users.sqlite`; request context |
| Learning and evaluation | `train.py`, `rl.py`, `automl.py`, `automl_zoo.py`, `selftrain.py`, `stp.py`, `validate/`, `e2e.py` | Training jobs, GRPO with promotion gate, STP curves, validation splits, end-to-end runs | Jobs/datasets/models/feedback files; job state in `artifacts/jobs/` |
| Security and privacy | `logsafe.py`, `privacy.py` | Log redaction, threat model, data flows, log scanning, retention purge | Code + operator-run CLI |
| Optional LLM/OCR | `llm.py`, `ingest/llm_ocr.py` | Second-opinion review, query drafting, vision OCR | Off by default; external only when configured |

## 3. State ownership and target storage rules

| Data class | Target store | Current implementation | Target improvement / owner |
|---|---|---|---|
| Encounters, audit events, checkpoints, sign-in, orgs | PostgreSQL per deployment/tenant with RLS on tenant-scoped tables | `db.py` `DB` adapter; SQLite fallback when `DATABASE_URL` unset | Ensure RLS enabled for every tenant table in managed Postgres; SQLite only for local/dev |
| US claims | Shared PostgreSQL transactions | Done 18 Dec 2026: `us_*` tables; a claim's state change, its event, file and outbox message commit together; a message is taken before it is sent; an interrupted send becomes "unknown" for a person to check | Clearinghouse conformance testing against a real account |
| TPA claims | Shared PostgreSQL transactions | Done 18 Dec 2026: `tpa_claims`, `tpa_events`, `tpa_outbox`; every step is one transaction from its first read to its last write; a message is taken before it is sent; an interrupted send becomes "unknown" for a person to check | Insurer, bank and NHCX connections (none exists) |
| Uploads | Object storage or encrypted disk with write-once originals and retention | `artifacts/originals/<aa>/<sha256>` read-only + `cases.sqlite` | Retention/deletion exercised by operator; document corrections/versioned extractions and deletion (item 70, owner A) |
| Models, flows, feedback, jobs, datasets | Artifacts volume (backed up, separated by tenant where `MULTI_TENANT=1`) | Files under artifacts; tenant roots via `tenant.root_for` | Model registry and signing key in production secret store |
| Rules, edits, policies, market packs | Version-controlled initial data + runtime registry with approval audit | `data/policies/`, `edits.py` packs, `RuleRegistry` JSON | Wire registry as the single publication path for edits/market rules; schedule code-set updates (item 59) |
| Code sets | Public-domain data in image; licensed data mounted and gitignored | `data/reference/` | Operator supplies licensed data under contract; no licensed data in repo |
| Graph and retrieval indexes | Durable graph database when required | `NetworkXStore` (in memory) or injected `NeptuneStore`; in-memory `RetrievalIndex` | Inject durable Neptune/Cypher runner and Redis/vector store for horizontal scaling |

## 4. Case, organisation and rule flows (target)

### Canonical case

`case_schema.CanonicalCase` requires `case_id`, `tenant`, `market`, `payer`, `product`, `service_date`,
`setting` and `organisation` (`OrganisationRef`: id, kind hospital/tpa/insurer/other), with optional
`patient_ref`, `metadata` and derived `country`. `CaseLinks` carries the surface IDs for:

| Surface | Field in `CaseLinks` |
|---|---|
| Intake case (`Cases`) | `intake_case_id` |
| Coding encounter | `encounter_id` |
| E2E run | `e2e_run_id` |
| TPA claim | `tpa_claim_id` |
| Claim export | `claim_export_id` |
| Outbox message | `outbox_message_id` |

Target: every surface store writes the same `case_id` and emits `CaseLink` records; owner A does the
store wiring (item 62), this handoff supplies the types and validation.

### Organisation identity

`orgs.OrganisationStore` supports hospital/TPA/insurer registration, an independent verification step
(verifier cannot be the creator), memberships for user/service-account principals, role-based
organisation roles, and service-account tokens stored only as SHA-256 hashes. Authentication returns an
actor context (`user:<email>` or `service_account:<id>`) only for a verified organisation with an
active membership; `authenticate_hospital` accepts a hospital email and/or service token and rejects
free-text `hospital:<name>`. Target: `tpa_api` and TPA claim records use this actor instead of free
text (owner A wiring of item 63).

### Rule and policy governance

`policies.RuleRegistry` lifecycle: `draft → review → approved → published → superseded | retired`.
- Drafts require `title`, `market`, `source`, `licence`, `effective_from`.
- `submit_review` and `approve` require independent actors (not the author); publishing requires
  reviewer and approver recorded.
- Publishing an effective-dated version caps the previous published version's `effective_to` and marks
  it `superseded`; published records cannot be edited or deleted.
- `effective(market, as_of)` and `resolve(...)` match exact market and date window and return an empty
  rule set or raise `NoEffectiveRule`; a rule ID cannot be reused across markets. There is no fallback
  to another market.

Target: all rule packs (market edits, payer rules, Indian rate/policy rules) register here with
effective dates and cited sources; code-set calendars (ICD-10-CM 1 Oct, CPT 1 Jan, NCCI quarterly)
become test runs and signed-off publications rather than ad hoc file swaps.

## 5. Learning and autonomy loop

1. Notes arrive via API/upload; `intake`/`ingest` extracts text and builds cases.
2. A flow runs extractors, AutoML blend/threshold, deterministic rules/MDM, validation/safety gates,
   optional LLM review, edits, router decision and optional human review.
3. Every review decision is audited and appended to `feedback.jsonl`; only eligible correction reasons
   are trainable.
4. `train.py`/`rl.py` produce candidate models; the promotion gate compares candidate vs champion on
   untouched test and held-out feedback; `champion.json` changes only if both hold and precision target
   holds.
5. `stp.py` reports straight-through-processing curves for each model; `preflight.py` shows readiness.

## 6. Deployment topology and scaling

| Target | Recipe | Notes |
|---|---|---|
| Render | `render.yaml` | Private API service + persistent disk `/app/artifacts`, web service with Google/Microsoft auth; optional managed PostgreSQL via `DATABASE_URL`; single API instance |
| Azure Container Apps | `infra/azure-aca/` Terraform | API internal-only, single replica; PostgreSQL for DB state; Azure Files share for artifacts (SQLite avoided on SMB) |
| Kubernetes (AKS/EKS) | `infra/k8s/` Kustomize base + overlays | NetworkPolicy keeps API internal; secrets via Kubernetes Secret; PostgreSQL and shared volume per environment |
| Local / compose | `docker-compose.yml` | API + postgres:16 + web; local default credentials only; SQLite if run without `DATABASE_URL` |

Scaling constraints in the current code:
- The API assumes a **single writer** for artifact files and SQLite-backed stores; training jobs and
  background outbox/alert workers run as daemon threads inside the API process. Horizontal scaling needs
  shared PostgreSQL for state, object/volume storage for artifacts, and worker processes separated from
  the request-serving API.
- `PostgresSaver` checkpoints and the encounter tables are the intended shared state; Azure avoids
  SQLite on Azure Files because of SMB locking. Validate any multi-replica setup against those stores
  before deploying.

## 7. Roadmap to target (owner-visible gaps)

| Gap | Where | Owner |
|---|---|---|
| Wire canonical case ID/links across intake, coding, e2e, TPA, export and outbox | `case_schema.py` + stores | A (item 62 wiring) |
| Replace free-text hospital actor in TPA with verified organisation/service account | `orgs.py` + TPA/API wiring | A (item 63 wiring) |
| Move TPA claim state and outbox into one transactional store; reconcile unknown sends | `tpa/`, `outbox/` | A (item 64) |
| Payment instruction vs confirmation, failed/returned payments, idempotent retry | `tpa/` | A (item 65) |
| Denial letters, appeals, grievances, deadlines, communication history | `tpa/` | A (item 66) |
| Pre-auth policy coverage checks against admission date/member/sum insured | `tpa/`, `policy.py` | A (item 67) |
| Document corrections with before/after values and versioned extractions | `ingest/` | A (item 70) |
| Clearinghouse and 835 denial handling, EHR write-back | `edits.py`, outbox/adapters | A (items 49-50, 53) |
| NHCX FHIR profiles and ABHA consent artefacts | India market modules | B (item 57) |
| Rule registry wired into all rule packs and code-set update sign-off calendar | `policies/`, `edits.py` | B (items 59, 69 follow-through) |

See [`TODO.md`](TODO.md) for the full backlog and owner decisions still required (licensed DRG grouper,
clearinghouse sandbox, US deployment region/BAA, offshore access policy, etc.).
