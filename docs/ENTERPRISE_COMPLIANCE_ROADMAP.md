# Enterprise compliance roadmap

Priority 4 of the addendum: enterprise security. This covers SOC 2, ISO 27001, HIPAA and business continuity as
workstreams.

**Current status:** CodingICT holds **no** certification or attestation, and no independent assessment has been
done. The live Render deployment is a demo on synthetic data. It must not receive real patient data until the HIPAA
items marked as blockers below are closed.

## Technical controls that already exist

These are evidence for future audits, not certifications.

| Control | Where | Tests |
|---|---|---|
| Production refuses to start without `BACKEND_TOKEN` or with auth disabled; constant-time token check, rotation | `identity_guard.py`, `api.py`, `web/auth.ts` | `test_identity_guard.py` |
| Sign-in with Google or Microsoft; admin approval of new users; roles and permissions | `users.py`, `/auth/*` | `test_roles.py`, `test_role_matrix.py` |
| Tenant isolation: per-tenant workspaces, tenant column on every case query, PostgreSQL row-level security | `tenant.py`, `case_registry.py`, `db.py` | `test_tenant_security.py`, `test_tenant_stores.py`, `test_tenant_desks.py`, `test_case_registry.py` |
| Verified organisations and memberships; hospital staff cannot approve or pay | `orgs.py`, `memberships.py`, `tpa_api.py` | `test_orgs.py`, `test_memberships.py`, `test_tpa_hospital_identity.py` |
| Note text kept out of logs | `logsafe.py` | `test_logsafe.py` |
| Threat model, data-flow inventory, PHI log scan, retention | `privacy.py`, [SECURITY_AND_DATA_PROTECTION.md](SECURITY_AND_DATA_PROTECTION.md) | `test_privacy.py` |
| Backup and restore with SHA-256 manifest and drill; the database can be backed up by the application's own login under row-level security (19 Dec 2026) | `scripts/state_backup.sh`, `state_restore.sh`, `backup_restore_drill.sh`, `ml/codingict/backup.py` | drill script (database leg run 19 Dec 2026, local), `ml/tests/test_backup.py` |
| Signed model artifacts; release ledger with fingerprints; two-person promotion; rollback | `models/artifacts.py`, `releases.py` | `test_model_artifacts.py`, `test_releases.py` |
| Signed, idempotent webhooks with replay guard | `outbox/` | `test_outbox.py` |
| Maker-checker on money and on organisation verification | `tpa/claims.py`, `orgs.py` | `test_tpa_claims.py` |
| Per-encounter event log (who did what, when) | `graph.py` `events` | `test_pipeline.py` |
| Extraction erasure with tombstone | `ingest/extractions.py` | `test_extractions.py` |

## Gaps by workstream

### HIPAA (needed before any real PHI)

| Item | Status | Blocker for PHI | Owner |
|---|---|---|---|
| Security risk analysis (45 CFR 164.308(a)(1)) | Not done | **Yes** | Owner + security lead |
| BAAs with every subprocessor that touches PHI (hosting, database, email, LLM) | None signed. The live demo sends synthetic notes to OpenRouter, which must not receive PHI without a BAA. Ollama on own hosts is the PHI-safe LLM path | **Yes** | Owner |
| Hosting under a BAA, with encryption at rest for disk and database | Not in place | **Yes** | Owner (may cost money) |
| Encrypted backups | **Built 18 Dec 2026**: `state_backup.sh` encrypts with age when `BACKUP_AGE_RECIPIENT` is set; `BACKUP_ENCRYPT=required` refuses plaintext; restore decrypts with `BACKUP_AGE_IDENTITY` only after checksums pass; the drill proves no plaintext and wrong-key refusal. Off-platform storage and a schedule are still needed | Partly | Engineering + owner (storage) |
| Access audit log: who viewed which note | **Built 18 Dec 2026**: every read of a note, extraction, case or claim is recorded per tenant with actor, record and status (no content) in a hash-chained log; `GET /audit/access` for admins (`access_log.py`, `test_access_log.py`). Requests refused by the sign-in gate before routing are not yet recorded | Closed for reads that reach the API |  Engineering |
| MFA for all workforce sign-ins | Delegated to Google/Microsoft accounts; not enforced by us | **Yes** | Engineering + owner |
| Workforce training, sanctions policy, breach notification procedure | None | **Yes** | Owner |
| Minimum necessary; de-identification for validation data | Designed in [CLINICAL_VALIDATION_PROGRAM.md](CLINICAL_VALIDATION_PROGRAM.md) | For M11 | Owner + partner |

### SOC 2 (Security; plus Availability and Confidentiality)

| Item | Status |
|---|---|
| Written policies: information security, access, change management, incident response, vendor management, data retention | None |
| Change management evidence | PRs, CI on every PR, deploy log on Render. **Branch protection on since 18 Dec 2026**: the default branch needs all six CI checks (ml, ml-postgres, web, web-smoke, dependency-audit, secret-scan), with no bypass for admins, no force pushes and no deletion. Missing: required reviews (needs a second person) and a written change policy |
| Access reviews (quarterly), joiner/leaver process | None |
| Vulnerability management: dependency scanning, container scanning, secret scanning, pen test | **Dependency scanning in CI (18 Dec 2026)**: `dependency-audit` job fails on any known vulnerability in Python packages (pip-audit) or high/critical web packages (npm audit); exceptions need a reason and review date in `security/audit-exceptions.txt`. Its first run found 80 advisories in the pinned production set (pypdf, torch, langgraph-sdk and its orjson, pytest); all fixed by upgrading (pypdf 7.4.0, torch 2.15.0, langgraph 1.3.4, pytest 9.2.0), none accepted. **Secret scanning in CI (18 Dec 2026)**: gitleaks over the full history on every push; first scan, 167 commits, no leaks. Not yet: container scanning, pen test |
| Monitoring and alerting with on-call | **Alerting built 18 Dec 2026** (`ops_alerts.py`): critical alerts for a paused code family and for any altered audit or assurance log (checked every assurance tick); warnings for undeliverable billing messages and failing background workers. Delivered by signed webhook (`ALERT_WEBHOOK_URL`, `ALERT_WEBHOOK_SECRET`) and/or email (`SMTP_*`, `ALERT_TO`), deduplicated while open, recorded in a hash-chained log, resolved by an admin with a note (QA audit page, `GET /ops/alerts`). No patient details in alerts. Not yet: a channel configured on live, uptime monitoring from outside the platform, on-call rota |
| Compliance automation platform (evidence collection) | None. **Costs money** |
| Readiness assessment, then Type I, then a Type II observation period (usually 3–12 months), by a licensed CPA firm | Not started. **Costs money** |

### ISO 27001

| Item | Status |
|---|---|
| ISMS scope, risk assessment and treatment, Statement of Applicability (Annex A) | None |
| Internal audit and management review | None |
| Certification audit, stage 1 and 2, by an accredited body | Not started. **Costs money** |

Most SOC 2 policy and evidence work carries over to ISO 27001. Run them together after SOC 2 Type I.

### Business continuity and disaster recovery

| Item | Status |
|---|---|
| RTO and RPO per service | Not set. Proposal: RPO 24 h and RTO 8 h for the pilot; tighter for production |
| Backups | Scripts and drill exist; encryption with age built; not scheduled; not stored off-platform |
| Multi-region or warm standby | None (single Render region) |
| Restore drill on a schedule, with the result recorded | Drill script exists; no schedule |
| BCP document: people, suppliers, communication | None |

## Order of work (M14)

1. **Free, no external party:**
   - dependency and container scanning in CI;
   - read-access audit log;
   - encrypted backups (age or GPG) to off-platform storage;
   - scheduled restore drill;
   - alerting;
   - written policies (drafted here, approved by the owner);
   - HIPAA security risk analysis (template-based).
2. **Needs the owner and money:**
   - hosting with a BAA and encryption at rest;
   - BAAs with subprocessors;
   - a compliance automation platform;
   - a pen test;
   - a SOC 2 readiness assessment.
3. **Then:** SOC 2 Type I, a Type II observation period, then ISO 27001.

## Per-capability record

| | |
|---|---|
| Existing code and integration path | Controls listed above, enforced in the API and the web proxy; the evidence lives in the repo, CI and the Render deploy log |
| Maturity | L2: technical controls tested on synthetic data; no programme and no assessment |
| Missing | Policies, risk analysis, BAAs, encryption at rest, MFA enforcement, read audit, scanning, alerting, BCP, independent assessments |
| Dependencies | Owner decisions and budget for hosting, auditors and tools |
| Acceptance criteria (M14 exit) | HIPAA risk analysis done and blockers closed; BAAs signed; SOC 2 Type I report issued by an independent auditor; restore drill passed on schedule; pen-test findings closed |
| Tests | As listed; new: read-audit tests, encrypted-backup round trip in the drill, CI scanning gate |
| Production blockers | Every item marked "Yes" in the HIPAA table |
| Milestone | M14 |
