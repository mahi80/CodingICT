# Security and Data Protection

This document is the security and privacy pack for CodingICT: threat model, data-flow inventory,
PHI-safe logging check, retention and deletion, and the backup/restore drill. The machine-readable facts
live in [`ml/codingict/privacy.py`](../ml/codingict/privacy.py); this page explains how to use them.

Run the following from the repository root unless stated otherwise.

## 1. Threat model

`python -m codingict.privacy report` (from `ml/`) prints the threat model, data-flow inventory,
retention schedule and log-scan patterns as JSON.

| ID | Threat | Surface | Mitigation | Status | Evidence |
|---|---|---|---|---|---|
| T01 | Clinical note text or a direct identifier reaches application or job logs | API logs, uvicorn logs, job logs | `logsafe.protect()` around note work, package-level `logsafe.install()` redaction filter, no query string in the request log, an upload's file name sent in a header, `privacy.scan_text`/`audit_logs` checks | Implemented | `ml/codingict/logsafe.py`, `ml/codingict/graph.py`, `ml/tests/test_logsafe.py` |
| T02 | Unauthenticated or unapproved person calls the API or opens the workbench | Web routes, FastAPI endpoints | Auth.js sign-in with admin approval, Next proxy, `BACKEND_TOKEN` between web and API, per-path role permissions and admin guards | Implemented with limits | `web/proxy.ts`, `ml/codingict/users.py`, `ml/codingict/api.py` |
| T03 | One tenant reads another tenant's encounters, users or claims | Database queries and API requests | Tenant derived from the signed-in email header, tenant-scoped rows, PostgreSQL RLS helper in `db.py` | Implemented with limits | `ml/codingict/tenant.py`, `ml/codingict/db.py`; SQLite has no RLS |
| T04 | Malicious or wrongly typed upload is stored or processed | `POST /intake/document`, `POST /ingest/document` | Content sniffing, type allow-list, size cap, EICAR/clamd hook, rejected files stored nowhere, write-once read-only originals | Implemented with limits | `ml/codingict/ingest/secure.py`; clamd hook is optional and reports `not_scanned` when absent |
| T05 | Licensed code data (CPT, SNOMED, RxNorm, NCCI, WHO ICD-10) is committed | Git history and working tree | Licensed directories are gitignored (NCCI, CPT, SNOMED, RxNorm, WHO ICD-10, Medicare coverage tables); only public-domain ICD-10-CM and synthetic demo data are tracked; coverage tests use fictional procedure codes | Implemented | `.gitignore`, `data/reference/README`, `scripts/fetch_ncci.py` |
| T06 | Secrets (client secrets, API keys, signing keys) are committed | Repository and container images | Secrets come from environment or host secret stores; `web/.env*` and `backups/` are gitignored; Render uses `sync: false` | Implemented | `.gitignore`, `render.yaml`, `infra/k8s/base/secret.example.yaml` |
| T07 | PHI leaves the deployment to an external LLM provider | `llm.py`, `ingest/llm_ocr.py` | LLM review and LLM OCR are off by default; offsite OCR needs `CODINGICT_OCR_LLM_ALLOW_OFFSITE=1`; local Ollama option. Text sent to a hosted model has names, IDs, dates, contacts, addresses and ages over 89 replaced first and put back after (`deid.py`); preflight is amber when that is turned off. Pattern-based: not a substitute for a BAA, and scans sent as images are not covered | Implemented with limits | `ml/codingict/llm.py`, `ml/codingict/deid.py`, `ml/codingict/ingest/llm_ocr.py` |
| T07a | A person decides a case or claim above their level, or approves what they themselves passed up | Review queue, India desk | Levels by role checked under the store's lock (`ladder.refusal`, `Claims._may_decide`); passing up needs a second person; a physician's review permission covers only the two ladders' answer and decision routes | Implemented and tested | `ml/codingict/ladder.py`, `ml/codingict/tpa/claims.py`, `api._physician_gate`, `test_review_ladder.py`, `test_tpa_ladder.py` |
| T08 | State is lost on host failure or migration | Artifacts disk and database | `state_backup.sh`/`state_restore.sh` with sha256 manifest, age encryption (`BACKUP_ENCRYPT=required` refuses plaintext), a database export the application's own login can take under row-level security (checked against the database's own row counts) or `pg_dump` for a login that is not bound, confirmation gate; drill script | Implemented with limits | `scripts/state_backup.sh`, `scripts/state_restore.sh`, `ml/codingict/backup.py`, `ml/tests/test_backup.py`; not scheduled and no off-platform store chosen; a table of more than 16 million rows cannot be counted exactly and needs `pg_dump` with an unbound role |
| T09 | PHI is kept longer than retention allows | `originals/`, `jobs/`, `e2e/`, `datasets/` under artifacts | Retention schedule, dry-run plan, confirm-gated purge | Implemented with limits | Runs only when the operator schedules it; see section 4 |
| T10 | Published coding rules or model artifacts are altered without review | Rule files, model directories, audit provenance | Rule registry draft/review/approve/publish lifecycle with immutable published versions, hashes in provenance, optional model artifact signing | Implemented with limits | `ml/codingict/policies/registry.py`, `ml/codingict/models/artifacts.py` |

Limits and open gaps that operators must not overlook:

- **Organisation identity is not yet enforced by the TPA API.** `orgs.py` provides verified
  hospitals/TPAs/insurers, memberships and hashed service accounts, but switching the TPA hospital actor
  from free text (`hospital:<name>`) to organisation identity is an owner-A wiring item.
- **Canonical case links are not yet wired across all surfaces.** `case_schema.py` defines typed case
  context and links for intake, encounter, e2e, TPA claim, claim export and outbox; owner-A still wires
  the actual stores.
- **SQLite has no row-level security.** It relies on per-tenant roots and application scoping;
  PostgreSQL RLS is only effective when enabled on the created tables. On PostgreSQL it is forced on the encounter
  tables and, since 18 Dec 2026, on QA audits, intake cases, TPA alert records, the billing outbox and US claims,
  and, later the same day, on India TPA claims, their events and their outbox. No claims store is left on a SQLite file
  when PostgreSQL is configured. Since 19 Dec 2026 it is also forced on the case registry (`canonical_cases`,
  `case_links`, `case_events`) and the document readings (`extractions`, `extraction_events`), on the `tenant` column
  those tables already had; each of these stores names its own tenant on every connection it uses, so it reads and
  writes its own rows whatever the request around it says (`ml/tests/test_tenant_column_rls.py`). Tables that were
  already there were secured in place, rows untouched.
- **The flow checkpoint tables** (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`: the saved state of every
  paused note, its text included) are under the tenant policy since 19 Dec 2026. LangGraph owns these tables and
  takes its connections itself, so two things were needed: the saver is lent connections that name the workspace's
  tenant, and the tables got a `tenant_id` that fills itself from that name. Rows saved before took the tenant
  their thread id names (`<tenant>:<encounter id>`, or the bare id in the shared workspace). Until then a saver
  asked for another tenant's thread id would have returned it; only the naming kept tenants apart
  (`ml/tests/test_checkpoint_rls.py`).
- **Not under row-level security on PostgreSQL, on purpose:** `users` and the organisation and membership
  registers, which are read at sign-in before a tenant is known, and `checkpoint_migrations`, which holds LangGraph's
  schema version and no tenant's data. The Preflight report's "Tenant isolation" line lists them, and turns red if
  any other table is found outside the policy.
- **Securing a table is one transaction** (since 18 Dec 2026). Before, every process start dropped and re-created
  each tenant policy as separate statements; for the instant between them PostgreSQL showed other sessions an empty
  table and refused their writes. That failed closed, never open: no tenant could see another's rows. A table that
  already has this version of the policy is now left alone, and the assurance log's setup command is one
  transaction too, so it can be run again on a live system.
- **No built-in encryption at rest.** Disk, PostgreSQL volume and backup encryption are the host or
  managed-service responsibility.
- **No scheduled purge daemon.** The retention sweep is a command an operator schedules.
- **External services are operator decisions.** SMTP, OpenRouter, Google/Microsoft sign-in and any
  billing webhook require contracts/BAAs appropriate to the data before real PHI is used.

## 2. Data-flow inventory

| ID | Flow | From → To | PHI | Storage touched | Main controls |
|---|---|---|---|---|---|
| F01 | Browser to web tier | Browser → Next.js | No | Session cookie | Auth.js session, approval check in `proxy.ts` |
| F02 | Web tier to API | Next.js proxy → FastAPI | Yes | None | `BACKEND_TOKEN`, `x-user-email`, tenant header, role permissions |
| F03 | Document upload | Browser → `/intake/*`, `/ingest/document` | Yes | `artifacts/originals/<aa>/<sha256>` (read-only), `artifacts/cases.sqlite` | Size/type checks, malware-scan hook, write-once originals |
| F04 | Encounter coding and review | API `Workspace` → LangGraph/model runtime | Yes | Encounters/events tables and checkpoints (PostgreSQL or `workflow.sqlite`), `feedback.jsonl`, audit log | `logsafe` redaction, append-only audit events, role checks |
| F05 | TPA claim handling | API TPA endpoints → claim store | Yes | `tpa_claims`, `tpa_events`, `tpa_outbox`, `tpa_alerts_sent` (PostgreSQL) or `artifacts/tpa.sqlite`, `artifacts/alerts.sqlite` | API auth and roles; organisation-identity wiring is open (owner A) |
| F06 | Claim export and outbox | API outbox → billing endpoint/export caller | Yes | `artifacts/outbox.sqlite` | HMAC request signing with `OUTBOX_SIGNING_SECRET`, dry-run output by default |
| F07 | Optional external LLM | API/ingest OCR → configured provider | Yes | Provider-side retention per contract | Off by default; explicit provider and offsite opt-in; local Ollama option |
| F08 | Email alerts | TPA alerts → SMTP server | Yes | Mailboxes | `SMTP_*`/`ALERT_*` configuration; sent once; operator SMTP account choice |
| F09 | State backup | Artifacts disk and PostgreSQL → backup directory | Yes | `backups/` (gitignored) | `SHA256SUMS`, confirmation gate for DB restore; backups are unencrypted |
| F10 | Sign-in identity provider | Browser → Google/Microsoft Entra | No | Identity provider | OAuth/OIDC via Auth.js; Microsoft domain auto-approval disabled |
| F11 | Documents from another system | Hospital system, EHR or interface engine → web `/inbound/documents` → API | Yes | The note with its encounter (as F04); `integration_keys`, `inbound_messages` (PostgreSQL) or `artifacts/integrations.sqlite`: key hashes and, per message, size, SHA-256, format and outcome, never the text | A key per sending system (below) |
| F12 | Scans and files from another system | Hospital system or document store → web `/inbound/files` → API | Yes | The file, its reading and its case, as an upload on the Cases page (F03); `inbound_messages` holds, per file, size, SHA-256, kind, the file's name, the cases it went to and the outcome, never the text | The same key (below); the intake checks of F03; 12 MB limit |

## 3. PHI-safe logging check

Protection in the application:

- Importing `codingict` calls `logsafe.install()`, which wraps the log-record factory and adds a
  redacting filter to the root logger and its handlers.
- `graph.py` runs note processing inside `logsafe.protect(note_text)`, so any protected note text,
  line or clause that appears in a log message, format argument or extra field is replaced with
  `[REDACTED]`.
- Audit events intentionally store metadata (encounter, actor, versions, latency, lengths) without the
  note text.
- The API's request log (`uvicorn.access`) keeps to the path. What follows the `?` in an address is replaced with
  `?...` before the line is written (`logsafe.drop_query`), so a search word or a file name sent in an address does
  not reach the log. Until 19 Dec 2026 the full address was logged, and the pages that upload a file put its name
  there (`?filename=`): a name such as a patient's, when the file was called by it, went into the request log of the
  API and into the address the web service was asked for.
- An upload now names its file in the `X-File-Name` header, percent-encoded, on the Cases, Run, Workbench and Bill
  pages alike; the web service passes that one header on. `?filename=` is still read for callers that send it. The
  hosting platform's own record of addresses asked of the web service is outside the application; with the name in a
  header there is nothing of it in the address for that record to keep. Tests: `test_logsafe.py` (a real server and
  the line it writes), `test_assemble.py`, and `scripts/smoke_uploads.py` on the built app.

Checking existing logs (for example `artifacts/jobs/*.log` or collected service logs):

```bash
cd ml
# 1. Review the configured patterns and security facts as JSON
python -m codingict.privacy report

# 2. Scan log files or directories; option --protected-file takes text that must never appear
python -m codingict.privacy scan-logs ../artifacts/jobs --protected-file /path/to/note.txt
```

`scan-logs` exits 0 when clean and 1 when it finds direct identifiers (ABHA, Aadhaar, SSN, PAN,
email, phone patterns) or protected note text. Findings report only file, line, column and kind; the
matched value is not echoed. `privacy.audit_logs()` and `privacy.scan_text()` expose the same check in
Python, and `privacy.logsafe_self_check(note)` confirms the redactor removes a protected note before it
reaches output. Tests: `ml/tests/test_logsafe.py` and `ml/tests/test_privacy.py`.

The scanner is a guardrail, not a guarantee: it detects known identifier formats and caller-supplied
note text, not arbitrary rephrased PHI. Review logs before sharing them and never attach raw logs to
tickets without checking them first.

## 4. Retention and deletion

Managed retention defaults (`DEFAULT_RETENTION_DAYS` in `privacy.py`):

| Category | Directory under artifacts | Default | Contents |
|---|---|---|---|
| `originals` | `originals/` | 365 days | Write-once upload originals `originals/<aa>/<sha256>` |
| `jobs` | `jobs/` | 30 days | Training/RL job metadata, logs, exit codes |
| `e2e` | `e2e/` | 30 days | End-to-end run context files |
| `datasets` | `datasets/` | 180 days | Uploaded training datasets and summaries |

Preview and purge expired managed files:

```bash
cd ml
# Dry run: lists expired files and bytes, deletes nothing
python -m codingict.privacy purge ../artifacts

# Delete only one category, or all expired managed files
python -m codingict.privacy purge ../artifacts --category jobs --confirm
python -m codingict.privacy purge ../artifacts --confirm
```

`purge_expired()` only walks the four managed directories, skips symlinks and never follows links out
of the category root. Other state is deliberately not auto-purged: encounters/audit/checkpoints and
sign-in/organisation stores (PostgreSQL or SQLite files), intake cases, TPA claims, alert records and the
billing outbox (PostgreSQL tables, or `cases.sqlite`, `tpa.sqlite`, `alerts.sqlite`, `outbox.sqlite`), `feedback.jsonl`, `flows/`, models, policies and rules. Those stay until an operator
deletes them under the client's retention agreement or a backup expires.

Deletion runbook for a specific upload or data-subject request:

1. Remove the write-once original with `privacy.delete_original(artifacts_root, sha256)` (validates the
   hash path; returns `False` if already gone).
2. Remove the corresponding rows or files from each store that holds the case (for example
   `cases.sqlite` and encounter/TPA/outbox stores) and record the deletion in the operator log. There
   is no single cross-store deletion API yet.
3. Expire or rotate backups that contain the deleted data according to the backup retention policy;
   backups are snapshots and are not rewritten in place.
4. Run `python -m codingict.privacy scan-logs` on affected job logs before sharing or archiving them.

## 5. Backup and restore drill

Scripts: `scripts/state_backup.sh` (tar of artifacts excluding models unless `INCLUDE_MODELS=1`, the
database when `DATABASE_URL` is set, `SHA256SUMS`) and `scripts/state_restore.sh` (checks checksums before
decrypting or extracting, restores artifacts, requires `CONFIRM=yes` for the database).
Backups contain emails and clinical text; keep them private and gitignored under `backups/`. Every file is written
for its owner only, and with `BACKUP_AGE_RECIPIENT` set each is encrypted with age.

**The database under row-level security** (since 19 Dec 2026). Forced row-level security hides every tenant's rows
from the application's own login, so `pg_dump` refuses to run with it, and a managed database often gives no other
login. `ml/codingict/backup.py` is the backup that login can take: it reads every tenant inside one snapshot, and
for each tenant table compares the rows it wrote with the database's own count (`ANALYZE`, which row-level security
does not bind), so a tenant it did not know about makes the backup fail instead of going missing. Restore is one
transaction that puts row-level security back on and checks the tables and each tenant's rows before it commits.
The script uses it when the login is bound and keeps `pg_dump` for a login that is not. A table too large for
`ANALYZE` to read whole (about 230 MB) is counted by a `VACUUM` that skips no page. What it cannot show (tables of
more than 16 million rows, tables changing during the backup, tables owned by another role) it reports as not
checked and refuses to keep unless told to; the runbook (section 5) lists these limits.

- The export holds every tenant's rows together. It is as sensitive as the database itself and more so than any one
  tenant's data: treat the archive and its key accordingly.
- The tenant-by-tenant export is written in the clear to a private temporary folder before it is packed and
  encrypted, then removed. Point `TMPDIR` at encrypted or memory-backed storage where that matters.
- A backup is run when it is restored and decides every row of the restored database. The restore checks every file
  against the manifest, sends one statement at a time and compares the result with the manifest: that catches damage
  and accidents. It does not make a backup from an untrusted source safe to restore.
- Tested by `ml/tests/test_backup.py` (27 tests, 26 of them on PostgreSQL): the rows are the ones a superuser reads;
  a tenant nobody named stops the backup; a claim arriving mid-backup is in none of its tables; dates and numbers
  read back exactly even when the login is set to print them differently; a changed file or manifest is refused
  before the database is touched; a failed restore changes nothing; the tables it makes are the ones `pg_dump`
  describes; a database holding the same 27 tables as the hosted one comes back row for row, and the application
  carries on from it, paused notes included. Each of 33 safety checks in the module was removed in turn, and a test
  failed every time.
- The tests run on PostgreSQL 16 (`ml-postgres`) and on PostgreSQL 18 (`ml-postgres-18`), the version the hosted
  database runs. One test pins how a schema is described, so that both versions describe it in the same words and a
  backup taken on one restores on the other.
- On the hosted database (PostgreSQL 18.7) a backup was taken and checked on 19 Dec 2026: 27 tables, 8,360 rows,
  30 MB, every tenant table checked against the database's own count. It was removed afterwards. It was repeated the
  same day after the checkpoint tables came under row-level security (25 tables then bind the login): the same 27
  tables and 8,360 rows, none under `unassigned`. No restore has been run on the hosted database.

Rehearsal:

```bash
# Exercises backup, tamper rejection, artifact restore, model exclusion and restore-with-models
# in a temporary directory. It never touches the real artifacts directory or database.
bash scripts/backup_restore_drill.sh

# Optional PostgreSQL leg, against a throwaway target database only:
DRILL_DATABASE_URL=postgresql://.../source \
DRILL_RESTORE_DATABASE_URL=postgresql://.../throwaway_target \
bash scripts/backup_restore_drill.sh
```

Result of the drill run on 2026-12-19 (local, PostgreSQL 16, with the database leg):

```
1/7 backup without models
2/7 tampered backup is rejected
3/7 restore without models
4/7 backup and restore including models
5/7 encrypted backup leaves no plaintext and restores with the key
6/7 wrong key or no key is refused and writes nothing
7/7 database dump and restore
   database exported tenant by tenant (database.tgz) and restored into DRILL_RESTORE_DATABASE_URL
Backup/restore drill passed
```

The source was a schema made by the application itself (the showcase, a few coded notes, and claims of a second
tenant: 23 tables, 563 rows), read with the application's own login. The drill's artifacts folder names no tenant,
so the second one was found from the database (the email domain of a user). The target was a separate, empty
database. Afterwards both were read with a superuser login and compared: every row of every table and the sequence
value were identical, and `pg_dump --schema-only` printed the same 351 lines for both. In the restored copy
row-level security was forced on the same 15 tables, and the application's login saw no claims until it named a
tenant, then that tenant's two.

What this drill does not show: it ran on a development machine with synthetic data, not on the production host or
its database, and it measured no restore time. The recovery targets in
[`policies/business-continuity.md`](policies/business-continuity.md) have not been tested against a real outage, and
backups are not yet scheduled or stored off the platform. After any restore, start the API and run
the smoke test in [`BASELINE_AUDIT.md`](BASELINE_AUDIT.md#live-smoke-test).

## Production identity guard

Production means `CODINGICT_ENV=production` or any Render service (Render sets `RENDER`). In production the API
refuses to start without `BACKEND_TOKEN`, and both the API and the web app refuse to start with `AUTH_DISABLED=1`.
The API compares the backend token in constant time. To rotate it, set the new value as `BACKEND_TOKEN_NEXT` on the
API, switch the web service's `BACKEND_TOKEN` to the new value, then move the new value into the API's
`BACKEND_TOKEN` and clear `BACKEND_TOKEN_NEXT`. Code: `ml/codingict/identity_guard.py`, `web/auth.ts`.

## Keys of sending systems

Another system (a hospital's interface engine, an EHR) has no person to sign in. It posts documents to
`POST /inbound/documents` and scans and files to `POST /inbound/files`, with a key an admin made for it on the
Connections page. Code: `ml/codingict/integrations.py`, `ml/codingict/inbound_api.py`,
`web/app/inbound/documents/route.ts`, `web/app/inbound/files/route.ts`; tests: `ml/tests/test_inbound_door.py`,
`ml/tests/test_inbound_files.py`.

- **The key is shown once.** It is `cik_<workspace>_<id>_<secret>`, the secret being 192 random bits. Only its SHA-256
  is stored, so it cannot be read back from the server, the database or a backup. A lost key is revoked and replaced.
- **It opens the door and nothing else.** The API lets `/inbound/*` past the role check only to run its own key
  check; with a key and no signed-in person, every other path answers 403, the people's upload path included. A key
  cannot approve or change anything, and the only thing it can read is what became of the messages it sent itself
  (below).
- **It belongs to one workspace.** The key names its workspace, and that name is believed only if the workspace holds
  the key. A name that only appears in a key never creates a workspace.
- **One answer for every bad key.** Missing, malformed, unknown, revoked or another workspace's: `401`, the same body,
  after a comparison that takes the same time whether or not the id exists.
- **The web route passes on only the document.** It takes the bearer key and the body (2 MB limit for a document,
  12 MB for a file, enforced while reading) and sends them to the API with the shared backend token. For a file it
  also passes the name the sender gave. No cookie, user header or other header of the caller goes through, so the
  route cannot be used to act as a person.
- **A file gets the checks an upload gets.** The type is taken from the content, and a name that disagrees with it is
  refused; so are a damaged file, one over 30 pages and one the malware scan flags. Nothing is stored for a refused
  file. Without a scanner the reply says the file was not scanned. The name is cut to its last part, cleaned of
  control characters and limited to 200 characters; it is shown and recorded, never used as a path. A document that
  was erased from the workspace is refused, so a system that sends its files again cannot bring one back. The reply
  carries no text from the file and no patient name (`test_inbound_files.py`; each of 38 safeguards was removed in
  turn and a test failed every time).
- **A Word file is not opened when it unpacks to more than 48 MB, or when its text alone is larger than 12 MB.** A
  `.docx` is a zip archive: a few hundred kilobytes can declare gigabytes, and opening it reads them all into memory.
  Measured on synthetic files: a 0.4 MB archive unpacked to a 100 MB body and reading it peaked at 305 MB of memory;
  a 1.5 MB archive (a 400 MB body) peaked at 1.1 GB. The check goes by the sizes the archive declares, which is all
  the reader will unpack, and it applies to a person's upload as well as a system's. The limit on the text is the
  one a plain text file has.
- **Only a few files are read at the same time, and reading one does not stop the server.** Reading a scan is the
  heaviest thing the API does. A file is read on a worker thread, and at most `CODINGICT_READERS` of them at once
  (two by default), people's uploads and other systems' files counted together; the rest wait. Before 20 Dec 2026 a
  person's upload was read on the server's event loop, so the API answered nothing else for as long as the reading
  took, and nothing bounded how many files from other systems were read at once. The same file arriving twice at
  the same moment, from anyone, is read one after the other and filed once (`test_upload_concurrency.py`; each of
  13 safeguards was removed in turn and a test failed every time). Not bounded: how many files wait their turn,
  each held in memory (12 MB at most; a system's key sends 60 a minute at most).
- **Nothing of a request's body is read before the caller is known.** The web service's gate checks sign-in for
  pages. Whenever it runs, the framework first takes the request's body into memory and waits for it to end, so
  until 20 Dec 2026 a caller with no sign-in and no key could have the service hold 12 to 16 MB for every request
  it kept open (ten such requests added 122 to 162 MB on the built app). The gate now runs for pages and sign-in
  only, where 64 KB of a body is kept. The addresses that take uploads are outside it and decide first: `/api`
  refuses a caller with no approved session, and `/inbound` asks the API whether it knows the key, because a
  key's shape is public and must not be enough to have a 12 MB file read. Only then is the body read, up to the
  route's limit. Measured after: the refusal arrives while the body is still unsent, and memory rises by 34 to
  51 MB whatever is sent and levels off (400 such requests took one process from 134 to 207 MB). Not covered: a caller that opens very many connections and sends slowly
  on each; that is for the host's front end.
- **A key reads back only what it sent.** `GET /inbound/messages` answers from the rows of that key; an id of
  another key's message answers 404, the same as an id that never existed. The answer has the status, the
  encounter's present status and, once final, the claim's codes: never the note, the reviewer's words or a patient
  detail. So a key that leaks shows the codes of the documents that system sent, and no one else's; revoking it
  stops reading at once (`test_inbound_door.py`). Giving a system an encounter's final codes is written to the
  workspace's read-access log as `system:<its name>`, against the encounter, beside the people who read it: once
  for each message and claim, and once more after a restart, so that a system which keeps asking does not fill the
  log. A read that carries no codes is not written. Why a message failed is kept for the admin (it can name an
  error of this server); the system is told only to send it again.
- **A claim's check before sending can show a few words of the note, and that is recorded.** When the note says a
  service was done and the claim bills the visit only, the report shows the start of that sentence, 80 characters
  at most (`rcm/prebill.py`). Any answer that carries such a quote, a change to the claim included, is written to
  the read-access log as a read of the encounter by that person, so the question "who saw words of this note" is
  answered by the encounter's entries alone. The claim's `Submitted` event keeps the ids of the findings that were
  open, never the words (`test_prebill.py`). The check itself reads the note with fixed patterns: nothing in a
  note can change what it reports, and no model is asked.
- **The MLLP relay runs in the hospital's network, not here** (`scripts/integration/mllp_relay.py`). It holds the
  hospital's key, so whatever reaches it is sent on as that hospital: it listens on its own machine only unless the
  machines that may send are named, takes at most 8 connections and 2 MB a message, keeps no message on disk and
  logs none (one line a message: time, sender's address, control id, size, answer; the server's reason for a refusal
  goes to the sender, not to the log). It sends the key over HTTPS only and does not follow a redirect. The MLLP
  side has no password and no encryption, as MLLP has none; TLS there is not built. An acknowledgement of `AA` for a
  note the server did not code says `not coded` in words (`test_mllp_relay.py`).
- **A file is filed, not coded.** It lands in its patient's case with the sending system's name on it, where a person
  sees it. Anything uncertain is flagged for a person, as for an upload.
- **Limits.** 60 messages a minute per key (`INBOUND_PER_MINUTE`), documents and files together; 20 keys in use per
  workspace. The same bytes with the same key are coded or filed once, at whichever address they arrive; a resend
  gets the first reply. A refusal is not kept as the reply: what was refused is read again when it is sent again.
- **What is kept.** Per message: key, time, size, SHA-256, format, the sender's own identifier (a message's control
  id, a file's name), the cases a file went to and the outcome. The note text is stored with its encounter and a file
  with its case, like any other note or upload, not in this log. A file's name can carry a patient's name or number,
  so this log is patient data. Making and revoking a key records who did it and when.
- **What it does not do.** It does not prove a message is unaltered beyond TLS, and it does not restrict by network
  address. A caller whose key is only shaped like one can still make the web service read up to 12 MB before the API
  refuses it. The shared `BACKEND_TOKEN` must never be given to another system: it lets the holder act as any user.

No key exists until an admin makes one, so the door refuses everything on a server where nobody has.

## Tenants from verified membership

With `MULTI_TENANT=1` the tenant used to be the email domain, so everyone at a shared mail provider would share a
tenant and anyone with a company address joined that company's tenant without approval. Set
`TENANT_SOURCE=membership` to take the tenant from the platform directory instead (`ml/codingict/memberships.py`,
endpoints under `/platform/`, platform admins only):

1. A platform admin registers the client organisation; it starts unverified.
2. A different platform admin verifies it and records how (contract, call, document).
3. A platform admin assigns each person by exact email. One active tenant per person.
4. Anyone not assigned to a verified tenant is refused with 403. Suspending a tenant cuts everyone in it off.

Every change is an event (`GET /platform/tenants/events`). To migrate, `GET /platform/tenants/migration-plan` lists who
sits where under the domain rule today and flags shared mail providers for a decision. Register and assign those
tenants, then switch `TENANT_SOURCE` to `membership`. The tenant ids can stay the same, so each tenant's existing
folder and data carry over. The domain rule stays the default until that switch.

## Document readings: corrections, retention and erasure

Every uploaded document's reading is stored as version 1 and never changed (`ml/codingict/ingest/extractions.py`).
A correction creates the next version and records the field, the value before and after, the reason and the
reviewer. `POST /ingest/extractions/{sha256}/erase` (tenant admins, `confirm=true`, a reason) erases the content in every
version and deletes the stored original; a tombstone keeps hashes, versions, who corrected which fields, and who erased
it and why. `POST /ingest/extractions/sweep` erases readings older than `CODINGICT_EXTRACTION_RETENTION_DAYS`; with
the variable unset nothing is erased. Run the sweep on a schedule once a retention period is agreed. Erasure does not
reach backups; they age out on the backup retention schedule.

A document whose content was erased is not taken in again. An upload of the same bytes is refused with 409 before
anything is stored or read (`ingest_api.refuse_erased`), on the Cases page and the Run page alike, in that workspace
only. Until 19 Dec 2026 such an upload put the original back on disk while its reading still said "erased": the
erasure was undone, and the sweep, which goes by readings not yet erased, never removed the copy
(`test_an_erased_document_is_not_stored_or_read_again`). The rule does not ask why the document was erased, so one
that the retention sweep removed is refused too. Whether such a document may come back when it arrives again is an
open decision (`docs/TODO.md`, the owner's list). The entry for the document in its case (file name, and the patient
details read from it) is not removed by erasing the document.

## Packages the services are built from

Every CI run (`dependency-audit` in `.github/workflows/ci.yml`) fails when a package of the API or the web app has a
known vulnerability (`pip-audit`; `npm audit` at high and critical). An accepted exception is a line in
`security/audit-exceptions.txt` with a reason and a review date. The same job writes a CycloneDX list of each
service's packages and keeps it with the run for 90 days, as the artifact `sbom-<commit>`: `sbom-api.cdx.json` and
`sbom-web.cdx.json`.

Limits, stated plainly: the Python list is of the CI environment (what the image installs, plus the test and audit
tools), not read out of the deployed image. The host builds the images; they are not signed.
