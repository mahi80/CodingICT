# Architecture

CodingICT splits autonomous coding into steps that can each be tested on their
own. Users compose those steps into **flows** in a drag-and-drop editor, and the
backend compiles each flow to a **LangGraph** graph. Every modelling choice
(which extractor blend, which router model, which thresholds) is made by
AutoML on held-out data, not by hand. Coder reviews feed reinforcement
learning, and a promotion gate decides whether the improved model goes live.

```
 Browser ──► Next.js (web/)                                     Render: web service
             proxy.ts: Google / Microsoft sign-in, approval check
             /welcome landing + video · Workbench · Flow builder · Review queue ·
             Data & training · Metrics · Learning (RL) · Access approvals (admin)
             app/api/[...path]: authenticated proxy, adds BACKEND_TOKEN + user email
                    │ private network
                    ▼
             FastAPI (ml/codingict/api.py)                        Render: private service
               users.py      sign-in requests, approvals (SQLite)
               graph.py      Workspace: models · champion · flows · encounter threads
               flow.py       node palette + flow JSON → LangGraph StateGraph
               llm.py        OpenRouter / Ollama second opinion and CDI query drafts
               train.py      AutoML training job (subprocess)
               rl.py         GRPO fine-tuning from coder feedback (subprocess)
                    │
             artifacts/ (persistent disk): models/<version>, champion.json, flows/,
               workflow.sqlite (LangGraph checkpoints), feedback.jsonl, users.sqlite, jobs/
```

## The coding steps

| Step | Module | What it does | Why it's separate |
|---|---|---|---|
| Self-supervised pretraining (optional) | `models/jepa.py` | **JEPA**: a context encoder sees the note with spans masked; a predictor must match the latent representation an EMA target encoder gives the hidden spans. Loss is in representation space, not tokens. Initialises the supervised encoder | Uses unlabeled notes, which are plentiful when labels are not |
| Concept extraction | `models/transformer.py` | Transformer encoder with **label-wise attention** (LAAT / PLM-ICD style). One probability per clinical concept, plus the note text each concept attended to | The evidence spans make every code auditable |
| Second extractor | `models/baseline.py` | TF-IDF (1–2-grams) + one-vs-rest logistic regression | Strong and cheap. Disagreement between the two is a routing signal |
| AutoML blend | `automl.py` | Searches the transformer/TF-IDF blend weight and decision threshold that maximise **claim exact match** on dev | Nobody hand-tunes thresholds |
| Guideline rules | `rules.py` | ICD-10-CM Official Guidelines as code: combination codes (I12.9, I11.0, I13.0, E11.22), Excludes1, integral symptoms, BMI, laterality queries, preventive exams. Each rule can be toggled per flow and writes an audit entry | Rules are deterministic; a model should not relearn them, and auditors need to see each one |
| E/M leveling | `mdm.py` | Office visit level from MDM (problems / data / risk, 2 of 3), with negation handling | Rule-based and explainable line by line |
| AutoML router | `router.py` | Predicts P(entire claim correct) from 15 confidence and consistency features. Tries logistic regression, random forest, extra trees, HistGradientBoosting, LightGBM and an MLP with out-of-fold dev predictions, keeps the one that **auto-codes the most claims at the target precision**, and calibrates its threshold | Decides the automation rate; trained on data the extractors never saw |
| LLM second opinion (optional) | `llm.py` | OpenRouter or local Ollama audits the proposed codes and E/M against the note. Any objection, low confidence or outage sends the claim to a human | A different kind of model catches different mistakes |
| Orchestration | `flow.py`, `graph.py` | Flow JSON → `StateGraph`. Multi-port nodes become conditional edges; `review.human` calls `interrupt()`; SQLite checkpointer per encounter | Coding policy changes far more often than models, and its owners aren't engineers |

### Why "concepts" and "codes" are separate

The neural model predicts **what the provider documented** ("hypertension",
"CKD stage 3a", "type 2 diabetes"). The rules produce **what is billed**:
`I12.9`, `N18.31`, `E11.22`. This removes most combination-code errors, lets a
guideline update ship as code plus tests without retraining, and gives a
readable audit trail. When a dataset has only final codes, the model learns
them directly; the rules are idempotent on final codes.

## Flows

A flow is JSON: nodes `{id, type, config, position}` and edges
`{source, sourceHandle, target}`. `validate_flow` checks one input, at least one
finalize node, every output port connected once, no loops, data dependencies
on **every path**, and unreachable nodes (warnings). The editor validates on
every change and marks problems on the nodes.

Three flows ship by default: **autonomous coding with review**, a
**behavioral-health** specialty queue, and **cognitive coding** (router-approved
claims also pass an LLM review and a transformer/TF-IDF discrepancy check
before they go out). Flows use the model alias `champion` unless pinned to a
version.

### Node palette

| Type | Ports | Notes |
|---|---|---|
| `input.note` | out | entry point |
| `model.transformer` | out | threshold override |
| `model.tfidf` | out | can be the primary extractor |
| `model.ensemble` | out | AutoML blend; blank fields = values chosen at training |
| `rules.icd10` | out | per-rule enable list |
| `em.mdm` | out | |
| `route.automl` | auto / review | threshold override; autonomy `auto` or `shadow` (always review, record the would-be decision) |
| `gate.consensus` | agree / discrepancy | transformer and TF-IDF disagree on any code |
| `gate.validation` | pass / exception | blocks on hard findings, or hard + soft (default) |
| `edits.prebill` | pass / exception | payer pack (or the encounter's payer); blocks on deny, or deny + review (default) |
| `llm.review` | agree / disagree | provider, model, minimum confidence, fail-safe on outage |
| `gate.flags` | clean / flagged | any guideline flag |
| `gate.confidence` | pass / fail | min margin from the decision threshold |
| `gate.specialty` | match / other | e.g. a behavioral-health coder pool |
| `review.human` | out | `interrupt()`; named queue |
| `output.webhook` | out | POST the claim to billing (dry run by default) |
| `output.claim` | — | finalizes and logs coder feedback |

To add a node type, write one function decorated with `@node(...)` in
`flow.py`; palette, validation, editor and compiler pick it up.

## Decision safety (`safety.py`)

Every result carries graded **validation findings**:

| Severity | Examples | Effect |
|---|---|---|
| hard | guideline-rule conflicts and provider queries (R6, R8, R11), invalid code format, > 10 % unknown words, instructions aimed at an AI inside the note | never auto-coded |
| soft | a model code whose supporting text is negated, historical, about a family member or uncertain (ConText-style assertion check on the evidence span); a valid code outside the loaded code-set release; 3–10 % unknown words; unseen specialty | shown to the coder; `gate.validation` blocks on them by default |

and **provenance**: model version, code-set release, hashes of the rule and safety code, flow id and
version, LLM provider/model, timestamp. The same versions are stored with every audit event.

## Human in the loop and learning

Every `output.claim` step has a hold gate in front of it that is not in the palette and cannot be removed. A claim
no coder has decided is held there when it has no diagnosis code at all, when Intelligence Assurance has paused
its code family, or when one of the customer's conventions (`customer_config`) matches; it pauses for a coder in
the queue the rule names, or `holds`. The gate leaves no
mark on the trace when nothing is held.

`review.human` pauses the thread; `POST /encounters/{id}/review` resumes it with
`Command(resume=…)`. A coder can **approve**, **edit** (a reason is required), **reject** (no claim; the
note becomes a provider query) or **escalate** (the thread stays paused, now in the supervisor queue).
Every step is written to an append-only `events` table (`GET /encounters/{id}/audit`) with the actor's
email and the versions in force. `output.claim` appends every coder-touched claim to
`artifacts/feedback.jsonl`, marked `trainable` only for approvals and corrections whose reason is
`model_error`, `guideline` or `specificity`: preference, payer-policy and documentation-gap edits never
train the model. `POST /encounters/{id}/query` drafts a compliant
clinician query (CDI) with the LLM when documentation is the problem.

**GRPO** (`rl.py`) treats the concept model as a policy over Bernoulli
concept sets. For each reviewed note it samples a group of concept sets, turns
each into a claim with the guideline rules, and scores it against the coder's
final codes (exact match = 1, otherwise TP / (TP + 2·FP + FN): a wrong code
costs more than a missed one). Advantages are relative to the group mean, the
update is PPO-clipped, and a KL penalty keeps the policy near the starting
model. After fine-tuning, the blend, thresholds and router are re-calibrated
on dev, and the **promotion gate** compares old and new on the untouched test
set and on held-out feedback. Only if neither drops and the auto-coded
precision target still holds does `champion.json` move to the new version.

Runs start from the **Learning (RL)** page or on their own every
`CODINGICT_AUTOLEARN_EVERY` new reviews.

## Model versions

```
artifacts/models/<name>/
  model/          transformer.pt/.json, tfidf.pkl, router.pkl/.json, pipeline.json (blend, threshold, AutoML log)
  report.json     every evaluation number shown on the Metrics page
  samples.json    held-out examples for the workbench
  data/           the exact dev and test splits (used for RL re-calibration and the promotion gate)
artifacts/champion.json   {"model": "<name>", "previous": ..., "promoted_at": ...}
```

## Access control

* The browser only talks to Next.js. `proxy.ts` sends anyone without a session to `/welcome`, and anyone not yet approved to `/pending`.
* Sign-in is Google or Microsoft Entra ID (Auth.js). Every sign-in is recorded by the API; new people are `pending`.
* `ADMIN_EMAILS` are approved and can approve, deny or revoke others on **Access approvals**. `APPROVED_EMAILS` are approved on first sign-in. `APPROVED_DOMAINS` approves Google-verified addresses in a domain; Microsoft sign-ins from that domain still wait for an admin, because Entra can issue an email claim its tenant never verified.
* The approval status is re-read every 30 seconds, so a revocation takes effect quickly.
* `app/api/[...path]` forwards to FastAPI with a shared `BACKEND_TOKEN` and the signed-in email. FastAPI rejects any call without the token, and admin endpoints check the email against `ADMIN_EMAILS`. On Render the API is a private service with no public URL.

## Storage (`db.py`)

| Data | Where |
|---|---|
| encounters index, audit events, sign-in approvals, organisations and memberships, the case registry, document extractions, LangGraph checkpoints (paused review threads) | PostgreSQL when `DATABASE_URL` is set (schema `CODINGICT_DB_SCHEMA`, default `codingict`; `PostgresSaver`), else SQLite files. Row-level security covers the encounters index and audit events and, since 19 Dec 2026, the case registry and document extractions (on their `tenant` column) and the checkpoints (a `tenant_id` added to LangGraph's tables, filled from the tenant the saver's connection names); sign-in approvals, organisations and memberships are shared by design |
| QA audit sample, billing outbox, TPA alert records, intake cases | PostgreSQL when `DATABASE_URL` is set, since 18 Dec 2026: tables `qa_items`, `billing_outbox`, `tpa_alerts_sent`, `intake_cases`, with the tenant in every key and row-level security. The workspace's old SQLite file is carried over once. Else a SQLite file in the workspace |
| US claims: claims, events, X12 and FHIR files, the clearinghouse outbox, claim and control numbers, received files | PostgreSQL when `DATABASE_URL` is set, since 18 Dec 2026: tables `us_claims`, `us_events`, `us_files`, `us_outbox`, `us_seq`, `us_inbound`, with the tenant in every key and row-level security. The workspace's old `us_claims.sqlite` is carried over once. Else that file. Every change is one transaction on either database (see below) |
| India TPA claims: claims, events and the letters and payment-instruction outbox | PostgreSQL when `DATABASE_URL` is set, since 18 Dec 2026: tables `tpa_claims`, `tpa_events`, `tpa_outbox`, with the tenant in every key and row-level security. The workspace's old `tpa.sqlite` is carried over once. Else that file. Every step is one transaction, from reading the claim to saving it, so two people acting at the same moment cannot both approve, settle or pay |
| assurance log and pause switches | a hash-chained file by default; PostgreSQL behind database roles with `ASSURANCE_DATABASE_URL` |
| models, flows, coder feedback (`feedback.jsonl`), training jobs, policy and customer-setup registries, release ledger, access and alert logs | files on the artifacts disk |

PostgreSQL is the database for a deployment. SQLite is the fallback when no `DATABASE_URL` is set: local
development and the test suite. The live demo runs on PostgreSQL.

SQL is written once in SQLite style (`?` parameters, `ON CONFLICT ... DO UPDATE`); `db.py` translates the
parameters for psycopg and uses a small connection pool that replaces dead connections. `DB.transaction()` runs
several statements as one unit on either database. For a per-workspace store, `DB.store_table` creates the table
(on PostgreSQL with a `tenant_id` filled from the connection and forced row-level security) and `DB.adopt_sqlite`
copies the workspace's old file in once, in one transaction, recorded in `store_adoptions`.

**US claims: one change, one transaction.** Each change to a claim (`rcm/claims.py`, the methods marked `@atomic`)
reads the claim, checks it and saves it together with its event, its file and its queued message, and nothing else
changes the workspace's claims in between: writers take turns per workspace, across processes too on PostgreSQL.
So a claim submitted by two people at once goes out once, a remittance received twice at once is paid once, and a
response that fails part-way applies nothing and can be received again. A message in the clearinghouse outbox is
taken (`sending`) before it is sent, so two dispatchers never send the same file, and no transaction is open while
the other side is being talked to. A message still `sending` after 15 minutes belongs to a dispatcher that died
mid-send: it becomes `unknown`, and a person checks before any resend, as after a timeout.

## Pre-bill claim edits (`edits.py`)

Coding answers "what does the note support?"; edits answer "will this claim be accepted as built?".
They are written rules, never learned weights:

* each edit has an id, a severity (`deny`: rejected as built; `review`: denial or audit risk), a source,
  an effective-date window and belongs to a pack with a payer scope;
* a pack's version is a hash of its rules' content, and decisions record `edit_packs` in provenance;
* the date of service selects which edits are in force, so the same claim on the same date always gets
  the same answer; `GET /encounters/{id}/edits/replay` re-runs today's packs on a past claim and
  reports findings added or removed;
* every final claim records its edit result too, whether or not the flow had an edits node, because
  the coder has the final say but the claim shows whether it would pass;
* `core` holds structural ICD-10-CM / E/M edits; `ncci-<quarter>` holds real CMS NCCI
  practitioner PTP pairs and MUE limits for the `medicare` payer, with the quarter as its
  version and effective window (loaded from the git-ignored tables fetched by
  `scripts/fetch_ncci.py`); `demo-payer-a` and `demo-payer-b` are fictional packs that show
  payer scope and effective dating where no real NCCI/MUE rule exists (the demo
  immunization-with-E/M rule was replaced by the real NCCI PTP pairs 90471-90474 x E/M).

## Evaluation protocol

* Split: 2/3 train (extractors, JEPA), 1/6 dev (AutoML blend, router selection and threshold, RL re-calibration), 1/6 test (every reported number and the promotion gate).
* Claim accuracy is **exact match** on the full ICD-10 code set, plus E/M when the gold label has one.
* Encounters with guideline flags always go to review.
* Also reported: unsupported- and missed-code rates, evidence coverage (on 200 notes), and how often
  the core edits would deny predicted and gold claims.

## Security notes

* `tfidf.pkl` and `router.pkl` are pickles. Load model versions only from directories you trust.
* OpenRouter sends note text to a third party. Use Ollama, or a provider under a BAA, before notes contain PHI.
* The demo data is synthetic. Real notes must be de-identified, or the service must run in a HIPAA-compliant environment with a BAA.
