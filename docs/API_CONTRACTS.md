# API Contracts

The API is a single FastAPI application in `ml/codingict/api.py` (version `0.2.0`) with routers included
from `intake_api.py`, `assistant_api.py`, `refdata_api.py`, `flow_versions_api.py`, `query_api.py`,
`stp_api.py`, `codeset_api.py`, `e2e_api.py`, `validate_api.py`, `outbox_api.py`, `ingest_api.py`,
`demo_api.py`, `preflight_api.py`, `tpa_api.py` and `market_api.py`. The generated OpenAPI document is
served at `/openapi.json` with interactive docs at `/docs` and `/redoc` (subject to the same backend
token check when `BACKEND_TOKEN` is set).

This page is the human-readable contract for the current endpoints. Route shapes below were extracted
from the running `app.routes` table; response bodies are JSON unless noted.

## 1. Transport, authentication and errors

### Base URL and proxy

- The browser talks only to Next.js. `web/app/api/[...path]/route.ts` forwards `/api/<path>` to
  FastAPI `/<path>` after checking the Auth.js session and approval status.
- When `BACKEND_TOKEN` is set, FastAPI requires header `x-backend-token: <BACKEND_TOKEN>` on **every**
  route except `GET /health`. Missing/wrong token returns **401** `{"detail": "missing or invalid backend token"}`.
- The Next proxy adds `x-backend-token` and `x-user-email: <signed-in email>`. Direct API callers
  (scripts, tests) must send both when `BACKEND_TOKEN` is configured.
- `web/app/api/[...path]/route.ts` maps browser `/api/admin/users*` to `/auth/users*`,
  `/api/admin/pending-count` to `/auth/pending-count`, hides `/api/auth/*` (404), and refuses a body
  over 13 MiB with **413** (`{"detail": "The file is too large."}`), before reading it when its length is
  declared. `/api/auth/*` is handled by Auth.js, not forwarded.
- A body is passed on whole or not at all, and nothing of it is read before the caller is known. The web
  service's gate (`web/proxy.ts`) runs for pages and for sign-in (`/api/auth/*`) only. For a request the gate runs
  on, Next.js takes the body into memory before any route code runs and keeps only its first 64 KB
  (`experimental.proxyClientMaxBodySize`, set in `web/next.config.ts`), so no address that takes an upload is
  behind it. `/api/*` and `/inbound/*` answer for themselves: **401** or **403** from the session, or **401**
  for a key the API does not know, before the body is read; then the body is read through `web/lib/body.ts`
  up to the route's limit, and a larger one gets **413**. The limits are in `web/lib/limits.ts` (a person's
  upload 13 MiB, a system's file 12 MiB, a system's document 2 MB). `scripts/smoke_uploads.py` checks all of
  this on the built app in CI, and `ml/tests/test_web_gate.py` keeps the conditions it rests on.
- With `BACKEND_TOKEN` unset (local development only), auth and role checks are skipped and CORS allows
  all origins.
- Paths under `/inbound` have no person behind them: `POST /inbound/documents`, `POST /inbound/files` and `GET /inbound/messages` on the web service
  (`web/app/inbound/*/route.ts`), for other systems. They need no session; they need
  `Authorization: Bearer <integration key>`, and forward the body to the same path on FastAPI with `x-backend-token`
  and `x-integration-key` (and, for a file, its name in `x-file-name`), and nothing else from the caller. FastAPI
  checks the key; no role applies, and a key opens no other path. See section 10a.

### Roles and permissions

`ml/codingict/users.py` defines roles and permissions; `api._permission_for()` maps requests to a
permission, then `_permission_gate()` checks the approved user record for `x-user-email`.

| Role | Permissions |
|---|---|
| `coder` | `read`, `encounters:write`, `review:write`, `flows:edit` |
| `auditor` | `read` |
| `supervisor` | `read`, `review:write` (the team lead: level 2 of both ladders) |
| `physician` | `read`, `review:write`, but only for `POST /encounters/{eid}/review` and the desk's `approve`, `deny`, `settle`, `pass-up` and `send-back` (level 3 of both ladders) |
| `tenant_admin` | `read`, `admin:tenant`, `users:approve`, `flows:edit`, `encounters:write` |
| `platform_admin` | `read`, `admin:tenant`, `admin:platform`, `users:approve`, `roles:write`; also gains coder permissions when `ADMINS_CAN_CODE` is not `0` |

Permission rules in order (`_permission_for`):

- `GET /health`, `POST /auth/users/login`, `GET /auth/users/{email}`: no permission once the backend
  token is valid.
- `POST /auth/users/{email}/role`: `roles:write`.
- Other `/auth/users*` and `/auth/pending-count`: `users:approve`.
- Any `GET` (except the public cases above): `read`.
- `DELETE /flows*`: `admin:tenant`; other non-GET `/flows*`: `flows:edit`.
- `/datasets*`, `/train*`, `/autolearn*`: `admin:tenant`.
- `POST /encounters/{eid}/review` and `POST /encounters/{eid}/query/answer`: `review:write`.
- `POST /tpa/claims/{cid}/{approve|deny|settle|pay|assign|pass-up|send-back|instruct-payment|confirm-payment|fail-payment|appeal-decision|close-investigation}` and `POST /tpa/reconcile`: `review:write`. A physician holds this permission only for the routes listed in the role table (`api._physician_gate`).
- `POST /rcm/claims/{cid}/{close|appeal|write-off/approve|write-off/reject}`: `review:write`.
- Non-GET `/customer-config*`: `admin:tenant`. Its GETs that show drafts or the review trail check `admin:tenant` in
  the handler; `GET /customer-config/effective` and `/customer-config/replay/{eid}` need only `read`.
- Everything else (non-GET): `encounters:write`.

Additional in-handler owner/admin gates exist: training/dataset/autolearn actions use `admin:tenant`;
`POST /outbox/run` and `POST /outbox/{mid}/requeue` call `_admin_gate` (`admin:tenant`).

### Multi-tenancy

When `MULTI_TENANT` is `1`/`true`/`yes`, middleware derives the tenant from `x-user-email`; a missing
signed-in user on routes other than `/health` and `/auth/*` returns **401**. Tenant-scoped requests use
the per-tenant workspace root (`tenant.root_for`) and tenant-scoped DB rows; with PostgreSQL, RLS is
available through `db.DB.enable_rls`.

### Error envelope

FastAPI errors are `{"detail": "<message>"}`. Flow validation errors return
`{"detail": {"message": "...", "problems": [...]}}` with **422**. Common status codes:

| Code | When |
|---|---|
| 401 | Missing/invalid `x-backend-token`; multi-tenant signed-in user missing |
| 403 | Not signed in/approved, role lacks permission, admin-only route |
| 404 | Unknown flow, encounter, claim, case, model, job or message |
| 409 | State conflict (already finalized/sent, claim state not allowed, missing billing configuration) |
| 413 | Upload or proxy body over the limit |
| 422 | Pydantic validation error, bad flow, unsupported file or invalid claim/bill input |
| 503 | Configured external dependency (LLM) unavailable |

Uploads for `/intake/*` and `/ingest/document` are sent as the **raw request body** (not multipart).
The original name is passed in the `X-File-Name` header, percent-encoded, so that it is in no address and no
request log; the web proxy forwards that header. `?filename=` is still read when the header is absent. The name is
cut to its last path part and to 200 characters (**422** beyond that) and is a hint only. File type and size limits
are reported by `GET /intake/limits` (`MAX_BYTES`, pages, CSV rows, OCR availability, accepted types).

## 2. System, auth and settings

| Method | Path | Contract |
|---|---|---|
| GET | `/health` | Public readiness: `{ok, models, default_model}` |
| GET | `/preflight` | Meeting/demo readiness checks with green/amber/red levels (market, model, coding, OCR, bill, showcase, billing, vision, LLM) |
| GET | `/tenant` | Current tenant context |
| GET | `/catalog` | ICD-10 and E/M catalog |
| GET | `/market` | Current market selection and profile/readiness |
| POST | `/market` | Choose market (`US`, `IN`, `ALL` as supported by `market_api.py`) |
| GET | `/settings/llm` | Which LLM providers are configured; keys never returned |
| GET | `/showcase` | Prepared showcase state |
| POST | `/showcase/reset` | Reset the showcase demo |
| GET | `/policies` | Demo/e2e policy list |
| POST | `/assistant/chat` | Assistant chat endpoint |
| POST | `/auth/users/login` | Record sign-in `{email, name?, provider?, email_verified?}`; new users stay `pending`; returns status/admin |
| GET | `/auth/users` | List users (admin approval) |
| GET | `/auth/users/{email}` | Look up one user's approval status/admin flag |
| POST | `/auth/users/{email}` | Approve/deny/pending decision `{status}` (`users:approve`) |
| POST | `/auth/users/{email}/role` | Set role `{role}` (`roles:write`) |
| GET | `/auth/pending-count` | Count of pending sign-ins |
| GET | `/eligibility` | Eligibility check using configured `ELIGIBILITY_URL` |

## 3. Intake and ingestion

| Method | Path | Contract |
|---|---|---|
| GET | `/intake/limits` | `{max_mb, max_pages, max_csv_rows, ocr, types}` |
| POST | `/intake/document` | Raw document (`?filename=`) → extracted text/fields; nothing stored by this endpoint |
| POST | `/intake/csv` | Raw CSV batch (`?note_column=`) → encounters list |
| POST | `/intake/sas` | Raw `.sas7bdat`/`.xpt` dataset (`?filename=&note_column=`) → encounters list |
| POST | `/intake/sas-program` | Raw SAS program/log → formats, code lists, unconverted items |
| POST | `/intake/bill` | Raw hospital bill/TPA sheet text → fields, itemised charges, totals check |
| POST | `/intake/policy-calc` | JSON `{bill, policy, room_days?}` → payable estimate with steps |
| POST | `/ingest/document` | Secure intake: type/size checks, malware-scan hook, write-once original, layout/class/route; `?expect=&engine=auto&assemble=`; with `assemble=true` links pages into cases. `409` when these exact bytes are a document that was erased from the workspace: nothing is stored or read |
| GET | `/ingest/cases` | List intake cases |
| GET | `/ingest/cases/{cid}` | One intake case and its documents |
| POST | `/ingest/cases/{cid}/move` | Move a document `{sha256, to}` to another case |
| GET | `/ingest/engines` | OCR engine availability (Tesseract, LLM config) |

## 4. Models, learning and datasets

| Method | Path | Contract |
|---|---|---|
| GET | `/models` | List model versions |
| GET | `/report?model=` | Evaluation report for a model |
| GET | `/samples?model=` | Held-out sample examples for workbench |
| GET | `/feedback` | Coder feedback entries |
| GET | `/review-reasons` | Allowed edit/rejection reasons |
| GET | `/datasets` | List uploaded training datasets |
| POST | `/datasets` | Upload a dataset (`admin:tenant`) |
| POST | `/train` | Start training job (`admin:tenant`) |
| GET | `/jobs` | List training/RL jobs and state |
| GET | `/jobs/{jid}` | Job metadata, log and exit code |
| GET | `/autolearn` | Autolearn state and runs |
| POST | `/autolearn/run` | Start a GRPO run manually (`admin:tenant`) |
| GET | `/releases` | Live model and fingerprint, promotion mode, candidates waiting for approval, release ledger |
| POST | `/releases/{model}/shadow?limit=` | Candidate vs live on coder-verified encounters recorded after the candidate was trained (`admin:tenant`) |
| POST | `/releases/{model}/nominate` | Put a trained model up for release (`admin:tenant`) |
| POST | `/releases/{model}/approve` | Make it live; `409` unless nominated by someone else, shadow eligible and files unchanged (`admin:tenant`) |
| POST | `/releases/{model}/reject` | Withdraw a nomination (`admin:tenant`) |
| POST | `/intelligence/understand` | `{request, encounter_id?, case_id?, document_text?}` gives intent (task, authority, setting, supported), context from records (date of service, payer, case, earlier reviews, policies in force, unresolved) and the next step; read-only |
| GET | `/intelligence/dashboard` | The intelligence dashboard (web page `/intelligence`): automation and human touch, coding quality (corrections, blind QA, assurance), documentation queries, US claims, India TPA, model, sources and freshness, alerts. Each section names its source; one failing section returns `{error}` without blanking the rest; measures with no source yet (US appeal success, revenue opportunities) say so instead of a number. Synthetic on the demo; not a validated claim; read-only |
| POST | `/interop/read?format=` | Raw body: a FHIR R4 resource or Bundle, an HL7 v2 MDM/ORU message, or a C-CDA document (format detected when omitted; 2 MB limit). Returns `{source_format, note_text, date_of_service, setting, payer, document_type, source_ids, sections, findings, unresolved}`. Read-only; no URL is fetched; 422 when unreadable |
| POST | `/interop/code?format=&flow_id=` | Reads as above, then codes the note as an encounter with its date of service, and links a case. Inpatient, emergency or empty documents return `status: route_to_person` with a reason. The payer is passed only if it matches a configured payer id; otherwise `notes` says it is unmapped |
| GET | `/ops/alerts?open_only=` | Operational alerts, open first, and which channels are configured (admins) |
| POST | `/ops/alerts/resolve` | `{key, note}` resolve an open alert; `409` if none is open (admins) |
| GET | `/audit/access?record=&actor=&limit=` | Who read which patient record (admins); `409` if the log was altered |
| GET | `/assurance` | This week's assurance report: claims re-verified, findings by rule, paused families, log chain check (`409` if the log was altered), and `store: {mode: file or postgres, separated, problems, reader?, writer?, owner?}`: where the log lives and whether the database keeps the application's role out of it, as checked on the server |
| GET | `/assurance/drift` | Drift of the last days against the weeks before: `{status, signals: [{key, label, status: ok/watch/alert/not_enough, measure, value, watch, alert, n_recent, n_baseline, detail}], recent_days, baseline_days}` (`read`) |
| POST | `/assurance/drift/check` | Measure now and raise an operations alert for each signal at its alert level (admins) |
| GET | `/assurance/report?week=` | Report for an ISO week, e.g. `2026-W51` |
| POST | `/assurance/run` | Re-verify auto-coded claims not yet checked (`admin:tenant`) |
| POST | `/assurance/restore` | `{family?, reason}` turn auto-coding back on for a family or the workspace; logged (`admin:tenant`) |
| POST | `/releases/rollback` | `{reason, to?}` back to the previous or a named release; `409` if its files changed (`admin:tenant`) |
| GET | `/stp/{model}` | Stored straight-through-processing report and any running job |
| POST | `/stp/{model}` | Start STP computation from held-out test (`202`; poll GET) |

## 5. Flows

| Method | Path | Contract |
|---|---|---|
| GET | `/palette` | Available flow node types/ports |
| GET | `/flows` | List flows |
| POST | `/flows` | Create flow (`flows:edit`) |
| POST | `/flows/validate` | Validate flow JSON without saving |
| GET | `/flows/{fid}` | Get flow |
| PUT | `/flows/{fid}` | Update flow (`flows:edit`) |
| DELETE | `/flows/{fid}` | Delete flow (`admin:tenant`) |
| GET | `/flows/{fid}/mermaid` | Mermaid diagram of flow |
| GET | `/flows/{fid}/versions` | Version history |
| GET | `/flows/{fid}/versions/{vid}` | One flow version |

## 6. Encounters, coding and validation

| Method | Path | Contract |
|---|---|---|
| GET | `/encounters` | List encounters |
| POST | `/encounters` | Run a flow on a note and create an encounter |
| GET | `/encounters/{eid}` | Encounter view (result, claim, status) |
| POST | `/encounters/{eid}/review` | Resume paused review: approve, edit, reject, escalate (up one level, needs a note) or return (down one level, needs a note) (`review:write`). Who may act depends on the level the case waits at (`ladder.py`): coder level 1, team lead 1 and 2, physician 3 and only `return`; a platform admin who codes works 1 and 2. A refusal is 403 |
| GET | `/encounters/{eid}/confidence-set` | Codes the model cannot rule out at the calibrated coverage: `{calibrated, coverage, source: reviews/synthetic, codes: [{code, title, confidence, proposed}], not_proposed}` (`read`) |
| GET | `/conformal` | The live model's calibration, or null |
| POST | `/conformal/calibrate` | `{coverage}` (0.5 to 0.99): calibrate on coders' decisions when there are 200 decided codes, else synthetic notes (`admin:tenant`) |
| GET | `/review-ladder` | The three levels with the number of cases waiting at each, which of them the caller works, `time_limit_hours` and `team_lead_when` (the rules that start a case with a team lead) |
| POST | `/encounters/{eid}/query` | Draft a clinician query (CDI) for unsafe coding |
| GET | `/encounters/{eid}/query-thread` | Provider query thread |
| POST | `/encounters/{eid}/query/answer` | Attach provider reply as addendum and recode as linked encounter (`review:write`) |
| GET | `/encounters/{eid}/audit` | Full event history with model/rule/code-set versions |
| GET | `/encounters/{eid}/evidence-check` | Does every billed code cite an affirmed span about this patient |
| GET | `/encounters/{eid}/edits/replay` | Re-run today's edit packs on a past claim and report added/removed findings |
| GET | `/encounters/{eid}/claim/fhir` | FHIR claim export |
| GET | `/encounters/{eid}/claim/x12` | X12 claim export |
| GET | `/encounters/{eid}/graph` | Encounter graph view |
| POST | `/encounters/{eid}/advise` | Where the encounter is on the path to a claim and what to check next |
| POST | `/encounters/{eid}/send` | Queue finalized claim for billing via outbox (requires configured billing endpoint and approval) |

## 7. Codes, edits, rules and retrieval

| Method | Path | Contract |
|---|---|---|
| GET | `/codeset/check?code=&date_of_service=` | Is code valid in the ICD-10-CM edition in force on that date |
| GET | `/codeset/editions` | Loaded ICD-10-CM editions |
| GET | `/edits/packs` | List pre-bill edit packs |
| POST | `/edits/check` | Pre-check any claim against edit rules for payer/date of service |
| GET | `/reference/status` | Reference data status |
| GET | `/reference/icd10cm?q=&limit=` | Search ICD-10-CM reference |
| GET | `/graph/code/{code}` | ICD-10-CM tree position, children, Excludes/Code-first notes |
| GET | `/graph/reconcile` | Graph reconciliation report |
| GET | `/retrieve` | Candidate ICD-10-CM codes for free text with parent/sibling graph hits |

Policy registry (`ml/codingict/policies/registry.py`, `ml/codingict/policies_api.py`) is exposed over
HTTP for admins only (`admin:tenant`), under `/policy-registry` and the alias `/policies/registry`:

| Method | Path | Contract |
|---|---|---|
| GET | `/policy-registry` (or `/policies/registry`) | Registry status and published rules |
| GET | `/policy-registry/status` | Counts by market and status |
| GET | `/policy-registry/rules?market=&status=` | List registry records |
| GET | `/policy-registry/published?market=` | List published records |
| GET | `/policy-registry/effective?market=&as_of=&rule_id=&require=` | Effective rules for exactly one market on a date; never falls back to another market |
| GET | `/policy-registry/rules/{ref}` | One rule by record id or id |
| POST | `/policy-registry/drafts` | Create a draft `{rule, rule_id?, version?}`; the author is the signed-in caller |
| PUT/PATCH | `/policy-registry/drafts/{ref}` | Update a draft before review |
| POST | `/policy-registry/{ref}/submit-review` | The signed-in caller becomes the reviewer; 409 if they are the author |
| POST | `/policy-registry/{ref}/approve` | The signed-in caller becomes the approver; 409 if they are the author |
| POST | `/policy-registry/{ref}/publish` | Publish an approved version (supersedes the previous one) |
| POST | `/policy-registry/{ref}/revise` | Create a new draft version superseding a published one |
| POST | `/policy-registry/{ref}/retire` | Retire a published rule with an effective end date |

With sign-in on, the author, reviewer, approver and retiring actor are always the signed-in caller. A name in the body
(`author`, `reviewer`, `approver`, `actor`) that is not the caller's own is refused with 422, so one admin cannot fill
the other roles. Without sign-in (local development) the body's name is used.

`POST /intake/policy-calc` accepts `{bill, policy, room_days}` for an inline schedule or
`{bill, policy_ref|rule_id, market, as_of|service_date, payer?, product?, tenant?, admission_date?, policy_start?}`
for a registered policy. The result separates `policy_interpretation`, `eligibility`,
`benefit_calculation` and `payment_authorisation`; every step/line/check cites source, version, clause
and effective date. Two applicable registered policies that disagree return HTTP 200 with
`status: "conflict"`, `requires_human: true`, `queue: "policy_conflict"`, the conflicting terms and
no calculated totals. `POST /e2e/run` accepts the same optional `policy_ref` and `market` fields.

## 8. End-to-end runs

| Method | Path | Contract |
|---|---|---|
| POST | `/e2e/run` | Note (+ optional payer/date/bill/policy/room_days) → claim and estimate in one call |
| GET | `/e2e/{eid}` | E2E run status/result |
| POST | `/encounters/{eid}/send` | Queue finalized claim into outbox |

## 9. TPA desk

All routes are prefixed `/tpa` and store claims in PostgreSQL (`tpa_claims`, `tpa_events`, `tpa_outbox`) when
`DATABASE_URL` is set, else in `artifacts/tpa.sqlite`. An outbox message is `queued`, `sending` (a dispatcher has taken
it), `sent`, `unknown` (no answer, or the send was cut short: a person checks) or `failed`. Approve, deny, settle, pay,
assign and reconcile require `review:write` (or admin check); other non-GET routes need
`encounters:write`. Hospital acts (pre-auth, documents, enhancement, discharge, appeal) are recorded as the
hospital's: a member of a verified hospital organisation acts as `user:<email>`, a hospital service account sends
`x-hospital-token` and acts as `service_account:<id>` (`orgs.authenticate_hospital`). A desk user keying in a
hospital's request is recorded as `hospital:<name>` and marked unverified; `CODINGICT_HOSPITAL_IDENTITY=verified`
refuses that. Once a claim belongs to a verified hospital, only its members continue it, and its members get 403 on
approve, deny, settle and instruct-payment. A new pre-auth returns `case_id`.

| Method | Path | Contract |
|---|---|---|
| GET | `/tpa/claims?state=` | List claims (optionally by state) |
| POST | `/tpa/claims` | Create pre-auth claim (patient, hospital, policy, diagnosis, estimate, etc.) |
| GET | `/tpa/claims/{cid}` | One claim with history/documents |
| POST | `/tpa/claims/{cid}/documents` | Add document `{doc, name}` |
| POST | `/tpa/claims/{cid}/request-documents` | Request missing documents |
| GET | `/tpa/reminders` | Document reminder preview |
| GET | `/tpa/document-types` | Configured document types |
| POST | `/tpa/reimbursements` | Record patient-filed reimbursement after self-payment |
| GET | `/tpa/timeliness` | Cashless time-limit timeliness view |
| GET | `/tpa/alerts` | Alert preview (due-soon/missed limits, document reminders) |
| POST | `/tpa/alerts/send` | Send alerts via configured SMTP (once-only records) |
| GET | `/tpa/settings` | Desk limits and settings; `ladder` (level, name, role, limit), the caller's `your_level`, and `waiting_by_level` (open claims at each level) |
| POST | `/tpa/claims/{cid}/approve` | Approve claim (`review:write`) |
| POST | `/tpa/claims/{cid}/enhance` | Record enhancement request with delta |
| POST | `/tpa/claims/{cid}/query` | Raise query on claim |
| POST | `/tpa/claims/{cid}/deny` | Deny claim with clause/reason (`review:write`) |
| POST | `/tpa/claims/{cid}/discharge` | Submit discharge bill text, room days |
| POST | `/tpa/claims/{cid}/settle` | Settle claim amount (`review:write`) |
| POST | `/tpa/claims/{cid}/pass-up` | Body `{note}` (3+ characters): one level up the desk's ladder (processor, team lead, doctor) (`review:write`) |
| POST | `/tpa/claims/{cid}/send-back` | Body `{note}`: one level down (`review:write`) |
| POST | `/tpa/claims/{cid}/assign` | Assign claim to desk user (`review:write`) |
| POST | `/tpa/claims/{cid}/pay` | Record payment with UTR/TDS/advice (`review:write`) |
| POST | `/tpa/reconcile` | Reconcile bank CSV (date, amount, UTR reference) (`review:write`) |

## 9a. US claims: closing and write-offs

| Method | Path | Contract |
|---|---|---|
| POST | `/rcm/claims/{cid}/close` | `{outcome: closed, note}` closes the claim. `{outcome: written_off, note}` records a write-off **request** only (`write_off_request` on the claim; state unchanged) (`review:write`) |
| POST | `/rcm/claims/{cid}/write-off/approve` | Writes the claim off. The approver is the signed-in caller; 409 if they asked for it, if nothing is waiting, or if the claim's state changed since the request (`review:write`) |
| POST | `/rcm/claims/{cid}/write-off/reject` | `{reason}` turns the request down or withdraws it; the claim stays as it was (`review:write`) |
| GET | `/rcm/outbox?status=` | Claim files and EHR write-backs waiting to go out or gone. `status` is `queued`, `sending` (a dispatcher has taken it and is sending now), `sent`, `unknown` (no answer, or the send was interrupted: a person checks before any resend), `failed` or `cancelled` |
| POST | `/rcm/outbox/{id}/resolve` | `{outcome: sent\|requeue\|cancelled, note}` for an `unknown` or `failed` message, with what was checked. 409 for a message that is `sending` right now |

A typed approver name is no longer accepted: an `approver` field on `/close` is ignored.

### The check before a claim is sent

`ml/codingict/rcm/prebill.py`. For a claim that has not been sent (`incomplete`, `ready`, `rejected_999`,
`rejected_277`). It is computed when asked for and never stored; it changes nothing and stops nothing.

| Method | Path | Contract |
|---|---|---|
| GET | `/rcm/claims/{cid}/prebill` | `{fix, look, not_checked, summary}`. 409 for a claim that has been sent, 404 for an unknown one (`read`) |

- The same report is the `prebill` field of every answer that returns a claim still to be sent: `GET` and `PATCH
  /rcm/claims/{cid}`, `POST /rcm/claims`, `/eligibility`, `/ehr`, `/corrected`, and `/submit` when the claim came
  straight back rejected. A claim that has been sent has no such field.
- `fix`: `[{id: "issue", what}]`, the claim's own `issues` (what makes it impossible to send).
- `look`: `[{id, what, why, do, refs?}]` in a fixed order. `id` is one of `dx_not_coded`, `dx_left_out`,
  `visit_level_differs`, `visit_not_billed`, `encounter_recoded`, `date_differs` (only when the ICD-10-CM edition
  or the organisation's settings in force are not the same on the claim's date and on the day the encounter was
  coded for), `dx_no_line`, `line_repeated`,
  `possible_duplicate` (`refs.claim` names the other claim), `eligibility_not_checked`, `eligibility_inactive`,
  `eligibility_unknown`, `eligibility_other_date`, `service_not_billed` (`refs.note`: at most 80 characters of the
  note's own sentence).
- `not_checked`: what the report did not look at, in words. Always: modifiers, prior authorisation, medical
  necessity. Also, when it applies: no coded encounter is linked, the note's text is not available, the claim has a
  line besides the visit, or the workspace has more claims than the look for the same visit goes back (2,000).
- `POST /rcm/claims/{cid}/submit` keeps the ids of the findings that were open in the claim's `Submitted` event as
  `prebill_open` (ids only, never the note's words). Sending is not refused because of them. An empty list means a
  report with nothing open; no `prebill_open` means there was no report (the claim was sent by code that does not
  ask for one, or the check could not be run).
- When the check cannot be run (the encounter store does not answer, say), the report is `{fix, look: [],
  not_checked, summary, failed: true}` and the claim is shown and sent as before; the failure is in the server log.
- An answer whose report quotes the note is written to the read-access log as a read of the encounter by the
  caller, whatever the method; `GET /rcm/claims/{cid}/prebill` is also recorded as a read of the claim.

## 9b. Customer setup: providers, payers and conventions

`ml/codingict/customer_config/` and `customer_config_api.py`. Records follow the policy registry's lifecycle. With
sign-in on, the author, reviewer and approver are the signed-in callers; `acting_as` in a body is refused unless it
is the caller's own name (it exists for local development, where there is no sign-in).

| Method | Path | Contract |
|---|---|---|
| GET | `/customer-config` | Admin. `{markets, kinds, convention_types, edit_packs, in_force: {as_of, fingerprint, counts}, waiting, records}`: every record with its status and review trail |
| GET | `/customer-config/records?kind=&status=&market=`, `/customer-config/records/{ref}` | Admin. Records, drafts included. `ref` is `id` (latest version) or `id@version` |
| GET | `/customer-config/effective?as_of=&kind=` | Any reader. `{snapshot: {as_of, records, fingerprint} or null, records}` in force on a date; no tax ids and no review trail |
| GET | `/customer-config/export?as_of=` | Admin. Everything in force on a date with author, reviewer, approver and content: the customer's audit copy |
| GET | `/customer-config/diff?a=&b=` | Admin. Field-by-field changes between two versions of one record |
| GET | `/customer-config/replay/{eid}` | Any reader. `{recorded, then: {records, holds, edit_pack}, today: {...}, same}`: what the records the encounter was decided under said, beside today's records for the same date of service. No note text. The read is in the access log |
| POST | `/customer-config/drafts` | Admin. `{record: {kind, market?, id?, title?, source, effective_from, effective_to?, content}}`. `kind` is `provider`, `payer` or `convention`. 422 lists every problem with the content |
| PUT | `/customer-config/drafts/{ref}` | Admin. Change a draft; 409 once it is past draft |
| POST | `/customer-config/{ref}/submit-review`, `/approve` | Admin. The caller becomes the reviewer or approver; 409 for the author |
| POST | `/customer-config/{ref}/publish` | Admin. Puts an approved record in force from its start date; the previous version ends the day before |
| POST | `/customer-config/{ref}/revise` | Admin. `{effective_from, content?, source?, title?}`: a new draft version; `effective_from` must be after the current version's |
| POST | `/customer-config/{ref}/retire` | Admin. `{reason, effective_to?}` |

Content by kind: provider (US) `{name, npi, role, taxonomy?, tax_id?, credentials?, specialty?, address?, locations?,
payer_enrolment?}`; provider (IN) `{name, registration_no?, specialty?}`; payer `{name, aliases?, plan_types?}` plus,
for US, `{payer_ids?, edit_pack?, timely_filing_days?}`; convention `{type: never_auto_code, code_prefixes, reason,
queue?}` or `{type: review_when_note_mentions, phrases, reason, queue?}`. Unknown fields are refused.

Effects elsewhere: an encounter view carries `customer_config` (its snapshot) and, when held, `pending.reasons`
names the convention; `waiting_on` shows the "Finalize claim" step. A US claim carries `customer_config`
(`records`, `payer`, `provider`), `filing_limit_source` and any master `issues`. `/interop/code` returns
`payer_record`.

## 10. Outbox

| Method | Path | Contract |
|---|---|---|
| POST | `/encounters/{eid}/send` | Enqueue finalized encounter claim; idempotency key prevents duplicates |
| GET | `/outbox?state=&limit=` | `{counts, messages, signing_configured}` |
| POST | `/outbox/run` | Send due messages now (`admin:tenant`) |
| POST | `/outbox/{mid}/requeue` | Requeue a dead message (`admin:tenant`) |

Signing uses `OUTBOX_SIGNING_SECRET` (HMAC) and target `BILLING_WEBHOOK_URL`; without the secret
nothing is sent. A background worker runs every `OUTBOX_WORKER_SECONDS` when configured.

## 10a. Connections: other systems in and out

Admin pages and endpoints (`admin:tenant`); the page is `/admin/connections`.

| Method | Path | Contract |
|---|---|---|
| GET | `/connections` | `{markets, coming_in, going_out, inside, counts, note}`. Each line: `{id, system, carries, standard, state, detail, address?}` with `state` one of `ready`, `needs_setup`, `sandbox`, `not_built`, worked out from this server's settings and stores. Setting values are never returned |
| GET | `/connections/samples` | Synthetic HL7 v2 and FHIR messages for the workspace's market, to try the readers on |
| GET | `/connections/keys` | `{keys: [{id, name, created, created_by, revoked, revoked_by, last_used, uses, active}], door, file_door, max_in_use, per_minute}`. Never the key or its hash |
| POST | `/connections/keys` | `{name}` (3 to 60 characters). Makes a key for one sending system and returns it once in `key` (`cik_<workspace>_<id>_<secret>`); only its SHA-256 is kept. `409` for a name already in use or when 20 keys are in use |
| POST | `/connections/keys/{id}/revoke` | Stops the key at once. `404` unknown, `409` already revoked |
| GET | `/connections/received?limit=` | `{messages: [{id, key_id, source, received, sha256, bytes, format, document_type, source_ref, status, reason, encounter_id, encounter_status, cases}], keys_in_use, messages_total, messages_last_day, last_received}`. Documents and files together; `cases` lists the cases a file was filed in. No text |

The door for sending systems. On the web service it is `POST /inbound/documents` with `Authorization: Bearer <key>`;
on FastAPI the same path with `x-integration-key`. The body is one FHIR R4, HL7 v2 or C-CDA document as it is
(2 MB limit); `?format=` (`fhir`, `hl7v2`, `ccda`) is optional.

| Status | Body | Meaning |
|---|---|---|
| 200 | `{id, status: "coded", format, document_type, source_ref, date_of_service, setting, payer, unresolved, notes, encounter: {encounter_id, status, codes, em}}` | Read and run through the workspace's coding flow (`autonomous-coding`), as the sending system (`actor` is `system:<key name>`). `encounter.status` says whether it was finalized or waits for a coder |
| 200 | `{id, status: "route_to_person", reason, ...}` | Received, not coded: inpatient or emergency, or no note text. A coder picks it up; do not resend |
| 200 | the first reply plus `duplicate: true` | The same bytes came with the same key before and were accepted, at either address. Nothing is coded twice |
| 401 | `{detail: "missing or invalid integration key"}` | No key, a revoked key, a key of another workspace, or one this server never made. One answer for all |
| 409 | `{detail}` with `Retry-After` | The same bytes are still being worked on |
| 413 / 422 | `{detail}` or `{id, status: "rejected", reason}` | Too large, empty, or not a document this server reads. Sending the same bytes again gets the same answer: a refusal is not stored as the reply, the document is read again. When the body is a file, `reason` points to `/inbound/files` |
| 429 | `{detail}` with `Retry-After` | More than `INBOUND_PER_MINUTE` (default 60) messages a minute from this key |
| 500 / 503 | `{id, status: "failed", reason}` | Recorded as failed; a resend is done again |

`GET /inbound/key` (the API only; the web service has no address that leads to it) answers **204** when the key in `x-integration-key` is one of the workspace's and in use, and the door's one **401** otherwise. The web service asks it before it reads a body sent to `/inbound/documents` or `/inbound/files`. Asking records nothing, does not count the key as used and does not count towards its pace.

The key that sent a message reads back what became of it. `GET /inbound/messages?limit=&before=` lists that key's
messages, newest first: `{messages: [{id, received, bytes, sha256, format, document_type, source_ref, status, reason,
encounter_id}], note}`, with `status` as on arrival. `GET /inbound/messages/{id}` gives one as it stands now: the
same fields, `cases` for a file, `encounter: {encounter_id, status, finalized}` read afresh, and `claim: {icd10: [code],
em, source, finalized_at}` only when the claim is final. `404` for an id this key did not send, whatever the reason;
`401` and `429` as above (reading and sending share the pace). No text of the note is returned. For a message with
`status: "failed"` the `reason` is always "could not be processed when it arrived; send it again"; the error itself is
on the Connections page, for an admin. The first time a key is given a claim's codes, `GET /audit/access` shows it as
`system:<key name>` against that encounter.

The same key sends scans and files to `POST /inbound/files`: the body is one PDF, PNG, JPEG, TIFF, Word or text file
as it is (12 MB limit), and `X-File-Name` (on FastAPI `x-file-name`) carries its name, percent-encoded, optional. A
file is not coded. It goes through the steps of `POST /ingest/document?assemble=true` (section 3) as the sending system and
is filed in its patient's case.

| Status | Body | Meaning |
|---|---|---|
| 200 | `{id, status: "filed", format, document_type, source_ref, file: {sha256, bytes, malware_scan}, pages, cases: [{case_id, pages, matched_by, new, duplicate}], reasons}` | Checked, read and filed. `format` is the kind of file (`pdf`, `docx`, `png`, `jpeg`, `tiff`, `txt`), `source_ref` its name. No text and no patient name |
| 200 | the same with `status: "route_to_person"` | Filed, and a person must check it; `reasons` says why |
| 200 | the first reply plus `duplicate: true` | The same bytes came with the same key before and were accepted, at either address. Nothing is filed twice |
| 401 / 409 / 429 | as above | The pace limit counts documents and files together |
| 413 | `{detail}` | Larger than 12 MB |
| 422 | `{detail}` | Empty body, or a name longer than 200 characters. Not recorded |
| 422 | `{id, status: "rejected", reason, source_ref}` | A check failed (type, name against content, damaged, too many pages, malware scan), the document was erased from the workspace, or the body is an HL7 v2, FHIR or C-CDA message (`reason` points to `/inbound/documents`). Nothing is stored. Read again when sent again |
| 500 / 503 | `{id, status: "failed", reason}` | The server could not read it this time. Recorded as failed; a resend is done again |

Finished claims leave through the outbox (section 10): a person sends one from its page (`POST /encounters/{eid}/send`)
or the end-to-end run does. Claims are not sent by themselves. A program cannot sign in to read anything back; that is
not built.

## 11. Contract gaps and change rules

- No URL version prefix is present (`/encounters`, not `/v1/encounters`). Additive JSON fields are
  preferred; breaking changes should introduce a versioned path or negotiate through OpenAPI.
- Endpoint models are Pydantic v2 and reject invalid payloads with 422; request field limits are
  defined in each router (for example `E2ERun.text` 10-200000 chars, TPA `patient` 1-120 chars).
- Canonical cases are served under `/case` (list, one, lookup by record, link, backfill); US claims, India
  pre-auths, Cases files (`canonical_case_id`) and outbox messages return their case id. Claim exports are not stored
  and are not linked.
- Organisation identity is wired into India desk actors; organisations are not yet managed over HTTP. The rule
  registry (`policies/registry.py`) is not exposed over HTTP.
- Save flow responses and uploads are validated at the API boundary; never bypass FastAPI and write
  store files directly.
