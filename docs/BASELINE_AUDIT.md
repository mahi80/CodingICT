# Baseline Audit

Snapshot of the repository before the owner-B handoff work (items 61, 69, 62, 63, 71, 72 in
[`TODO.md`](TODO.md)). Use this as the reference point when comparing later test and deployment results.

| Field | Value |
|---|---|
| Audit date | 2026-12-17 |
| Branch | `claude/elegant-cannon-haqihy` |
| Baseline commit | `31b03ea00bc46c0257fda5d6e27bd741cfbe1ee2` (`India desk: claim assignment and waiting time, ... backlog items 61-73 from the implementation handoff`) |
| Repository | `C:\Users\msb80\Documents\Qoder\2026-12-17\ee103e0b\CodingICT` (git root `CodingICT`) |
| Runtime measured | Windows 10.0.26300 x64, Git Bash, Python 3.14.3, Node v24.13.0, npm 11.6.2 |
| Runtime shipped | `ml/Dockerfile` uses `python:3.12-slim`; `web/Dockerfile` and `render.yaml` use Node 22 |
| Working tree at baseline | only untracked `scripts/walkthrough/fonts/` (never committed; ignored by convention, not by `.gitignore`) |

## Test, typecheck and build results

| Check | Command | Result |
|---|---|---|
| Python tests | `cd ml && JOBLIB_MULTIPROCESSING=0 python -m pytest -q` | **393 passed, 2 failed, 13 skipped**, 83 warnings in 239.47s |
| Web typecheck | `cd web && npm run typecheck` (`tsc --noEmit`) | **exit 0** |
| Web production build | `cd web && npm run build` (`next build`, Next.js 16.5.2 / React 19.3.1) | **exit 0** |

The two baseline failures are pre-existing and environment-specific, both in `ml/tests/test_ingest_llm.py`:

- `test_off_by_default_and_offsite_needs_explicit_permission`
- `test_llm_only_reading_goes_to_a_person`

Both raise `OSError` because a test fixture loads the DejaVu Sans font from a Linux path
(`/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf`) that does not exist on Windows. They are unrelated to
coding, storage or access-control logic. `JOBLIB_MULTIPROCESSING=0` avoids joblib's loky worker processes
crashing in this Windows environment.

The web build produced these routes:

```
/  /_not-found  /admin  /api/[...path]  /api/auth/[...nextauth]  /billing  /cases  /data
/flows  /flows/[id]  /learning  /metrics  /pending  /queue  /run  /showcase  /signin  /tpa  /welcome
```

plus the auth proxy middleware.

## Live smoke test

`scripts/smoke_web.py` drives Chromium through the landing page, the workbench and the flow builder. It
was run locally against:

- FastAPI (`uvicorn codingict.api:app`) on `127.0.0.1:8010` with a temporary copy of `artifacts/models`
  and `artifacts/flows`, so the working tree was not modified;
- a signed-out Next server on `127.0.0.1:3100`;
- an `AUTH_DISABLED=1` Next server on `127.0.0.1:3101` pointing at the same API.

The first run failed because the smoke script still looked for the video inside
`section[aria-label='Walkthrough video']`, while the landing page now renders the walkthrough video in
the header's `.hero-film` block. The selector in `scripts/smoke_web.py` was changed to the page video;
no application code changed. Result after the fix:

```
PASS landing: video playing at 0.83s, protected routes redirect to /welcome
PASS workbench: 1 code card(s), decision '⏸ Waiting for coder · general'
PASS flow builder: 9 steps on the canvas, test run decision '⏸ Waiting for coder · general'
```

Exit code 0. This covers the local stack only; the hosted deployment smoke test (with real sign-in)
still needs to be run after each deploy. `scripts/smoke_web.py` is not part of the unit test suite.

## Where state lives

| Module / feature | Store | Notes |
|---|---|---|
| `db.py` adapter | PostgreSQL if `DATABASE_URL` is set, else SQLite | Single SQL layer with `?` parameters translated for psycopg, connection pool (`CODINGICT_DB_POOL`), tenant helper and PostgreSQL RLS helper (`enable_rls`) |
| `graph.py` `Workspace` | PostgreSQL (`CODINGICT_DB_SCHEMA`, default `codingict`) or `artifacts/workflow.sqlite` | Encounter index, append-only audit events, LangGraph checkpoints (`PostgresSaver` or `SqliteSaver`) |
| `users.py` `UserStore` | PostgreSQL or `artifacts/users.sqlite` | Sign-in approvals, roles |
| `orgs.py` `OrganisationStore` | PostgreSQL or `artifacts/orgs.sqlite` | Organisations, memberships, service accounts (added in item 63) |
| `ingest/assemble.py` `Cases` | `artifacts/cases.sqlite` (always SQLite) | Intake cases and document links |
| `tpa/claims.py` | `artifacts/tpa.sqlite` (always SQLite) | TPA claims, pre-auth, settlement, payments |
| `tpa/alerts.py` | `artifacts/alerts.sqlite` (always SQLite) | Sent-once alert records |
| `outbox/outbox.py` | `artifacts/outbox.sqlite` (always SQLite) | Claim outbox queue and send state |
| `intake` uploads | `artifacts/originals/<aa>/<sha256>` (write-once, read-only) | Also `cases.sqlite` rows |
| Models, reports, samples | files under `artifacts/models/<name>/` | `pipeline.json`, `report.json`, `samples.json`, model files; `artifacts/champion.json` |
| Flows | files under `artifacts/flows/*.json` | Version history under `artifacts/flows/_versions/` |
| Feedback and learning | `artifacts/feedback.jsonl`, `artifacts/autolearn.json` | Training jobs under `artifacts/jobs/`, datasets under `artifacts/datasets/` |
| E2E runs | `artifacts/e2e/<id>.json` | Context kept as a file |
| Policies and rule packs | files under `data/policies/` and the configured policy store path | `PolicyStore` JSON files; `RuleRegistry` JSON (`rule_registry.json`) added in item 69 |
| Market selection | `artifacts/market.json` | Fallback default when unset |
| Reference code data | `data/reference/` | Public-domain ICD-10-CM in git; licensed SNOMED/CPT/RxNorm/NCCI/WHO/India directories gitignored and operator-supplied |
| Demo data | `data/demo/`, `data/policies/` demo files | Synthetic |
| Graph/retrieval | in memory | `NetworkXStore` or injected `NeptuneStore`; `RetrievalIndex` |

The artifacts directory defaults to `artifacts/` in the repo (`CODINGICT_ARTIFACTS` overrides it). On
Render it is a persistent disk mounted at `/app/artifacts`; on Azure/Kubernetes it is a shared volume
while PostgreSQL holds the DB-backed state.

## Environment variables

| Group | Variable | Read by | Purpose / default |
|---|---|---|---|
| Deployment | `CODINGICT_ARTIFACTS` | API | Artifacts directory; default `artifacts/`, `/app/artifacts` in container |
| Deployment | `PORT` | API/web entrypoints | Listen port (API default 8000, web default 3000) |
| Deployment | `CODINGICT_API_URL` | web | FastAPI base URL; default `http://127.0.0.1:8000` |
| Deployment | `CODINGICT_API_HOSTPORT` | web | Render private-service host:port, used when `CODINGICT_API_URL` is unset |
| Deployment | `CODINGICT_MODEL` | API | Default model name; default `synthetic-v1` |
| Deployment | `CODINGICT_REFDATA` | API/reference | Reference data directory override |
| Deployment | `CODINGICT_MARKET`, `CODINGICT_TENANT_MARKET` | API/market | Market selection and per-tenant market |
| Deployment | `CODINGICT_WHO_ICD10`, `CODINGICT_INDIA_RATES`, `CODINGICT_TPA_LIMITS`, `CODINGICT_TDS_PCT`, `ELIGIBILITY_URL` | API/policies/TPA | India WHO ICD-10 path, rate table, desk limits, TDS percent, eligibility URL |
| Multi-tenancy | `MULTI_TENANT` | API/DB | `1`/`true`/`yes` enables tenant isolation from the signed-in email |
| Database | `DATABASE_URL` | API/DB | PostgreSQL URL; unset means SQLite files under artifacts |
| Database | `CODINGICT_DB_SCHEMA` | DB | PostgreSQL schema; default `codingict` |
| Database | `CODINGICT_DB_POOL` | DB | PostgreSQL pool max size; default 4 |
| Auth | `BACKEND_TOKEN` | web, API | Shared secret sent by the Next proxy as `x-backend-token`; unset disables API auth locally |
| Auth | `AUTH_SECRET`, `AUTH_URL`, `AUTH_TRUST_HOST` | web (Auth.js) | Session encryption, public callback URL, trusted host |
| Auth | `AUTH_GOOGLE_ID`, `AUTH_GOOGLE_SECRET` | web | Google sign-in |
| Auth | `AUTH_MICROSOFT_ENTRA_ID_ID`, `AUTH_MICROSOFT_ENTRA_ID_SECRET`, `AUTH_MICROSOFT_ENTRA_ID_ISSUER` | web | Microsoft Entra ID sign-in (issuer defaults to `common/v2.0`) |
| Auth | `AUTH_DISABLED` | web | Local development only; `1` bypasses sign-in and approval checks |
| Auth | `ADMIN_EMAILS`, `APPROVED_EMAILS`, `APPROVED_DOMAINS` | API (`users.py`) | Auto-approval lists; admins are `platform_admin` |
| Auth | `ADMINS_CAN_CODE`, `USER_ROLES` | API (`users.py`) | Whether admins can code (default `1`) and `email:role` overrides |
| LLM | `CODINGICT_LLM_PROVIDER` | API (`llm.py`) | `none` (default), `openrouter`, `ollama` |
| LLM | `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, `OPENROUTER_BASE_URL` | API (`llm.py`) | OpenRouter second opinion, default model `meta-llama/llama-3.3-70b-instruct` |
| LLM | `OLLAMA_MODEL`, `OLLAMA_BASE_URL` | API (`llm.py`) | Local LLM endpoint, defaults `llama3.1:8b`, `http://127.0.0.1:11434` |
| OCR | `CODINGICT_OCR_LLM`, `OCR_LLM_MODEL` | API (`ingest/llm_ocr.py`) | Vision OCR provider (`off` default, `ollama`, `openrouter`) and model |
| OCR | `CODINGICT_OCR_LLM_ALLOW_OFFSITE` | API | Must be `1` before page images go to OpenRouter |
| OCR | `CODINGICT_OCR_LANGS` | API/intake | Tesseract language list |
| Uploads | `CODINGICT_MALWARE_SCANNER`, `CLAMD_SOCKET` | API (`ingest/secure.py`) | `clamd` selects the socket scanner; unset reports `not_scanned` |
| Jobs | `CODINGICT_AUTOLEARN_EVERY` | API | Start GRPO after this many new reviews; `0` means manual only |
| Models | `CODINGICT_MODEL_SIGNING_KEY` | API/models | Signing key for model artifact verification; a shipped development key is used when unset |
| Training | `CODINGICT_FROZEN_SPLITS` | ML scripts | Frozen evaluation split option |
| Outbox | `BILLING_WEBHOOK_URL`, `OUTBOX_SIGNING_SECRET`, `OUTBOX_WORKER_SECONDS` | API/outbox | Billing webhook target, HMAC signing secret, worker interval |
| TPA alerts | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `ALERT_FROM`, `ALERT_TO`, `ALERT_EVERY_SECONDS` | API/tpa alerts | SMTP settings and alert schedule/recipients |

## Deployment files present at baseline

- `render.yaml`: private API service with 5 GB disk at `/app/artifacts`, optional `DATABASE_URL`,
  `BACKEND_TOKEN` generated by Render, web service with Google/Microsoft auth; `sync: false` for secrets.
- `docker-compose.yml`: `api` (Dockerfile `ml/Dockerfile`), `db` (postgres:16), `web`; local default
  credentials only.
- `infra/azure-aca/` Terraform and `infra/k8s/` Kustomize base plus `aks`/`eks` overlays; syntax-checked
  only, not applied to a live cluster (see [`DEPLOY.md`](DEPLOY.md)).
- `scripts/state_backup.sh`, `scripts/state_restore.sh`: artifacts tar plus optional PostgreSQL custom
  dump, `SHA256SUMS` manifest, `CONFIRM=yes` gate for database restore. Backups contain PHI/emails and are
  gitignored under `backups/`.
