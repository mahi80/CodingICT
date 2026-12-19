# Implementation Status (Milestone 0 re-baseline)

The real state of the repository on 18 December 2026, checked by reading the code and running every available check.
It builds on [`BASELINE_AUDIT.md`](BASELINE_AUDIT.md), which already lists where state lives and every environment
variable; this file does not repeat those tables. All accuracy figures anywhere in the repository come from synthetic
data and are not clinical validation.

## A. Branch and commit

| Field | Value |
|---|---|
| Repository | `github.com/mahi80/CodingICT` |
| Default branch | `claude/elegant-cannon-haqihy` (the only branch until this one; Render deploys it) |
| Audited commit | `82363d47a2350ae64409e747998fb1ff2cf97569` |
| This work | branch `m0-baseline`, opened as a pull request into the default branch |
| Since the previous audit (`31b03ea`) | India TPA desk (payments, letters, appeals, investigations, outbox), US claims (837P, 999/277CA/835, 270/271, 276/277, denials, appeals), Cases (document assembly), QA audit, OCRia-nano reader, market setting, SAS connector, showcase claims |

From now on work goes to feature branches and pull requests, as the plan asks. Render still deploys the default
branch, so nothing reaches the live site until a pull request is merged.

## B. Architecture as it runs today

```mermaid
flowchart LR
  B["Browser"] -->|Google / Microsoft sign-in| W["Next.js web<br/>proxy.ts + /api proxy"]
  W -->|x-backend-token + x-user-email| A["FastAPI api.py<br/>role gate _permission_for"]
  A --> G["graph.py Workspace<br/>LangGraph flows"]
  G --> F["flow.py nodes:<br/>extract (LAAT transformer + TF-IDF)<br/>rules / edits / NCCI<br/>router (LightGBM)<br/>llm.review<br/>human review"]
  F --> L["llm.py<br/>OpenRouter / Ollama"]
  A --> TPA["tpa_api -> tpa/claims.py<br/>India cashless desk"]
  A --> RCM["rcm_api -> rcm/claims.py<br/>US 837P lifecycle"]
  RCM --> SB["rcm/sandbox.py<br/>labelled simulator"]
  A --> ING["ingest_api -> ingest/<br/>OCR, Cases"]
  ING --> OCR["Tesseract + OCRia-nano<br/>optional LLM reader"]
  A --> QA["qa_api -> qa.py"]
  A --> OB["outbox_api -> outbox/<br/>signed webhook"]
  A -. "/retrieve only" .-> R["retrieval/<br/>cubes, HashingEmbedder"]
  G --> DB[("PostgreSQL or SQLite<br/>encounters, audit, checkpoints")]
  TPA --> S1[("tpa_* tables in PostgreSQL, or tpa.sqlite")]
  RCM --> S2[("us_* tables in PostgreSQL, or us_claims.sqlite")]
  ING --> S3[("cases.sqlite")]
  X1["orgs.py"] ~~~ X2["case_schema.py"] ~~~ X3["policies/ registry"] ~~~ X4["graphstore/"] ~~~ X5["privacy.py"]
```

The last row (dotted, unconnected) is code that exists and has tests but nothing in the running application calls it.

## C. Modules and their actual integration status

Traced as API -> service -> model / rules / retrieval -> storage -> external adapter -> response.

| Area | Code | Status | Evidence |
|---|---|---|---|
| Coding flow | `flow.py`, `graph.py`, `pipeline.py`, `router.py`, `models/` | Implemented and tested | Every encounter runs through it; showcase and tests exercise auto, review and query paths |
| Guideline rules and edits | `rules.py`, `edits.py`, `ncci.py`, `codeset.py` | Implemented and tested | Called from `flow.py`; NCCI data is operator-supplied (licensed), so NCCI checks are empty without it |
| LLM second opinion | `llm.py`, `llm.review` node | Implemented, integrated, **not verified** | Runs live through OpenRouter; on 18 Dec it rejected a valid Z79.4 and asked to code "probable" hypertension, so two showcase cases stopped. Its objections are not checked before they block |
| Review, queries, QA | `graph.review`, `queries.py`, `qa.py` | Implemented and tested | UI pages `/queue`, `/qa`; QA writes `qa_audits.jsonl` |
| Straight-through measurement | `stp.py`, `validate/` | Implemented and tested | `/stp`, `/validate` endpoints |
| Document intake and OCR | `intake.py`, `ingest/` | Implemented and tested | OCRia-nano live and cross-checked with Tesseract; Hindi read, handwriting flagged |
| Cases (document assembly) | `ingest/assemble.py` | Implemented and tested | `/cases` page; matched by hospital ID, ABHA, or name plus admission date |
| India TPA desk | `tpa/`, `tpa_api.py` | Implemented and tested on synthetic data | Pre-auth to payment, IRDAI clocks, letters, appeals, investigation, outbox. No insurer, NHCX or bank connection |
| US claims | `rcm/`, `rcm_api.py` | Implemented and tested against the sandbox only | 837P build and validate, 999/277CA/835 parsing, 270/271, 276/277. **No clearinghouse conformance testing**; no 837I, ICD-10-PCS, HCPCS modifiers |
| Claim hand-off | `outbox/`, `claimout.py` | Implemented and tested | Signed webhook with retries; FHIR R4 and X12 output. A person sends each claim (button on the finished claim, or the end-to-end run); nothing is sent by itself |
| Documents and files from other systems | `interop/`, `integrations.py`, `inbound_api.py`, web `/inbound/documents` and `/inbound/files` | Implemented and tested on synthetic messages and files | HL7 v2, FHIR R4 and C-CDA posted over HTTPS with a key per sending system, coded like a note (`test_inbound_door.py`); scans and files (PDF, image, Word, text) posted with the same key, filed in the patient's case like an upload and not coded (`test_inbound_files.py`). HL7 v2 over MLLP through a relay script the hospital runs, which answers with an HL7 acknowledgement (`scripts/integration/mllp_relay.py`, `test_mllp_relay.py`). **No customer system has been connected.** The key that sent a message can read back how it stands and its final codes (`GET /inbound/messages`). The server does not listen for MLLP itself; a program cannot read queues or anything it did not send |
| Connections page | `connections.py`, `/admin/connections` | Implemented and tested | Each line's state is worked out from settings and stores; "not built" lines say so (NHCX, bank payments, program sign-in) |
| Market separation | `market.py` | Implemented and tested | Hides screens per market; it does not yet scope permissions or data |
| MultiCubeRAG | `retrieval/` | **Implemented but not integrated** | Only `/retrieve` uses it and no page calls that; the coding flow never retrieves. Lexical score is token overlap, vectors come from `HashingEmbedder` (no semantics), no reranker, no labelled evaluation set |
| Graph store | `graphstore/` | **Implemented but not integrated** | No application module imports it; `kgraph.py` (separate, in memory) serves the code-neighbourhood endpoints |
| Policy registry | `policies/` (registry, markets, schedule ingest, simulate) | **Partially implemented** | Imported only by `orgs.py`, `case_schema.py` and itself; the live bill estimate uses the older `policy.py`, which has no effective dates, versions or conflict state |
| Verified organisations | `orgs.py` | **Implemented but not integrated** | Tests only; tenancy still comes from the email domain |
| Canonical case | `case_schema.py` | **Implemented but not integrated** | Tests only; encounter, Case, TPA claim and US claim each keep their own ids |
| Privacy pack | `privacy.py` | **Implemented but not integrated** | Threat model, PHI log check and retention exist; nothing schedules or calls them |
| Self-training, RL, AutoML zoo | `selftrain.py`, `rl.py`, `automl_zoo.py` | Experimental | Not part of any production decision, which matches the plan's rule on GRPO |
| Intelligence orchestrator | planner, tool registry, verifier, decision engine | **Missing** | The flow is a fixed graph; there is no typed tool registry or independent verifier |
| Revenue and denial intelligence | | **Missing** apart from the denial work list | CARC-to-action mapping exists; no prediction or leakage detection |
| Clearinghouse, NHCX, ABDM, insurer and bank connections | adapters only | **Blocked by external credentials and partners** | Sandbox adapter is clearly labelled |
| Independent accuracy evidence | | **Blocked by data** | No independently adjudicated cases exist; every metric is synthetic |

## D. Test results and failures

| Check | Command | Result |
|---|---|---|
| Backend tests (local, Python 3.13) | `cd ml && JOBLIB_MULTIPROCESSING=0 python -m pytest -q -W ignore` | **470 passed, 3 skipped** |
| Web type check | `cd web && npm run typecheck` | Clean |
| Web production build | `cd web && npm run build` | Succeeds |
| CI `ml` and `ml-postgres` jobs | GitHub Actions `ci` | **Failing since commit `42e65df`** (SAS connector): `tests/test_sas_connector.py` imports pandas, which CI does not install. 75 of the last 107 CI runs failed. **Fixed in this branch** by adding `pandas==3.1.2` to the dev extras |
| CI `web` and `web-smoke` jobs | GitHub Actions `ci` | Passing |
| Lint (pyflakes rules) | `ruff check codingict --select E9,F` | 20 findings: 14 unused imports, 4 unused variables, 1 f-string, **1 real bug**: `retrieval/search.py` exported a `Retriever` name that does not exist (fixed in this branch) |
| Security scan | `bandit -r codingict -lll` | 3 high: MD5/SHA1 used for content ids in `retrieval/ingest.py`, `graphstore/reference.py`, `selftrain.py`. None protects a secret; mark them `usedforsecurity=False` |
| Python dependencies | `pip-audit` on `pyproject.toml` | `setuptools 81.0.0` (build only; fixed in 84.1.0); `orjson 3.13.0` (transitive, via LangGraph) has four advisories |
| Web dependencies | `npm audit --omit=dev` | 0 vulnerabilities |

## E. Security and data isolation findings

| # | Finding | Risk | Fix |
|---|---|---|---|
| 1 | `MULTI_TENANT` is not set on Render, so every approved user shares one workspace | All synthetic today; unacceptable once a second client signs | Turn on with verified organisations (PR 3) |
| 2 | A tenant is the user's email domain. Everyone at `gmail.com` would share a tenant, and anyone with a company address joins that company's tenant without approval | Cross-client exposure | Tenant from verified membership in `orgs.py`, not the domain |
| 3 | Without `BACKEND_TOKEN` the API has no sign-in and allows any origin; with `AUTH_DISABLED=1` the web has none. Nothing stops production starting that way | One wrong setting opens everything | Refuse to start in production with either fallback (PR 2) |
| 4 | The backend token is compared with `!=` and is one shared secret | Timing leak; no rotation | Constant-time compare; accept a current and a next token |
| 5 | TPA, US claims, Cases, QA, alerts and outbox are SQLite files in the tenant folder; only the encounter store can use PostgreSQL row-level security | Isolation rests on the folder path alone | Owner's direction, 18 Dec 2026: PostgreSQL, not SQLite. **Moved the same day:** QA, intake cases, TPA alerts and the billing outbox (`test_pg_stores.py`), then US claims (`test_us_claims_store.py`), and last India TPA claims (`test_tpa_claims_store.py`), each with row-level security and tests that a tenant sees only its own rows. No claims store is left on a SQLite file when PostgreSQL is configured |
| 6 | Hospitals and payers on the India desk are free text (`hospital:<name>`) | A name is not an identity | Link them to verified organisations |
| 7 | Every approved user can read every claim (all GETs are "read"), US and India alike | More access than a role needs | Market- and role-scoped read permissions |
| 8 | The LLM sees note text; its answer can stop auto-coding but cannot approve, pay or submit | Correct authority boundary; injected text in a note could still make it object | Keep it advisory, and check every objection deterministically |
| 9 | OpenRouter sends note text off the server; only configuration keeps it to synthetic data | PHI leaving the boundary once real data arrives | Block hosted LLMs for any tenant marked real-data unless the contract allows it |
| 10 | Audit events are append-only rows, not hash-chained; TPA and US events sit in separate tables | Tampering would be hard to prove | Hash-chain events per case once the canonical case exists |
| 11 | With forced row-level security the application's own database login cannot be backed up with `pg_dump` ("query would be affected by row-level security policy"), and a managed database may give no other login | No database backup of one's own on such a host | **Fixed 19 Dec 2026:** `codingict/backup.py` reads every tenant in one snapshot and compares each tenant table with the database's own row count, so a tenant it did not know of makes the backup fail; restore is one transaction that checks itself (`test_backup.py`, and the drill's database leg). Limits: tables over about 230 MB, a busy database |
| 12 | Found 19 Dec 2026 while building that backup: the flow checkpoints (saved state of a paused note, its text included), the case registry tables, the document readings (`extractions`, `extraction_events`) and `users` are not under row-level security in PostgreSQL. On the hosted database: 10 of 27 tables | For these tables tenants are kept apart by the application's queries only | **Fixed 19 Dec 2026:** tenant policy on the case registry and the document readings (`test_tenant_column_rls.py`) and on the three checkpoint tables (`test_checkpoint_rls.py`). `users` and `checkpoint_migrations` are shared on purpose. The Preflight report has a "Tenant isolation" line that names any table found outside the policy. On the hosted database after the deploy that line read: row-level security on 25 tables, the other two shared on purpose; all 46 paused notes were still readable |
| 13 | Found 19 Dec 2026 from the first backup taken on the hosted database: it runs PostgreSQL 18.7, and every database test had run on PostgreSQL 16 | A difference between the two versions would have shown on the live site first | **Fixed 19 Dec 2026** for the tests: CI job `ml-postgres-18` runs the whole suite on `postgres:18`. Still open: it is not among the checks a merge requires (a repository setting) |
| 14 | Found 19 Dec 2026 while planning file uploads from other systems: the web service passed on only the first 10 MB of an upload. Next.js keeps that much of a request body by default, drops the rest without an error and rewrites the length, so neither the route nor the API could tell. The API accepts files up to 12 MB | A scan between 10 and 12 MB was refused as damaged; a text file that large was read short, with nothing said (shown on synthetic files: 10,449,920 of 11,004,060 characters were read) | **Fixed 19 Dec 2026:** the web service keeps 16 MiB (`web/next.config.ts`), and every route that passes a body on accepts at most 15 MiB (`web/lib/body.ts`), so a body that lost its end is refused as too large. `scripts/smoke_uploads.py` checks it on the built app in CI, with and without a declared length; it fails when either safeguard is removed |
| 15 | Found 19 Dec 2026, also while planning file uploads from other systems: a document that had been erased came back when the same file was uploaded again. The original was written to disk again while its reading still said "erased", and the retention sweep, which goes by readings not yet erased, never removed the copy | An erasure could be undone by an upload, and a system that sends its files again would do so without anyone deciding it | **Fixed 19 Dec 2026:** an upload of an erased document is refused with 409 before anything is stored or read (`ingest_api.refuse_erased`, `test_an_erased_document_is_not_stored_or_read_again`). Open, for the owner: whether a document removed by the retention sweep may come back when it arrives again. Today it may not |
| 16 | Found 19 Dec 2026 while reviewing file uploads from other systems: a Word file is a zip archive, and one of 12 MB could declare gigabytes, all read into memory when it was opened. On synthetic files a 0.4 MB archive unpacked to a 100 MB body and reading it peaked at 305 MB of memory; a 1.5 MB archive peaked at 1.1 GB | One upload, from a signed-in person or a system with a key, could run the API out of memory | **Fixed 19 Dec 2026:** a Word file that unpacks to more than 48 MB, or whose text alone is larger than 12 MB, is refused before it is opened (`intake.sniff`, `test_a_word_file_that_unpacks_to_far_more_than_it_weighs_is_not_opened`). Not covered: a PDF built to be slow to draw is bounded only by the page limit of 30 and a time limit of two minutes a page |
| 17 | Found 19 Dec 2026 from the request log of a local server: the pages that upload a file sent its name in the address (`?filename=`), and the API's request log wrote whole addresses | A file named after a patient put that name into the API's log, and into the address asked of the web service | **Fixed 19 Dec 2026:** the request log keeps to the path (`logsafe.drop_query`), and every upload names its file in the `X-File-Name` header (`test_logsafe.py` runs a real server and reads the line it writes; `test_assemble.py`; `scripts/smoke_uploads.py`). Logs written before this hold the old addresses. Seen on the hosted site on 19 Dec 2026 after both services were deployed at `0ab8c2f`, without writing anything: the API's request log shows `POST /ingest/document?...` and `POST /intake/document` with no file name; `/inbound/files` answers 401 without a key and with an unknown one, 413 over 12 MB, 405 to GET; an upload of 12 MB and one byte is refused whole (413). The path that accepts a file from a system was not exercised there (no key was made), nor was the erasure rule |
| 18 | Found 19 Dec 2026 while writing the MLLP relay: the sample senders a hospital copies (`send_document.py`, `send_file.py`) followed a redirect. Python repeats a redirected POST (301, 302, 303) as a GET at the new address, with the `Authorization` header and without the body | An address that redirects (a mistyped host, a domain that forwards) got the hospital's key and, for a file, its name; the script printed that address's answer and exited 0, so a document that went nowhere was reported as received. Shown with two local servers on Python 3.13 | **Fixed 19 Dec 2026:** the two senders and the relay do not follow a redirect and report it as one (`test_integration_scripts.py`, `test_mllp_relay.py`). A key that was ever sent to a redirecting address should be revoked and made again |

## F. Ten highest-priority engineering gaps

1. CI has been red for half a day, so no change has been verified automatically (fixed in this branch).
2. Live runs as a single tenant, and the tenant design (email domain) is unsafe for more than one client.
3. Development identity fallbacks can reach production by configuration.
4. No canonical case: one patient's encounter, documents, India claim and US claim are not linked by one id.
5. The LLM second opinion is not checked, and it currently blocks correct claims.
6. No intelligence orchestrator: no typed tools, no independent verifier, no decision states beyond auto, review and query.
7. Retrieval is not in the coding path and has no semantic embeddings, reranker or labelled evaluation.
8. Policy decisions do not record source version, effective dates or conflicts; the policy registry is not wired.
9. US scope stops at professional 837P: no 837I, ICD-10-PCS, HCPCS modifiers, and no conformance testing.
10. No independently adjudicated data, so no claim about accuracy can be made yet.

## G. Recommended pull request sequence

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

- PR 2 has no dependencies. PR 3 depends on PR 2. PR 4 can run beside PR 3. PR 5 depends on PR 3, because a case belongs to a tenant.
- The orchestrator (PRs 7 to 9) depends on the canonical case for context resolution, but the tool registry can start beside PR 5.
- Retrieval evaluation (Milestone 3) needs a labelled query set: someone with coding knowledge must label it. That cannot be synthetic if it is to measure anything.
- Milestones 4 and 8 need independently adjudicated, de-identified cases from a client.
- Milestone 6 needs a clearinghouse sandbox account; Milestone 7 needs an insurer, TPA or NHCX sandbox. Both are outside engineering control.
- Ownership: the other agent owns `validate/`, `graphstore/`, `retrieval/`, `policies/`, router and training, and `users.py`. Milestones 3 and the router parts of 9 sit with it; this agent takes 1, 2 and the market workflows.

## I. Effort by milestone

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
