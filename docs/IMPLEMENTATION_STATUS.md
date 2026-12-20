# Implementation Status

The real state of the repository on 20 December 2026, checked by reading the code and running the checks in Section D.
It was first written on 18 December as the Milestone 0 re-baseline. Sections A to F were brought up to date on
20 December by reading the code again, because two days of merged work had made the module table wrong; Sections G
to I are kept as the plan of 18 December. It builds on [`BASELINE_AUDIT.md`](BASELINE_AUDIT.md), which lists where
state lives and every environment variable; this file does not repeat those tables. Where each milestone stands is
in [`ROADMAP.md`](ROADMAP.md). All accuracy figures anywhere in the repository come from synthetic data and are not
clinical validation.

## A. Branch and commit

| Field | Value |
|---|---|
| Repository | `github.com/mahi80/CodingICT` |
| Default branch | `claude/elegant-cannon-haqihy` (Render deploys it, started by hand) |
| Audited commit | `194748a4216d4145d1447c98f2308d0fe189ea23` (20 December 2026), and the pull request that changes verifier rule V6 and the borderline line |
| First audit | `82363d47a2350ae64409e747998fb1ff2cf97569` (18 December 2026) |
| Since the first audit | 72 pull requests merged. Production start-up guard and token rotation; workspace by membership; the case registry; the claim, case, document and checkpoint stores on PostgreSQL with row-level security; the intelligence tools, verifier and traces; hybrid retrieval and its evaluation harness; the policy registry behind the bill estimate; customer lists and conventions approved by a second person; governed model releases; Intelligence Assurance; the read-access log and operational alerts; a backup the application's own login can take; documents and files from other systems with a key each; a list of packages kept by CI; on 20 December the three findings of the review of the day before (items 96 to 98) and a check of each US claim before it is sent |

Work goes to feature branches and pull requests, as the plan asks. Nothing reaches the live site until a pull
request is merged and the service is deployed.

## B. Architecture as it runs today

```mermaid
flowchart LR
  B["Browser"] -->|Google / Microsoft sign-in| W["Next.js web<br/>proxy.ts + /api proxy"]
  H["Another system<br/>with its own key"] -->|/inbound/documents, /inbound/files| W
  W -->|x-backend-token, then x-user-email or x-integration-key| A["FastAPI api.py<br/>token, role and market gate"]
  A --> G["graph.py Workspace<br/>LangGraph flows"]
  G --> F["flow.py nodes:<br/>extract (LAAT transformer + TF-IDF)<br/>rules / edits / NCCI<br/>router (LightGBM)<br/>llm.review, then the verifier<br/>human review"]
  F --> L["llm.py<br/>OpenRouter / Ollama"]
  A --> INT["intelligence_api -> intelligence/<br/>typed tools, verifier, traces"]
  INT -. "two tools; the index is empty" .-> R["retrieval/<br/>BM25, vectors, rank fusion"]
  A --> TPA["tpa_api -> tpa/claims.py<br/>India cashless desk"]
  A --> RCM["rcm_api -> rcm/claims.py<br/>US 837P lifecycle"]
  RCM --> SB["rcm/sandbox.py<br/>labelled simulator"]
  A --> ING["ingest_api, inbound_api -> ingest/, interop/<br/>OCR, Cases, HL7 v2, FHIR, C-CDA"]
  ING --> OCR["Tesseract + OCRia-nano<br/>optional LLM reader"]
  A --> POL["policies_api, customer_config_api<br/>policy registry, provider and payer lists"]
  A --> GOV["releases, assurance, qa<br/>read-access log, alerts"]
  A --> OB["outbox_api -> outbox/<br/>signed webhook"]
  G --> DB[("PostgreSQL with row-level security<br/>or SQLite files for local work")]
  TPA --> DB
  RCM --> DB
  ING --> DB
  X4["graphstore/"] ~~~ X5["privacy.py"] ~~~ X6["selftrain.py, automl_zoo.py"]
```

The last row (unconnected) is code that exists and has tests but nothing in the running application calls it. On
18 December that row also held `orgs.py`, `case_schema.py` and the policy registry; they are wired in now
(Section C).

## C. Modules and their actual integration status

Traced as API -> service -> model / rules / retrieval -> storage -> external adapter -> response.

| Area | Code | Status | Evidence |
|---|---|---|---|
| Coding flow | `flow.py`, `graph.py`, `pipeline.py`, `router.py`, `models/` | Implemented and tested | Every encounter runs through it; showcase and tests exercise auto, review and query paths |
| Guideline rules and edits | `rules.py`, `edits.py`, `ncci.py`, `codeset.py` | Implemented and tested | Called from `flow.py`; NCCI data is operator-supplied (licensed), so NCCI checks are empty without it |
| LLM second opinion | `llm.py`, `deid.py`, `llm.review` node, `intelligence/verifier.py` | Implemented and integrated; **not measured on real charts** | Runs live through OpenRouter. Since 18 Dec every objection is checked by explicit rules and the result is kept with the claim (`flow._verify_llm`, `test_llm_verifier.py`). By default any objection still sends the claim to a person; with `CODINGICT_LLM_OBJECTIONS=verified` a claim goes on only when a rule rejected every objection. Note text that looks like an instruction to the model skips that shortcut. On the hosted site on 20 Dec two of the five showcase cases that their story expects to go straight through were waiting for a coder: the model had objected to a code (I50.42 in one; E11.21, with E11.22 named as missing, in the other) and no rule settles those objections, so the Preflight report's Showcase line is red. Whether the model or the story is right about those two synthetic notes has not been judged |
| Review, queries, QA | `graph.review`, `ladder.py`, `queries.py`, `qa.py` | Implemented and tested | UI pages `/queue`, `/qa`; QA writes `qa_audits.jsonl`. Three review levels since 20 Dec (coder, team lead, physician; TODO 104) |
| Straight-through measurement | `stp.py`, `validate/` | Implemented and tested | `/stp`, `/validate` endpoints |
| Document intake and OCR | `intake.py`, `ingest/` | Implemented and tested | OCRia-nano live and cross-checked with Tesseract; Hindi read, handwriting flagged |
| Cases (document assembly) | `ingest/assemble.py` | Implemented and tested | `/cases` page; matched by hospital ID, ABHA, or name plus admission date |
| India TPA desk | `tpa/`, `tpa_api.py` | Implemented and tested on synthetic data | Pre-auth to payment, IRDAI clocks, letters, appeals, investigation, outbox; an approval ladder (processor, team lead, doctor) by amount since 20 Dec. No insurer, NHCX or bank connection |
| US claims | `rcm/`, `rcm_api.py` | Implemented and tested against the sandbox only | 837P build and validate, 999/277CA/835 parsing, 270/271, 276/277, denials, appeals; a claim is checked against the provider and payer lists in force on its date of service. Before it is sent, a claim is compared with its coded encounter, the workspace's other claims and the note's own words, and a person is shown what to look at; nothing is added and nothing is stopped (`rcm/prebill.py`, `test_prebill.py`; task list item 15 has what it does not cover). **No clearinghouse conformance testing.** Not built: 837I and institutional coding, ICD-10-PCS, procedure coding (the CPT list is licensed and not in the repository), and any logic that chooses a modifier or checks it against the note (the 837P carries up to four modifiers a person enters) |
| Claim hand-off | `outbox/`, `claimout.py` | Implemented and tested | Signed webhook with retries; FHIR R4 and X12 output. A person sends each claim (button on the finished claim, or the end-to-end run); nothing is sent by itself |
| Documents and files from other systems | `interop/`, `integrations.py`, `inbound_api.py`, web `/inbound/documents` and `/inbound/files` | Implemented and tested on synthetic messages and files | HL7 v2, FHIR R4 and C-CDA posted over HTTPS with a key per sending system, coded like a note (`test_inbound_door.py`); scans and files (PDF, image, Word, text) posted with the same key, filed in the patient's case like an upload and not coded (`test_inbound_files.py`). HL7 v2 over MLLP through a relay script the hospital runs, which answers with an HL7 acknowledgement (`scripts/integration/mllp_relay.py`, `test_mllp_relay.py`). **No customer system has been connected.** On the hosted site the door was tried once from end to end on 20 Dec with a key made for the purpose and revoked afterwards: one synthetic HL7 v2 note was coded, the same message sent again was answered as a duplicate, the key read its own message back, and the revoked key was refused. The key that sent a message can read back how it stands and its final codes (`GET /inbound/messages`). The server does not listen for MLLP itself; a program cannot read queues or anything it did not send |
| Connections page | `connections.py`, `/admin/connections` | Implemented and tested | Each line's state is worked out from settings and stores; "not built" lines say so (NHCX, bank payments, program sign-in) |
| Market separation | `market.py`, `api._market_refusal` | Implemented and tested | One market for each workspace. The web hides the other market's screens and the API refuses its endpoints (`/rcm` for India, `/tpa` for the United States) with 403 (`test_market.py`). Roles are the same in both markets. The hosted site's market is the United States since 20 Dec (the owner's choice; it was India before) |
| Sign-in, roles and the production guard | `identity_guard.py`, `users.py`, web `auth.ts`, `proxy.ts` | Implemented and tested | People sign in with Google or Microsoft and wait for an admin's approval; five roles, each with its permissions (`test_roles.py`, `test_role_matrix.py`). In production the API refuses to start without the backend token or with sign-in switched off; the token is compared in constant time and a second token is accepted while it is being changed (`test_identity_guard.py`) |
| Customer setup | `customer_config/`, `customer_config_api.py`, `/admin/setup` | Implemented and tested on synthetic data | Provider list, payer list and coding conventions as versioned records that take effect only after a second person approves; every encounter and US claim keeps the versions it was decided under, so it can be replayed (`test_customer_config.py`). No customer's lists are loaded |
| Intelligence Assurance | `assurance/`, `assurance_api.py`, `drift.py`, `/intelligence` | Implemented and tested on synthetic data | A separate run re-verifies auto-coded encounters through a read-only view and writes only to its own hash-chained log; a family of codes, or the whole workspace, loses automation when its checks fail, and an admin restores it with a reason; a weekly report (`test_assurance.py`, `test_assurance_pg.py`). It runs as a thread of the API when `CODINGICT_ASSURANCE_SECONDS` is set, not as a service of its own, and the database roles that keep the coding path from writing its store are off by default |
| Read-access log and operational alerts | `access_log.py`, `ops_alerts.py` | Implemented and tested | Every successful read of patient data is written to the workspace's hash-chained log with who read which record, a sending system's read-back of final codes included (`test_access_log.py`), and a claim answer that quotes the note as a read of the encounter (`test_prebill.py`). An alert is raised by a key, counted while it stays open, and delivered to a signed webhook or by mail when one is set (`test_ops_alerts.py`). On the hosted site on 20 Dec the Connections page showed no alert channel and no mail server set, so alerts are only listed on the QA page |
| Backup and restore | `backup.py`, `scripts/state_backup.sh`, `scripts/state_restore.sh`, `scripts/backup_restore_drill.sh` | Implemented and tested | Finding 11 below. Backups are not scheduled and no store outside the host is chosen (task list item 18) |
| Preflight and the end-to-end run | `preflight.py`, `e2e.py`, `/showcase`, `/run` | Implemented and tested | Preflight runs each part of the demo without creating encounters and says green, amber or red, with a line that names any table outside the tenant policy (`test_preflight.py`). The run takes a note, and a bill if given, to a coded claim and a policy estimate, each step with its own status (`test_e2e.py`) |
| MultiCubeRAG | `retrieval/` | **Implemented; reachable through two tools; nothing fills its index** | BM25 and vector search joined by reciprocal rank fusion, a reranker, tenant and date filters, stale and conflicting sources flagged, citations, and an evaluation harness (`test_retrieval_package.py`, `test_retrieval_upgrade.py`). The tools `coding_guideline_retrieval` and `payer_policy_retrieval` search it, but no part of the application loads guidance or policy text into the index, so on a running server they return nothing; the coding flow does not retrieve. Vectors come from `HashingEmbedder` (no semantics) unless `CODINGICT_EMBEDDER=sentence` is set, and the deployed image does not install that model's package. The evaluation set is synthetic (15 chunks, 14 queries, [`RAG_EVALUATION.md`](RAG_EVALUATION.md)). `/retrieve` is the older code search over the ICD-10-CM list and is separate |
| Graph store | `graphstore/` | **Implemented but not integrated** | No application module imports it (checked again on 20 Dec); `kgraph.py` (separate, in memory) serves the code-neighbourhood and evidence-graph endpoints |
| Policy registry | `policies/` (registry, engine, markets, schedule ingest, simulate), `policies_api.py` | **Implemented and integrated; no real policy loaded** | Rules carry market, source, version, effective dates and author, reviewer and approver; a published rule cannot be edited, and two rules that both apply are returned as a conflict for a person. The bill estimate (`intake_api.py`) and the end-to-end run (`e2e.py`) read the workspace's registry; admins manage it over `/policy-registry` (`test_policies_package.py`, `test_policy_engine.py`, `test_rule_registry.py`). The India desk's bill assessment (`tpa/claims.py`) still calls the older calculator `policy.py` with the schedule stored on the claim |
| Verified organisations | `orgs.py`, `memberships.py`, `tenants_api.py` | **Implemented; off on the hosted site** | With `TENANT_SOURCE=membership` a person's workspace comes from an assignment made by a platform admin, never from the email domain (`test_memberships.py`); a verified hospital acts as itself on the India desk (`tpa_api.py`, `test_tpa_hospital_identity.py`). `render.yaml` sets neither `MULTI_TENANT` nor `TENANT_SOURCE`, so the hosted site is one workspace |
| Canonical case | `case_schema.py`, `case_registry.py` | **Implemented and integrated** | One case id links an episode's documents, encounter, India claim, US claim, queries and billing hand-off; written from `ingest_api.py`, `tpa_api.py`, `rcm_api.py`, `queries.py`, `outbox_api.py` and `e2e.py` (`test_case_registry.py`, `test_encounter_cases.py`). In PostgreSQL its tables are under the tenant policy |
| Privacy pack | `privacy.py` | **Implemented; not called by the running application** | Threat model, data-flow list (F01 to F13), a scanner for patient data in logs, and a retention plan with a purge that needs confirming. A person can run it as a command (`python -m codingict.privacy`) and `test_privacy.py` exercises it; no endpoint, scheduled job or CI step calls it. The retention that does run is separate: an admin starts the sweep of document readings (`POST /ingest/extractions/sweep`); nothing starts it on a schedule |
| Learning from coder feedback and model releases | `rl.py`, `releases.py`, `releases_api.py`, `/learning`, `/intelligence`; `selftrain.py`, `automl_zoo.py` | Implemented and tested; **no release made on the hosted site** | A GRPO run starts as a job after a set number of reviews and produces a candidate. Under the default `CODINGICT_PROMOTION=approval` the candidate goes live only after a shadow comparison on later, coder-verified encounters and the approval of a second person; every change of the live model is in a ledger with the model's fingerprint, and a rollback checks that fingerprint (`test_releases.py`). `selftrain.py` and `automl_zoo.py` are imported by nothing in the application |
| Intelligence orchestrator | `intelligence/` (intent, context, planner, tools, verifier, orchestrator, trace), `intelligence_api.py` | **Implemented and integrated** | Nine typed tools, each with its permission, market, side-effect class and audit event; a plan for each encounter (code validity on the date of service, evidence behind each code, documentation gaps, the check of the LLM's objections), every step traced; the review screen calls it as the second look (`POST /intelligence/check/{id}`) and the coding flow calls the verifier, whose rule for "unsupported" objections reads a code's title by the code set's own conventions since 20 Dec (task list item 102) (`test_intelligence_tools.py`, `test_orchestrator.py`, `test_planner.py`, `test_intent_context.py`). The coding flow itself is still a graph a person edits, not a plan the orchestrator writes |
| Revenue and denial intelligence | `rcm/carc.py`, `dashboard.py` | **Partly: explanations and work lists; no prediction** | A denial's CARC code is turned into a reason and a next action, with work items, appeal drafts and open A/R by age; the intelligence dashboard reports automation, quality, documentation, claims in each market, the live model, sources and alerts from the workspace's own records (`test_dashboard.py`). For a charge that may be missing there is only the prompt of the check before sending: plain patterns for a service the note says was done, tried on synthetic notes, naming no code. Denial prediction, underpayment and missed-charge detection from history are a design only ([`REVENUE_INTELLIGENCE_DESIGN.md`](REVENUE_INTELLIGENCE_DESIGN.md)); they need claim and remittance history |
| Clearinghouse, NHCX, ABDM, insurer and bank connections | adapters only | **Blocked by external credentials and partners** | Sandbox adapter is clearly labelled |
| Independent accuracy evidence | | **Blocked by data** | No independently adjudicated cases exist; every metric is synthetic |

## D. Test results and failures

Run on 20 December 2026 on the audited commit with the two approval ladders added (TODO 104). The figures of the first audit are in the last row.

| Check | Command | Result |
|---|---|---|
| Backend tests, SQLite (local, Python 3.13) | `cd ml && JOBLIB_MULTIPROCESSING=0 python -m pytest -q -W ignore` | **1,049 passed, 69 skipped**. The skipped tests need a PostgreSQL server |
| Backend tests, PostgreSQL 16 and 18 | CI jobs `ml-postgres` and `ml-postgres-18` | Passing on the audited commit. Locally on PostgreSQL 16, same code: 1,118 passed, none skipped |
| Web type check | `cd web && npm run typecheck` | Clean |
| Web production build and smoke tests | CI jobs `web` and `web-smoke` (`scripts/smoke_web.py`, `scripts/smoke_uploads.py` on the built app) | Passing |
| CI as a whole | GitHub Actions `ci`: `ml`, `ml-postgres`, `ml-postgres-18`, `web`, `web-smoke`, `dependency-audit`, `secret-scan` | All seven passing on the audited commit. `ml-postgres-18` is not among the checks a merge requires (a repository setting) |
| Lint (pyflakes rules) | `ruff check codingict --select E9,F` | 1 finding: an unused import in `retrieval/evaluate.py`. CI does not run this check |
| Security scan | `bandit -r codingict -lll` | No high-severity finding |
| Python and web dependencies | CI job `dependency-audit` (`pip-audit`, `npm audit --audit-level=high`) | Passing with no accepted exception (`security/audit-exceptions.txt` is empty); the job keeps a list of each service's packages for 90 days |
| First audit, 18 December | same commands | 470 passed, 3 skipped; CI red since a missing test dependency; 20 lint findings, one a real bug; 3 high bandit findings; advisories in `setuptools` and `orjson`. All fixed since |

## E. Security and data isolation findings

| # | Finding | Risk | Fix |
|---|---|---|---|
| 1 | `MULTI_TENANT` is not set on Render, so every approved user shares one workspace | All synthetic today; unacceptable once a second client signs | **Built 18 Dec 2026, still off.** The membership directory exists (finding 2), but `render.yaml` sets neither `MULTI_TENANT` nor `TENANT_SOURCE`, so the hosted site is one workspace. The owner turns it on when a second organisation is to use the site |
| 2 | A tenant is the user's email domain. Everyone at `gmail.com` would share a tenant, and anyone with a company address joins that company's tenant without approval | Cross-client exposure | **Fixed in code 18 Dec 2026:** with `TENANT_SOURCE=membership` a person's workspace is the one a platform admin assigned, and a person with no assignment is refused (`memberships.py`, `test_memberships.py`). The email domain is still what `MULTI_TENANT=1` alone uses |
| 3 | Without `BACKEND_TOKEN` the API has no sign-in and allows any origin; with `AUTH_DISABLED=1` the web has none. Nothing stops production starting that way | One wrong setting opens everything | **Fixed 18 Dec 2026:** the API refuses to start in production without the token or with sign-in switched off (`identity_guard.check_startup`, `test_identity_guard.py`), and the web refuses the same switch (`web/auth.ts`) |
| 4 | The backend token is compared with `!=` and is one shared secret | Timing leak; no rotation | **Fixed 18 Dec 2026** (`identity_guard.token_ok`, `BACKEND_TOKEN_NEXT`). It is still one secret shared by the web and the API |
| 5 | TPA, US claims, Cases, QA, alerts and outbox are SQLite files in the tenant folder; only the encounter store can use PostgreSQL row-level security | Isolation rests on the folder path alone | Owner's direction, 18 Dec 2026: PostgreSQL, not SQLite. **Moved the same day:** QA, intake cases, TPA alerts and the billing outbox (`test_pg_stores.py`), then US claims (`test_us_claims_store.py`), and last India TPA claims (`test_tpa_claims_store.py`), each with row-level security and tests that a tenant sees only its own rows. No claims store is left on a SQLite file when PostgreSQL is configured |
| 6 | Hospitals and payers on the India desk are free text (`hospital:<name>`) | A name is not an identity | **Partly.** A verified hospital can act as itself on the India desk (`test_tpa_hospital_identity.py`), and a US claim's billing provider and payer are checked against the customer's approved lists (`customer_config`). Other hospitals and payers on the India desk are still names someone types |
| 7 | Every approved user can read every claim (all GETs are "read"), US and India alike | More access than a role needs | **Partly.** The API refuses the other market's endpoints (`api._market_refusal`, `test_market.py`). Inside its market every approved role still reads every claim and note of its workspace; each such read is written to the read-access log |
| 8 | The LLM sees note text; its answer can stop auto-coding but cannot approve, pay or submit | Correct authority boundary; injected text in a note could still make it object | **Done 18 Dec 2026:** every objection is checked by explicit rules and the result kept with the claim (`intelligence/verifier.py`, `test_llm_verifier.py`); a note whose text looks like an instruction to the model cannot use the shortcut that lets a claim go on after its objections were rejected |
| 9 | OpenRouter sends note text off the server; only configuration keeps it to synthetic data | PHI leaving the boundary once real data arrives | **Open.** Page images cannot leave unless `CODINGICT_OCR_LLM_ALLOW_OFFSITE=1`. For note text there is no such block: the provider is one setting for the whole server, and no workspace can be marked as holding real data |
| 10 | Audit events are append-only rows, not hash-chained; TPA and US events sit in separate tables | Tampering would be hard to prove | **Partly.** Three logs are hash-chained and checked for alteration: the read-access log, the assurance log and the alert log (`assurance/store.py`; an altered log raises a critical alert). Encounter, India and US claim events now carry one case id but are still plain append-only rows |
| 11 | With forced row-level security the application's own database login cannot be backed up with `pg_dump` ("query would be affected by row-level security policy"), and a managed database may give no other login | No database backup of one's own on such a host | **Fixed 19 Dec 2026:** `codingict/backup.py` reads every tenant in one snapshot and compares each tenant table with the database's own row count, so a tenant it did not know of makes the backup fail; restore is one transaction that checks itself (`test_backup.py`, and the drill's database leg). Limits: tables over about 230 MB, a busy database |
| 12 | Found 19 Dec 2026 while building that backup: the flow checkpoints (saved state of a paused note, its text included), the case registry tables, the document readings (`extractions`, `extraction_events`) and `users` are not under row-level security in PostgreSQL. On the hosted database: 10 of 27 tables | For these tables tenants are kept apart by the application's queries only | **Fixed 19 Dec 2026:** tenant policy on the case registry and the document readings (`test_tenant_column_rls.py`) and on the three checkpoint tables (`test_checkpoint_rls.py`). `users` and `checkpoint_migrations` are shared on purpose. The Preflight report has a "Tenant isolation" line that names any table found outside the policy. On the hosted database after the deploy that line read: row-level security on 25 tables, the other two shared on purpose; all 46 paused notes were still readable |
| 13 | Found 19 Dec 2026 from the first backup taken on the hosted database: it runs PostgreSQL 18.7, and every database test had run on PostgreSQL 16 | A difference between the two versions would have shown on the live site first | **Fixed 19 Dec 2026** for the tests: CI job `ml-postgres-18` runs the whole suite on `postgres:18`. Still open: it is not among the checks a merge requires (a repository setting) |
| 14 | Found 19 Dec 2026 while planning file uploads from other systems: the web service passed on only the first 10 MB of an upload. Next.js keeps that much of a request body by default, drops the rest without an error and rewrites the length, so neither the route nor the API could tell. The API accepts files up to 12 MB | A scan between 10 and 12 MB was refused as damaged; a text file that large was read short, with nothing said (shown on synthetic files: 10,449,920 of 11,004,060 characters were read) | **Fixed 19 Dec 2026:** the web service keeps 16 MiB (`web/next.config.ts`), and every route that passes a body on accepts at most 15 MiB (`web/lib/body.ts`), so a body that lost its end is refused as too large. `scripts/smoke_uploads.py` checks it on the built app in CI, with and without a declared length; it fails when either safeguard is removed |
| 15 | Found 19 Dec 2026, also while planning file uploads from other systems: a document that had been erased came back when the same file was uploaded again. The original was written to disk again while its reading still said "erased", and the retention sweep, which goes by readings not yet erased, never removed the copy | An erasure could be undone by an upload, and a system that sends its files again would do so without anyone deciding it | **Fixed 19 Dec 2026:** an upload of an erased document is refused with 409 before anything is stored or read (`ingest_api.refuse_erased`, `test_an_erased_document_is_not_stored_or_read_again`). Open, for the owner: whether a document removed by the retention sweep may come back when it arrives again. Today it may not |
| 16 | Found 19 Dec 2026 while reviewing file uploads from other systems: a Word file is a zip archive, and one of 12 MB could declare gigabytes, all read into memory when it was opened. On synthetic files a 0.4 MB archive unpacked to a 100 MB body and reading it peaked at 305 MB of memory; a 1.5 MB archive peaked at 1.1 GB | One upload, from a signed-in person or a system with a key, could run the API out of memory | **Fixed 19 Dec 2026:** a Word file that unpacks to more than 48 MB, or whose text alone is larger than 12 MB, is refused before it is opened (`intake.sniff`, `test_a_word_file_that_unpacks_to_far_more_than_it_weighs_is_not_opened`). Not covered: a PDF built to be slow to draw is bounded only by the page limit of 30 and a time limit of two minutes a page |
| 17 | Found 19 Dec 2026 from the request log of a local server: the pages that upload a file sent its name in the address (`?filename=`), and the API's request log wrote whole addresses | A file named after a patient put that name into the API's log, and into the address asked of the web service | **Fixed 19 Dec 2026:** the request log keeps to the path (`logsafe.drop_query`), and every upload names its file in the `X-File-Name` header (`test_logsafe.py` runs a real server and reads the line it writes; `test_assemble.py`; `scripts/smoke_uploads.py`). Logs written before this hold the old addresses. Seen on the hosted site on 19 Dec 2026 after both services were deployed at `0ab8c2f`, without writing anything: the API's request log shows `POST /ingest/document?...` and `POST /intake/document` with no file name; `/inbound/files` answers 401 without a key and with an unknown one, 413 over 12 MB, 405 to GET; an upload of 12 MB and one byte is refused whole (413). The path that accepts a file from a system was not exercised there (no key was made), nor was the erasure rule |
| 18 | Found 19 Dec 2026 while writing the MLLP relay: the sample senders a hospital copies (`send_document.py`, `send_file.py`) followed a redirect. Python repeats a redirected POST (301, 302, 303) as a GET at the new address, with the `Authorization` header and without the body | An address that redirects (a mistyped host, a domain that forwards) got the hospital's key and, for a file, its name; the script printed that address's answer and exited 0, so a document that went nowhere was reported as received. Shown with two local servers on Python 3.13 | **Fixed 19 Dec 2026:** the two senders and the relay do not follow a redirect and report it as one (`test_integration_scripts.py`, `test_mllp_relay.py`). A key that was ever sent to a redirecting address should be revoked and made again |
| 19 | Found 19 Dec 2026 in the review of that day's changes: whenever the web service's gate ran for a request, Next.js took the request's body into memory (up to the 16 MB of finding 14) and waited for it to end before any code could answer. The gate ran for every address, the upload addresses included | A caller with no sign-in and no key could make the web service hold 12 to 16 MB for each request it kept open: ten open requests added 122 to 162 MB on the built app | **Fixed 20 Dec 2026:** the gate runs for pages and sign-in only and keeps 64 KB of a body; `/api` and `/inbound` refuse a caller with no session, or with a key the API does not know, before they read anything (`web/proxy.ts`, `web/lib/body.ts`, `GET /inbound/key`). Checked on the built app in CI (`scripts/smoke_uploads.py`: the refusal arrives while the body is still unsent) and by `ml/tests/test_web_gate.py`. This replaces the fix of finding 14: outside the gate a body is not cut at all, and each route stops at its own limit |

## F. Ten highest-priority engineering gaps

The ten gaps of 18 December, each with where it stands on 20 December.

| # | Gap on 18 December | On 20 December |
|---|---|---|
| 1 | CI had been red for half a day, so no change had been verified automatically | Closed. Seven jobs pass on the audited commit (Section D) |
| 2 | Live runs as a single tenant, and the tenant design (email domain) is unsafe for more than one client | Built, not switched on: workspace by membership (finding 2). The hosted site is still one workspace |
| 3 | Development identity fallbacks can reach production by configuration | Closed (finding 3) |
| 4 | No canonical case: one patient's encounter, documents, India claim and US claim are not linked by one id | Closed: the case registry |
| 5 | The LLM second opinion is not checked, and it blocks correct claims | Its objections are now checked by rules. By default an objection still sends the claim to a person, and on the hosted site two showcase cases are stopped that way (Section C) |
| 6 | No intelligence orchestrator: no typed tools, no independent verifier, no decision states beyond auto, review and query | Closed for the tools, the verifier, the traces and the second look. The coding flow is still a fixed graph a person edits |
| 7 | Retrieval is not in the coding path and has no semantic embeddings, reranker or labelled evaluation | Half closed: hybrid search, a reranker and an evaluation harness exist. Still open: nothing loads guidance into the index, the coding flow does not retrieve, the deployed image has no embedding model, and the only evaluation set is synthetic |
| 8 | Policy decisions do not record source version, effective dates or conflicts; the policy registry is not wired | Closed for the bill estimate and the end-to-end run. The India desk's assessment still uses the older calculator, and no real policy is loaded |
| 9 | US scope stops at professional 837P: no 837I, ICD-10-PCS, HCPCS modifiers, and no conformance testing | Open, unchanged |
| 10 | No independently adjudicated data, so no claim about accuracy can be made yet | Open, unchanged. It needs a data partner |

What else is open against the plan, in the plan's order:

1. Nothing is validated on real data or with a real counterpart: no adjudicated charts, no clearinghouse sandbox, no
   insurer, TPA or NHCX connection, no hospital system connected, no real payer policy loaded.
2. Procedure coding, modifiers, medical necessity (LCD/NCD) and prior-authorisation rules are not built; procedure
   coding needs a licensed code list.
3. Denial prediction, underpayment and missed-charge detection are a design only. For a missing charge there is the
   prompt of the check before a claim is sent (item 15): a few plain patterns, tried on synthetic notes, naming no code.
4. A program cannot sign in with scopes of its own; a sending system's key can send and read back its own messages.
5. No model release or rollback has been made on the hosted site; no metrics or traces are exported; backups are
   not scheduled; no alert channel is set there.
6. A scan that takes more than five minutes to read is cut off by the web service (task list item 101). The three
   findings of the review of 19 December (items 96 to 98) were closed on 20 December.

## G. Recommended pull request sequence

As planned on 18 December. Most of rows 1 to 9 was built in the two days that followed; what is left of them is in
Sections E and F, and [`ROADMAP.md`](ROADMAP.md) has what came after.

| PR | Milestone | Content | Size |
|---|---|---|---|
| 1 | 0 | This status file, CI fix (pandas), the bad export | Small |
| 2 | 1 | Production identity guard: refuse to start with no backend token or with auth disabled when `CODINGICT_ENV=production`; constant-time token check with rotation | Small |
| 3 | 1 | Tenant from verified organisation membership (`orgs.py`), behind a setting, with migration of the email-domain tenants | Medium |
| 4 | 1 | Cross-tenant isolation tests for every store (TPA, US claims, Cases, QA, alerts, outbox, market) | Small |
| 5 | 1 | Canonical case store wired: encounter, Case, TPA claim and US claim carry one case id; `docs/CASE_IDENTITY_MIGRATION.md` | Medium |
| 6 | 1 | Market- and role-scoped permissions | Small |
| 7 | 2 | Typed tool registry wrapping existing functions (no rewrites), with side-effect class, permission and audit event per tool | Medium |
| 8 | 2 | Independent verifier for LLM objections (code validity on the date of service, uncertain-diagnosis rule, Excludes1, use-additional-code) and the decision states | Medium |
| 9 | 2 | Orchestrator trace and `docs/INTELLIGENCE_ARCHITECTURE.md` | Small |
| 10+ | 3 onward | Retrieval evaluation set and hybrid search, then the coding, policy, US, India, denial and learning milestones in the plan's order | |

## H. Dependencies between pieces of work

As written on 18 December.

- PR 2 has no dependencies. PR 3 depends on PR 2. PR 4 can run beside PR 3. PR 5 depends on PR 3, because a case belongs to a tenant.
- The orchestrator (PRs 7 to 9) depends on the canonical case for context resolution, but the tool registry can start beside PR 5.
- Retrieval evaluation (Milestone 3) needs a labelled query set: someone with coding knowledge must label it. That cannot be synthetic if it is to measure anything.
- Milestones 4 and 8 need independently adjudicated, de-identified cases from a client.
- Milestone 6 needs a clearinghouse sandbox account; Milestone 7 needs an insurer, TPA or NHCX sandbox. Both are outside engineering control.
- Ownership: the other agent owns `validate/`, `graphstore/`, `retrieval/`, `policies/`, router and training, and `users.py`. Milestones 3 and the router parts of 9 sit with it; this agent takes 1, 2 and the market workflows.

## I. Effort by milestone

As estimated on 18 December.

These are engineering estimates for one engineer working with AI assistance. They are not delivery dates; nothing
here has been verified by delivery.

| Milestone | Estimate | Blocked on something outside engineering |
|---|---|---|
| 0 Re-baseline | 0.5 week | No |
| 1 Security and canonical case | 2 to 3 weeks | No |
| 2 Intelligence orchestrator | 3 to 4 weeks | No |
| 3 MultiCubeRAG v2 | 3 to 5 weeks | A labelled retrieval set |
| 4 Clinical coding intelligence | 6 to 10 weeks | Adjudicated cases for the exit condition |
| 5 Payer intelligence | 3 to 4 weeks | Real policy documents to test against |
| 6 US RCM | 4 to 6 weeks | Clearinghouse sandbox and licences (CPT, NCCI) |
| 7 India TPA | 3 to 5 weeks | Insurer or TPA partner, NHCX sandbox |
| 8 Revenue and denial intelligence | 4 to 6 weeks | Historical claims with outcomes |
| 9 Governed learning | 3 to 4 weeks | Verified feedback volume |
| 10 Production readiness | 3 to 4 weeks | Hosting and security review decisions |
