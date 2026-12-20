# Operations Runbook

Operational procedures for running, deploying, checking, backing up and recovering CodingICT. For the
storage map and baseline commands see [`BASELINE_AUDIT.md`](BASELINE_AUDIT.md); storage and security
details are in [`TARGET_ARCHITECTURE.md`](TARGET_ARCHITECTURE.md) and
[`SECURITY_AND_DATA_PROTECTION.md`](SECURITY_AND_DATA_PROTECTION.md).

## 1. Local development and verification

Prerequisites: Python 3.11+ (tested on 3.14.3), Node 22+ (tested on 24.13.0), optional Tesseract +
Poppler for OCR, optional PostgreSQL for DB mode.

```bash
# Backend
python -m venv .venv && . .venv/bin/activate
pip install -e "ml[dev]"
cd ml && uvicorn codingict.api:app --port 8000

# Frontend (separate terminal)
cd web && cp .env.example .env.local    # set AUTH_DISABLED=1 for local development
npm install && npm run dev              # http://localhost:3000
```

Without `BACKEND_TOKEN` the API runs in local development mode: auth and role checks are skipped and
CORS is open. Never deploy in that mode.

Checks to run before every push:

```bash
cd ml && JOBLIB_MULTIPROCESSING=0 python -m pytest -q
cd web && npm run typecheck && npm run build
```

On Windows, `JOBLIB_MULTIPROCESSING=0` avoids loky worker failures; the two OCR fixture tests in
`ml/tests/test_ingest_llm.py` fail only because their test font path is Linux-specific (see baseline
audit).

### Local browser smoke test

```bash
# Terminal 1: API (use a temporary artifacts copy if you do not want to touch working state)
cd ml && CODINGICT_ARTIFACTS=/path/to/artifacts uvicorn codingict.api:app --port 8010

# Terminal 2: signed-out web server
cd web && AUTH_SECRET=local AUTH_TRUST_HOST=true CODINGICT_API_URL=http://127.0.0.1:8010 \
  npx next start -p 3100

# Terminal 3: app server with auth disabled for smoke
cd web && AUTH_DISABLED=1 AUTH_SECRET=local AUTH_TRUST_HOST=true CODINGICT_API_URL=http://127.0.0.1:8010 \
  npx next start -p 3101

# Terminal 4: Playwright Chromium
python scripts/smoke_web.py --signed-out-url http://127.0.0.1:3100 \
  --app-url http://127.0.0.1:3101 --out /tmp/smoke-shots

# The same terminal: large uploads arrive whole or are refused (standard library only)
python scripts/smoke_uploads.py --app-url http://127.0.0.1:3101
```

`smoke_web.py` needs `playwright` and a Chromium browser. It checks the landing video and signed-out
redirects, the workbench run and the flow builder test run. On a hosted deployment with real sign-in,
run the same three flows manually while signed in; the script's auth-disabled second server is a
local/rehearsal tool only.

`smoke_uploads.py` sends files just over each size limit through the built web app, with and without a
declared length, and checks that each one reaches the API whole or is refused. It also announces a large body
with no sign-in, with no key and with a key the server does not know, sends only the start of it, and checks
that the refusal comes before the rest. It exists because, for an address behind the gate, Next.js takes the
body into memory before any route code runs and passes on only its first part as if that were all of it
(`web/lib/body.ts`), which only the built app shows.

`docker compose up` starts API, PostgreSQL 16 and web together when `AUTH_SECRET` and desired
sign-in/backend env vars are exported (or in a `.env`); compose defaults are for local use only.

## 2. Production configuration checklist

Set these through the hosting secret store/environment, never in git:

- **Required auth boundary:** `BACKEND_TOKEN` (generated/shared by web and API), `AUTH_SECRET`,
  `AUTH_URL` (public https URL, used for Auth.js callbacks), `AUTH_TRUST_HOST=true`, and at least one
  identity provider (`AUTH_GOOGLE_ID`/`AUTH_GOOGLE_SECRET` and/or
  `AUTH_MICROSOFT_ENTRA_ID_ID`/`AUTH_MICROSOFT_ENTRA_ID_SECRET`).
- **Access bootstrap:** `ADMIN_EMAILS`, optional `APPROVED_EMAILS`, optional `APPROVED_DOMAINS`
  (leave domains empty unless Google-verified domain auto-approval is intended), optional
  `ADMINS_CAN_CODE=0` for strict separation of duties, optional `USER_ROLES`. Roles can also be set on the
  Access page. The two approval ladders need people in the roles `supervisor` (team lead) and `physician`
  (doctor); without them a case or claim passed up waits there, and nobody is told (no alert channel yet).
- **Storage:** `CODINGICT_ARTIFACTS` (disk/volume mount), `DATABASE_URL` (prefer PostgreSQL in
  production; unset uses SQLite files on the artifacts disk), `CODINGICT_DB_SCHEMA` (default
  `codingict`), `CODINGICT_DB_POOL` (default 4). Ensure the DB role can create/use the schema or
  pre-create it.
- **Model/runtime:** `CODINGICT_MODEL` (default `synthetic-v1`), `CODINGICT_MODEL_SIGNING_KEY` for
  production-signed models, `CODINGICT_MARKET` / tenant market settings.
- **LLM/OCR:** `CODINGICT_LLM_PROVIDER=none` unless a provider with appropriate data terms is agreed;
  `OPENROUTER_API_KEY`/`OPENROUTER_MODEL` or `OLLAMA_BASE_URL`/`OLLAMA_MODEL`; `CODINGICT_OCR_LLM=off`
  unless vision OCR is agreed; `CODINGICT_OCR_LLM_ALLOW_OFFSITE=1` is an explicit PHI-egress switch.
- **Uploads:** `CODINGICT_MALWARE_SCANNER=clamd` and `CLAMD_SOCKET` when a clamd daemon is available;
  otherwise uploads are accepted with `malware_scan: "not_scanned"`. `CODINGICT_READERS` (default 2, from 1 to 8)
  is how many files are read at the same time, people's uploads and other systems' files together; the rest wait
  their turn. Reading a scan is the heaviest thing the API does, so raise it only with memory and processors to
  spare. Since 20 Dec 2026 a file is read on a worker thread: the API answers everything else meanwhile.
- **Outbox/alerts:** `BILLING_WEBHOOK_URL`, `OUTBOX_SIGNING_SECRET`, `OUTBOX_WORKER_SECONDS`;
  `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `ALERT_FROM`, `ALERT_TO`,
  `ALERT_EVERY_SECONDS` (alerts only run when both `SMTP_HOST` and `ALERT_EVERY_SECONDS > 0` are set).
- **Other systems:** `INBOUND_PER_MINUTE` (default 60) limits each sending system's key on
  `POST /inbound/documents` and `POST /inbound/files`, counted together. The keys themselves are made on the
  Connections page, not set here (section 4a). A system's files are read by the same engines as uploads, so the
  OCR settings above apply to them, and `CODINGICT_MALWARE_SCANNER=clamd` scans them too.
- **Long uploads (web service):** `UPLOAD_WAIT_MINUTES` (default 30, 5 to 120): how long the web service waits
  for the API to read an uploaded scan or batch before it gives up.
- **Hosted AI privacy:** `CODINGICT_LLM_DEIDENTIFY` (`on` by default for OpenRouter, `off` for a local
  Ollama): patient details are replaced before the call and restored after. Leave it on.
  `CODINGICT_LLM_DEIDENTIFY_NAMES=patterns` turns off the name finder (spaCy model, about 12 ms a note).
- **Drift monitor:** `CODINGICT_DRIFT_DAYS` (default `7,28`: recent days, baseline days), `CODINGICT_DRIFT_MIN`
  (30). Runs with the assurance worker (`CODINGICT_ASSURANCE_SECONDS`); an alert means look, not stop: a new
  clinic going live moves the specialty mix and is fine. Close the alert on the Alerts page once looked at.
- **Review ladder automation** (all off by default): `CODINGICT_LADDER_TEAM_LEAD_WHEN` (comma list:
  `unsettled_ai_objection`, `hard_finding`, `charge_over:500`, `em:99215|99205`) starts matching cases with a team
  lead; `CODINGICT_LADDER_HOURS` (for example `24`, or `0.5` for half an hour) passes up a coder's case that waited
  that long, from the assurance worker (`CODINGICT_ASSURANCE_SECONDS` must be set). Set `CODINGICT_LADDER_FROM`
  (ISO time) when turning it on, so only cases arriving after it are moved; Showcase cases are never moved.
  Notices go to `ALERT_WEBHOOK_URL` or the alert mail.
- **Medicare coverage policies (LCD/NCD):** download the billing-and-coding article tables from the CMS Medicare
  Coverage Database under its licence terms, then `python scripts/import_mcd_articles.py <folder> <release>
  [--contractor NAME]`; check the columns it reports against CMS's data dictionary. Without tables the pre-bill
  check says medical necessity was not checked. `CODINGICT_COVERAGE_PAYERS=all` applies them beyond Medicare.
- **Optional market/TPA:** `CODINGICT_WHO_ICD10`, `CODINGICT_INDIA_RATES`, `CODINGICT_TPA_LIMITS` (JSON by role, for
  example `{"coder": 100000, "supervisor": 500000}`; a platform admin follows the team lead unless named),
  `CODINGICT_TDS_PCT`, `ELIGIBILITY_URL`, `MULTI_TENANT=1` when serving isolated tenants.

Secrets to rotate on a schedule or after exposure: `BACKEND_TOKEN`, `AUTH_SECRET`,
`OUTBOX_SIGNING_SECRET`, OAuth client secrets, `OPENROUTER_API_KEY`, `SMTP_PASSWORD`,
`CODINGICT_MODEL_SIGNING_KEY`, any database password. Rotating `BACKEND_TOKEN` requires updating both
web and API together. Rotating `OUTBOX_SIGNING_SECRET` must be coordinated with the billing receiver;
unsent messages will be signed with the new secret. Rotating `AUTH_SECRET` invalidates active sessions.

## 3. Deployment

### Render

1. Apply the Blueprint from `render.yaml`; fill `sync: false` values: `DATABASE_URL` (internal URL),
   `ADMIN_EMAILS`, `APPROVED_EMAILS`, `OPENROUTER_API_KEY` (if used), `AUTH_GOOGLE_*`,
   `AUTH_MICROSOFT_ENTRA_ID_*`, SMTP/alert/outbox settings as needed.
2. Set OAuth redirect URIs to `<web-url>/api/auth/callback/google` and
   `<web-url>/api/auth/callback/microsoft-entra-id`.
3. Wait for the API image build (CPU PyTorch, several minutes on first deploy) and check:
   `GET <api>/health`, then the web `/welcome` page and admin sign-in.
4. Keep the API on a single instance and `standard` plan/5 GB disk unless state is moved to shared
   services; the private API has no public URL.

### Azure Container Apps

```bash
cd infra/azure-aca
cp terraform.tfvars.example terraform.tfvars   # fill values, including secrets; do not commit
az login
./deploy.sh
```

The recipe uses PostgreSQL for DB state and an Azure Files share for artifacts; SQLite is avoided on
SMB due to unreliable locking. Add the printed site URL's OAuth callbacks to the identity provider
registrations. Terraform/Kubernetes manifests are syntax-checked only and must be validated on a real
target before relying on them.

### Kubernetes (AKS/EKS)

Build and push both images (`ml/Dockerfile`, `web/Dockerfile`), set image tags in
`infra/k8s/overlays/{aks,eks}/kustomization.yaml`, create the namespace and secret from
`infra/k8s/base/secret.example.yaml` (never commit a real secret), set the ingress host, then
`kubectl apply -k` the overlay. NetworkPolicy keeps the API internal; ensure the artifacts volume is
shared/persistent and `DATABASE_URL` points to managed PostgreSQL.

### Release verification (every deploy)

1. `GET /health` on the API (through the private network) returns `ok: true` and expected model list.
2. `GET /preflight` through the signed-in web app shows expected green/amber lines (LLM/vision/billing
   may be amber when deliberately unconfigured).
3. Sign in as an admin, check `Access approvals` and the review queue.
4. Run the workbench and flow-builder golden path signed in; verify login redirect, pending-user
   handling and role restrictions.
5. Confirm background workers you rely on: outbox worker and alert loop log no repeated errors.
6. `curl -s -o /dev/null -w '%{http_code}' -X POST https://<site>/inbound/documents` answers `401`, and so does
   `.../inbound/files`: the door for other systems is up and shut to a caller without a key.

## 4. Monitoring and routine checks

- **Health:** `GET /health`; demo readiness `GET /preflight`.
- **Logs:** API/uvicorn logs contain metadata, not note text (`logsafe`). A request line shows the path only:
  `"POST /ingest/document?... HTTP/1.1"` means there was a query string and it was not written. Logs from before
  19 Dec 2026 hold whole addresses, among them the names of uploaded files (`?filename=`); treat those logs as
  patient data when a file was named after a patient. Before sharing logs, run
  `cd ml && python -m codingict.privacy scan-logs <paths>`.
- **Upload/job retention:** preview `cd ml && python -m codingict.privacy purge <artifacts>`.
  Schedule `--confirm` sweeps according to the client's retention agreement for `originals/`, `jobs/`,
  `e2e/`, `datasets/`.
- **Disk/volume:** `/app/artifacts` holds uploads, models, jobs and SQLite files when Postgres is not
  used; alert on capacity and back up before upgrades. With PostgreSQL configured, no claims store writes a SQLite
  file there any more; the old files stay where they were, unread, as the last copy from before the move.
- **Stores carried over to PostgreSQL:** with `DATABASE_URL` set, QA audits, intake cases, TPA alert records, the
  billing outbox, US claims and India TPA claims live in PostgreSQL. The first time a workspace starts on a build with this change, each
  store copies the rows of its old file (`qa.sqlite`, `cases.sqlite`, `alerts.sqlite`, `outbox.sqlite`,
  `us_claims.sqlite`) into PostgreSQL in
  one transaction and records it in the `store_adoptions` table (store, time, rows). It never runs twice. The files
  are only read and are left in place; after you have checked the counts you may archive them. If a file cannot be
  read, nothing is copied and the store reports the error instead of starting empty. **Rolling back** to a build
  from before 18 Dec 2026 makes those stores read the old files again, without anything written since.
- **Workers:** outbox (`OUTBOX_WORKER_SECONDS`) and alerts (`ALERT_EVERY_SECONDS`) are daemon threads
  in the API process. If the API restarts, due work resumes on the next tick; check `GET /outbox` and
  `GET /tpa/alerts`.
- **PostgreSQL:** monitor connections against `CODINGICT_DB_POOL`, schema `codingict` size and
  backups. The API creates its tables/schema on use; back up before schema-changing upgrades.
- **Alerts:** set `ALERT_WEBHOOK_URL` (a Slack or Teams incoming webhook works; add `ALERT_WEBHOOK_SECRET` to sign
  requests) and/or `SMTP_HOST`, `ALERT_FROM`, `ALERT_TO`. Open alerts are on the QA audit page and at
  `GET /ops/alerts`. Each has a key: `assurance.demoted.<family>` (restore the family once fixed),
  `integrity.<log>` (an audit or assurance log was altered: treat as a security incident, do not resolve until
  investigated), `outbox.dead` (fix the receiver, requeue the messages), `worker.<name>` (read the API logs).
  Resolve with a note saying what was done; the same alert is raised again if the problem returns.
- **Model/rules:** model promotion only moves `champion.json` after the promotion gate. Published rule
  versions are immutable; create a new version and retire/supersede the old one.

**Tenant isolation in the database.** The Preflight report (`GET /preflight`, shown on the Showcase page) has a
line "Tenant isolation". On PostgreSQL it is green when every table is either under row-level security with the
tenant policy or one of the few shared on purpose (`users`, the organisation and membership registers, and
`checkpoint_migrations`, which are read before a tenant is known or hold no tenant's data). It turns red and names
the tables when any other table is not under the policy: a table added by hand, or the flow checkpoint tables if
securing them failed at start (the API log then has "could not be put under row-level security" with the reason).
On SQLite it is amber: only the workspace's folder keeps tenants apart there.

## 4a. Connecting other systems

`docs/INTEGRATION_GUIDE.md` is what to give the owner of the other system. On this server:

**A system that sends documents or files (hospital system, EHR, interface engine, document store)**

1. Sign in as an admin, open **Connections**, name the system and press **Make a key**. Copy the key at once: it is
   shown one time and only its hash is kept.
2. Give the key to the system's owner over a channel fit for a password, with the addresses shown on the page:
   `https://<site>/inbound/documents` for HL7 v2, FHIR and C-CDA documents, `https://<site>/inbound/files` for scans
   and files (PDF, image, Word, text). One key opens both.
3. Ask them to send a test message. It appears under **Received from your systems** within a few seconds, with what
   the coding flow did, or for a file the case it was filed in. The system's line under **Coming in** turns to
   "Works here" once a key is in use.
4. A key that is lost, or a system that is retired: press **Revoke**. It stops at once. Make a new key if needed;
   there is no way to show an old one again.

Every document a system sends runs through the coding flow named `autonomous-coding`. If that flow has the AI
second-opinion step and the provider is an outside one, each document's note text leaves the server (flow F07).
Check that before giving a key to a system that sends patient data.

A file a system sends is not coded. It is checked, read and filed in its patient's case like an upload, and shows
on the Cases page with the system's name. Without a malware scanner (`CODINGICT_MALWARE_SCANNER`) every reply says
`malware_scan: "not_scanned"`: set one up before taking files from outside. A `503` on files means this server could
not read a scan (no Tesseract or poppler, or reading ran out of time): the system should send the file again once
that is fixed, and it will be read then.

`401` for a system that worked yesterday means its key was revoked or mistyped. `429` means it is sending more than
`INBOUND_PER_MINUTE` messages a minute. `422` on a file names what is wrong with it. The record of arrivals is on the
Connections page and in `GET /connections/received`.

A hospital whose system only speaks HL7 v2 over MLLP runs `scripts/integration/mllp_relay.py` in its own network
(`docs/INTEGRATION_GUIDE.md`, "Sending HL7 v2 over MLLP"). Nothing is set on this server for it: the relay posts to
`/inbound/documents` with the hospital's key, so its messages show under **Received from your systems** like any
other. When the hospital reports `AE` acknowledgements, the relay's own log line says why (key refused, server not
reached, or the status the server answered); `AR` means the message type is not one this server reads.

**A billing system that receives claims**

1. Set `BILLING_WEBHOOK_URL` (https) and `OUTBOX_SIGNING_SECRET` on the API service and restart it. Share the secret
   with the receiver's owner.
2. Try it first against the stand-in: `scripts/integration/receive_claims.py` (the guide has the commands).
3. A coder sends a finished claim from its page (**Send to the billing system**). The outbox worker delivers it;
   `GET /outbox` and the **Going out** column on the Connections page show what was delivered, what waits and what
   was set aside. A message set aside raises an alert; after fixing the receiver, send it again with
   `POST /outbox/{id}/requeue`.

## 5. Backup, restore and drill

(Section 5a, after this one, covers the optional PostgreSQL home for the assurance log.)

**Encrypt every backup that holds real data.** Generate a key pair once, off the server: `age-keygen -o backup-key.txt`
(keep this file offline; it is the only way to read the backups). Set `BACKUP_AGE_RECIPIENT` on the host to the public
key it prints, and `BACKUP_ENCRYPT=required` so a plaintext backup is refused. Restore with
`BACKUP_AGE_IDENTITY=backup-key.txt`. `scripts/backup_restore_drill.sh` checks that the ciphertext holds no plaintext
and that a wrong or missing key restores nothing.

```bash
# Back up artifacts and (when DATABASE_URL is set) the CodingICT schema
ARTIFACTS=/app/artifacts DATABASE_URL=postgresql://... ./scripts/state_backup.sh backups/<stamp>

# Restore onto a new host (stop the API first)
ARTIFACTS=/app/artifacts DATABASE_URL=postgresql://... CONFIRM=yes \
  ./scripts/state_restore.sh backups/<stamp>

# Rehearse in a temp directory (never touches live state)
bash scripts/backup_restore_drill.sh
```

**On PostgreSQL the script saves the database in the way that fits the login in `DATABASE_URL`** (since 19 Dec 2026).
It asks the database which case applies.

| Login | What happens | File |
|---|---|---|
| The application's own (the usual one, and often the only one a managed database gives you) | Row-level security hides every tenant's rows from it, and `pg_dump` stops with "query would be affected by row-level security policy". The rows are read tenant by tenant in one snapshot by `python -m codingict.backup`. Needs Python with psycopg (`PYTHON=...`, default `python3`); needs no PostgreSQL client tools | `database.tgz` |
| One that row-level security does not bind (a superuser, or a role with `BYPASSRLS`) | `pg_dump`, custom format, as before. Use this on a large or busy database | `database.dump` |

A run that fails leaves nothing in the backup folder: every file is written under a `.partial` name and renamed only
when the whole backup has succeeded.

**How the tenant-by-tenant export knows that no tenant was left out.** It reads the tenants it can find: the shared
workspace, the tenant folders under the artifacts directory, tenant ids in tables without row-level security, the
email domains of the people who sign in, and any you name in `BACKUP_TENANTS="a b"`. A tenant none of those name
would be missed without a trace, so it does not trust the list. For every tenant table it compares the rows it wrote
with the database's own count of the table (`ANALYZE`, which row-level security does not bind), taken just before
and just after the rows are read. If a table holds more rows than were read, the backup fails, names the tables, and
saves nothing.

What that check cannot do, so you know when not to rely on it:

- `ANALYZE` gives the count exactly only while it reads the whole table: up to 300 × `default_statistics_target`
  pages, about 230 MB a table with the default setting. A larger table is counted by a `VACUUM` that skips no page
  (and leaves indexes and the TOAST table alone). That is exact too, but it reads the whole table, once before and
  once after the rows are read, so a backup of a large database takes a while. A table with more than 16 million
  rows cannot be counted exactly either way: it is reported as not checked and the backup fails.
  `BACKUP_ALLOW_UNVERIFIED=1` keeps such a backup, and its `manifest.json` says which tables were not checked. On a
  database that size, use `pg_dump` with a role that row-level security does not bind.
- Take it at a quiet moment, or with the API stopped. A table that changes while the backup runs is reported as not
  checked, and the backup fails. Rows added and removed again between the two counts could hide a missing tenant
  that holds exactly as many.
- Only a table's owner may have the database count it. The application's login owns the tables it makes. A table
  made by another role is reported as not checked.
- It carries tables, columns and defaults, sequences, keys and other constraints, indexes, row-level security with
  its policies, and comments on tables, columns and policies. It does not carry ownership or grants (the login that
  restores owns everything; the manifest lists the grants it found). A view, function, trigger or partitioned table
  in the schema stops the backup, which says what it found.

**Inside the API container** there is no `scripts/` folder, no `pg_dump` and no `age`. The module is there:

```bash
python -m codingict.backup dump --out /tmp/db-backup     # a new folder; DATABASE_URL and CODINGICT_ARTIFACTS are already set
python -m codingict.backup check --in /tmp/db-backup     # every file against the manifest, without touching the database
```

On 19 Dec 2026 this was run on the hosted database (PostgreSQL 18.7) from the service's shell: 27 tables, 8,360 rows,
30 MB, every tenant table checked against the database's own count, and `check` found every file as the manifest
describes it. The folder was then removed. It was run again the same day after the checkpoint tables came under
row-level security: the login is then bound on 25 tables, and the backup held the same 27 tables and 8,360 rows,
none of them under `unassigned`. A restore has not been run there, because it replaces the database; the restore is
tested on PostgreSQL 16 and 18 in CI, on a database that holds the same 27 tables.

That folder holds every tenant's rows in the clear, readable by its owner only. Move it off the host over an
encrypted channel, encrypt it where it is kept, and remove it from the host. A copy left on the same disk as the
database protects against a bad change, not against losing the host. `scripts/state_backup.sh`, run from a trusted
machine that can reach the database, gives the encrypted archive in one step.

**Restoring.** Stop the API first. `state_restore.sh` verifies `SHA256SUMS` before it decrypts or writes anything, and
refuses the database step without `CONFIRM=yes`. A `database.tgz` is put back by
`python -m codingict.backup restore --in <folder> --replace` (the script runs it for you): one transaction that
replaces the schema, loads the rows, puts row-level security back on, and before it commits checks that every table
took the rows the backup counts, that the schema it made is the one the backup describes, and that each tenant finds
its own rows. If anything differs, nothing is restored. It waits 60 seconds for tables that are in use, then gives
up and asks you to stop the application. To restore into a schema of another name, run the module yourself with
`--schema <name>`. Each backup folder also holds `restore.sql`, the same restore as a `psql` script for a day the
module cannot be used; it makes the schema new, never writes over one, and checks nothing.

A backup is run when it is restored, and it decides every row of the database it restores. Restore only a backup you
made and kept safe: the checks catch damage and accidents, not a backup forged with care.

`state_backup.sh` excludes model files by default (they ship in the image); set `INCLUDE_MODELS=1` if
you retrained models that are not in the image. Backups contain PHI and emails; `backups/` is
gitignored and every file is written for its owner only. Store backups encrypted and access-controlled, and rotate
them under the retention policy. For the database leg of the drill, point `DRILL_DATABASE_URL` at the source
and `DRILL_RESTORE_DATABASE_URL` at a throwaway database only.

After restoring, start the API and run the smoke checks in section 1 and `/preflight`.

## 5a. The assurance log behind database roles (optional, PostgreSQL)

By default the assurance log and its pause switches are files in the workspace. Any edit shows (the log is
hash-chained), but the application process could write them. On PostgreSQL they can be moved behind database roles
so the application's login can only read them.

You need three roles. The application must **not** be the owner, a superuser, or able to manage roles: if it is,
the check below says so and the separation does not hold.

| Role | Login used where |
|---|---|
| Owner | Only by you, for the setup and for backups (`ASSURANCE_ADMIN_URL`). Never set on the running service |
| Writer | `ASSURANCE_DATABASE_URL` on the API service |
| Reader | The application's existing `DATABASE_URL` |

Steps:

1. As a database administrator, create the writer role with a password you choose:
   `CREATE ROLE codingict_assurance LOGIN PASSWORD '...' NOSUPERUSER NOCREATEDB NOCREATEROLE;`
2. Create the tables, grants and triggers, as the owner. Either let the command do it:
   `ASSURANCE_ADMIN_URL=<owner url> ASSURANCE_DATABASE_URL=<writer url> DATABASE_URL=<app url> python -m codingict.assurance.pg`
   or print the SQL and run it yourself:
   `python -m codingict.assurance.pg --print --writer codingict_assurance --reader <app role>`.
   Running it again is safe: it resets the grants, policies and triggers and keeps the rows.
3. Set `ASSURANCE_DATABASE_URL` on the API service and deploy.
4. Open the QA audit page. It should read "The server confirms the application's login can read it and cannot
   change it". If it lists problems instead, a critical alert `assurance.separation` is raised too; fix what it names.

What happens on the first run: the workspace's file log is carried over with every hash unchanged, followed by one
`adopted_file_log` entry, and the pause switches are carried over. Until that first write, the files still apply, so
no pause is lost. A file log whose chain is already broken is not carried over.

Things to know:

- **Do not switch back by unsetting the variable.** The application would read the old files again, which hold
  nothing written since the move. Pauses made in PostgreSQL would stop applying.
- If the store cannot be read (not set up, wrong reader, database down), all auto-coding pauses until it can: it fails
  closed, and the alert says why.
- Backups: set `ASSURANCE_ADMIN_URL` for `state_backup.sh` and it writes `assurance.tgz` (rows only, as CSV through
  `psql`, so a client newer or older than the server is fine). On a new host run step 2 first, then
  `state_restore.sh` with `ASSURANCE_ADMIN_URL`. The log is restored only into an empty log,
  never over one.
- If the application signs in today as the database's main user, moving it to a limited role is a migration of its
  own: the application must still own its tables, because it switches row-level security on for them at start. Plan
  that with a backup and a quiet period. This runbook does not script it.
- The worker still runs inside the API process, which therefore holds both logins. The database stops the coding
  path's own connection from writing; a separate worker service that alone holds the writer login is not built.

## 6. Deletion and retention requests

- Run retention preview/purge as above for managed upload/job/e2e/dataset files.
- For a specific upload, remove the write-once original with
  `python -c "from codingict import privacy; print(privacy.delete_original(r'<artifacts>', '<sha256>'))"`
  from `ml/`, then remove related rows/files in `cases.sqlite`, encounter/TPA/outbox stores and flow
  backups according to the data agreement. Record the action in the operator log. The record of what other
  systems sent (`inbound_messages`) holds no text, only sizes, hashes, encounter and case ids, and for a file its
  name. A file's name can identify a patient, so include that record when a patient's data must go.
- A document erased with `POST /ingest/extractions/{sha256}/erase`, or by the sweep, is not taken in again: an
  upload of the same file is refused ("This document was erased from this workspace on ..."), and nothing is stored
  or read. There is no way to lift that for one document. If a document must come back after its retention period,
  that is a rule to change (`ingest_api.refuse_erased`), not a row to edit.
- Remember that backups and logs are separate copies: expire rotated backups and scan job logs before
  archiving or sharing.

## 7. Troubleshooting

| Symptom | Likely cause | Action |
|---|---|---|
| API returns 401 `missing or invalid backend token` | `BACKEND_TOKEN` differs between web and API or caller omitted header | Sync env on both services; direct callers send `x-backend-token` |
| API returns 403 `signed-in, approved user required` / role message | User pending, revoked, or role lacks permission | Approve/assign role in `Access approvals`; check `ADMIN_EMAILS`, `USER_ROLES` |
| Web loops to `/pending` or `/welcome` | Sign-in provider callback/`AUTH_URL` wrong, or approval missing | Check OAuth redirect URI, `AUTH_URL`, provider env; approve user |
| API startup/database errors in production | DB URL wrong, missing schema create rights, pool exhausted | Check `DATABASE_URL`, `CODINGICT_DB_SCHEMA`, DB grants, `CODINGICT_DB_POOL` |
| On PostgreSQL, for an instant while another API process starts (every deploy), a request fails with `new row violates row-level security policy` or finds nothing | A build from before 18 Dec 2026: every start dropped and re-created each table's tenant policy as separate statements, and between the two the table has no policy | Deploy a current build. It secures a table in one transaction and leaves an already secured table alone, so a start no longer touches the policies |
| `ModelIntegrityError` / model not signed | Model signed with production key but `CODINGICT_MODEL_SIGNING_KEY` unset, or files altered | Set key or re-seed/resign model artifacts; verify storage |
| On a database that is new (first deploy, a new schema), one of the first requests fails with `duplicate key value violates unique constraint "pg_type_typname_nsp_index"`; or, without a database server, with `database is locked` or `Expecting value: line 1 column 1` | A build from before 20 Dec 2026: two requests that arrived together both built the same store and both created its tables | Send the request again (the tables exist by then), and deploy a current build. Tables that already exist were never affected |
| An alert says a log was altered (`integrity.alerts`, `integrity.audit`, `integrity.assurance`) and nobody edited the file | Either someone did, or it is a build from before 20 Dec 2026: two writes at the same moment (two alerts raised together, say) both chained onto the same entry | Do not edit the file. Look at the entry the message names and the one before it: when both carry the same `prev`, it was this fault. Note that in the incident record. The alert returns at every check while the file is as it is; to start a new chain, move the file aside under a dated name and keep it (the next write starts afresh; for the alert log that forgets which alerts were open, for the assurance log it has every auto-coded claim in the window re-verified) |
| An upload takes long to answer while the rest of the API is quick | More files arrived than `CODINGICT_READERS` allows to be read at once (default 2), so this one waits its turn; or it is the same file as one being read right now, and waits for that one | Nothing to fix. Raise `CODINGICT_READERS` if the host has memory and processors to spare |
| Scans return 503/422 or OCR amber in preflight | Tesseract/Poppler missing or OCR engine config off/not allowed | Install tesseract/poppler in image/host; check `CODINGICT_OCR_LLM*` |
| Outbox messages stay queued | `BILLING_WEBHOOK_URL` or `OUTBOX_SIGNING_SECRET` unset, or receiver error | Configure both; inspect message state; fix receiver and requeue dead message (admin) |
| A US claim file in `GET /rcm/outbox` stays `sending`, then turns `unknown` | The process died while the file was being sent, so nobody knows whether it went out. After 15 minutes the next dispatch or resolve marks it `unknown` | Check with the clearinghouse (or the EHR), then `POST /rcm/outbox/{id}/resolve` with `sent`, `requeue` or `cancelled` and what you checked. It is never resent on its own |
| On the claims page, "Before sending" says nothing about a service the note plainly says was done; or it points at one that was not done at this visit | It is a short list of plain patterns that errs towards silence (`rcm/prebill.py`): it keeps quiet when the claim has a line besides the visit, when no coded encounter is linked, and about any sentence that also names another time, place, year or date; it knows a vaccine, an injection, an ECG, a nebuliser treatment, a wound repair, a splint, ear wax removal and four office tests, and nothing else. It has been tried on synthetic notes only | Nothing to repair: it is a prompt for the person who sends the claim, and it adds no line. Open "What this check does not look at" on the claim to see what was left out for that claim. A wrong prompt is worth keeping as an example: the patterns are in one place and each has a test (`test_prebill.py`) |
| On the claims page, "Before sending" says "The check could not be run on this claim" | The check failed for that claim, most likely because the encounter it was made from could not be read. The claim itself is not affected and can be sent | Look for `the pre-bill check failed for claim` in the API log: it names the claim and the kind of error. Open the encounter from the Cases page to see whether it can still be read |
| No alert emails | `SMTP_HOST` or `ALERT_EVERY_SECONDS` unset; alerts already sent once | Configure SMTP/alert env; check `GET /tpa/alerts` and sent-state store |
| `state_restore.sh` refuses database step | `CONFIRM=yes` not set | Set `CONFIRM=yes` only when restoring over the intended database |
| Backup fails with "rows were left out: `<table>` holds N rows but M were read" | A tenant has rows in the database but was not in the list the export read (no folder under the artifacts directory, say), or rows were added and removed while it ran | Name the tenant in `BACKUP_TENANTS` (or `--tenant`), or run it again at a quiet moment. Nothing was saved |
| Backup fails with "could not show that it holds every tenant's rows ... NOT CHECKED" | A table changed while the backup ran, holds more than 16 million rows, or belongs to another role | Run it again with the API stopped; or use `pg_dump` with a role that row-level security does not bind; or keep it knowingly with `BACKUP_ALLOW_UNVERIFIED=1` (the manifest lists the unchecked tables) |
| Backup fails with "holds things this backup cannot write out again" | A view, function, trigger, partitioned table or similar was added to the schema by hand | Use `pg_dump` with a role that row-level security does not bind |
| Restore fails with "the tables to replace were in use ... stop the application first" | The API (or another session) held a table for more than 60 seconds | Stop the API and run the restore again. Nothing was changed |
| Restore fails with "the schema that was made is not the one the backup describes" | The server describes the schema in other words than the one the backup came from (another major version), or the backup is damaged | Read the differences it lists. If they are wording only, restore by hand with the backup's `restore.sql`. Nothing was changed |
| Local tests fail in OCR LLM tests on Windows | Hardcoded DejaVu font path | Expected baseline environment issue; run on Linux/CI for full green |
| Smoke script fails on video selector | Landing page markup changed | Update selector in `scripts/smoke_web.py` to match current landing video |
| A scan of 10 to 12 MB is refused as damaged ("The PDF is damaged or not a real PDF", "The image could not be opened"), or a long text file is read short | A web build from before 19 Dec 2026: Next.js kept only the first 10 MB of an upload and passed the rest of the request on as if it were whole | Deploy a current web build and upload the file again. `python scripts/smoke_uploads.py --app-url <app>` shows whether a build passes large uploads on whole |
| `scripts/smoke_uploads.py` fails with "must reach the API whole", or an upload is refused as damaged or read short | An address that reads a body was put behind the gate: the matcher in `web/proxy.ts` no longer leaves `/api/` and `/inbound/` out, or a new upload route was added elsewhere. Behind the gate only the first 64 KB of a body is kept | Keep upload routes outside the matcher; `web/lib/body.ts` and `ml/tests/test_web_gate.py` say what must hold |
| `scripts/smoke_uploads.py` fails with "must be refused (401) before its body has arrived" | A route outside the gate reads the body before it has decided who is calling (the session in `web/app/api/[...path]/route.ts`, the key question in the routes under `web/app/inbound`), or the gate runs for that address again | Decide first, read second |

## 8. Rollback

- **Do not roll the API back past 19 Dec 2026 on PostgreSQL without the step below.** Since that day the flow
  checkpoint tables (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`) are under row-level security and carry
  a `tenant_id` that fills itself from the tenant the saver's connection names. A build older than commit `a1b02d8`
  names no tenant there: it would find no paused note and could save none. If you must run such a build, first run
  these three statements for each of the three tables, as the application's database login:
  `ALTER TABLE <table> NO FORCE ROW LEVEL SECURITY; ALTER TABLE <table> DISABLE ROW LEVEL SECURITY;
  ALTER TABLE <table> ALTER COLUMN tenant_id DROP NOT NULL;`
  That takes the database's own separation of saved threads away until a current build starts again; a current
  build puts it back by itself when it starts, and gives the rows saved in between their tenant.
- **Model:** Learning → Releases → "Roll back to the previous release" (or `POST /releases/rollback` with a
  reason; `to` names an earlier release). It refuses if the target's files no longer match the fingerprint recorded
  when it was released, and it records who rolled back and why in `releases.jsonl`. Do not edit `champion.json` by
  hand: that bypasses the ledger. Previous model directories are retained.
- **Rolling the application back past 18 Dec 2026:** a claim held by the hold gate (a convention's queue, or
  `holds`) is paused at a step older builds do not have. Review those claims first. If you cannot, they stay paused
  and can be resumed only after the newer build is restored. Claims paused at a flow's own review step are not
  affected in either direction.
- **Customer setup (providers, payers, conventions):** change records on Admin → Customer setup. A record needs a
  second admin to review and approve it before it can be published; one person cannot do it alone. To undo a
  change, retire the record or publish a new version: never edit `customer_config.json` by hand. Encounters check
  the fingerprint of the records they were decided under, and an edited published record sends their claims to
  review. Claims held by a convention wait in the queue it names, or in `holds`.
- **The `holds` queue:** claims no flow may finalize on its own: a note where no diagnosis code was found, a code
  family paused by Intelligence Assurance, or a convention with no queue of its own. A coder codes or closes each.
- **Intelligence Assurance hold:** when assurance pauses a code family (QA audit page, or `GET /assurance`), its
  claims go to review on every flow, in the `holds` queue when the flow has no review step of its own. Read the findings, fix the cause, have the family re-audited, then restore it on the QA audit
  page with a reason. Never edit `assurance/controls.json` or `assurance/log.jsonl` by hand: the log is hash-chained
  and `/assurance` returns 409 if it was altered. (With section 5a switched on they are PostgreSQL rows instead, and
  the database refuses the edit.) Background checks run every `CODINGICT_ASSURANCE_SECONDS`.
- **Model promotion:** with `CODINGICT_PROMOTION=approval` (default) a model that passes the offline gate is only
  nominated. An admin runs the shadow comparison (`CODINGICT_SHADOW_MIN` verified encounters recorded after the
  candidate was trained, default 20); a different admin approves. The shadow loads a second model in memory: on a
  2 GB instance, run it when traffic is low.
- **Rules:** published rule versions cannot be edited. Publish a new corrected version with an earlier
  effective date or retire the bad version according to the security and policy procedures; do not edit
  the registry file by hand.
- **Application:** redeploy the previous image tag; if a change altered persisted state, restore from a
  backup taken before the upgrade using `state_restore.sh` after stopping the API.
- **Secrets:** rotate according to section 2; coordinate `BACKEND_TOKEN` and outbox signing secret
  changes with the other side.
