# Release Readiness

Status of CodingICT after the owner-B handoff items 61, 69, 62, 63, 71 and 72 (17 Dec 2026). This is a
release gate view, not a marketing checklist: "ready" means the repository has code, tests,
configuration and a documented procedure for that item, not that every production dependency or
external contract is signed.

## 1. Handoff item status

| Item | Deliverable | Status | Evidence |
|---|---|---|---|
| 61 | Baseline audit | Done | [`BASELINE_AUDIT.md`](BASELINE_AUDIT.md): commit `31b03ea`, test/build/typecheck results, env vars, storage map, local live smoke PASS after fixing a stale smoke selector |
| 69 | Rule registry | Done (library + tests; wiring into every rule pack open) | `ml/codingict/policies/registry.py`, `ml/tests/test_rule_registry.py`; lifecycle draft → review → approved → publish/supersede/retire, immutable published versions, effective dates, independent reviewer/approver, strict market matching with no cross-market fallback |
| 62 | Typed canonical case schemas | B part done (schemas + tests); store wiring is owner A | `ml/codingict/case_schema.py`, `ml/tests/test_case_schema.py`: `CanonicalCase`, `CaseLink`, `CaseLinks` for intake, encounter, e2e, TPA claim, claim export and outbox |
| 63 | Organisation identity and memberships | B part done (identity store + tests); TPA actor wiring is owner A | `ml/codingict/orgs.py`, `ml/tests/test_orgs.py`: hospital/TPA/insurer verification, memberships, roles, hashed service-account tokens (shown once), tenant isolation, hospital auth context rejecting free-text `hospital:<name>` |
| 71 | Security and privacy pack | Done (Drill's PostgreSQL leg requires a disposable Postgres target) | `ml/codingict/privacy.py`, `ml/tests/test_privacy.py`, `scripts/backup_restore_drill.sh`, [`SECURITY_AND_DATA_PROTECTION.md`](SECURITY_AND_DATA_PROTECTION.md): threat model, data-flow inventory, PHI log scanner, retention plan/confirm-gated purge, backup/restore drill |
| 72 | Handoff docs set | Done | [`TARGET_ARCHITECTURE.md`](TARGET_ARCHITECTURE.md), [`API_CONTRACTS.md`](API_CONTRACTS.md), [`OPERATIONS_RUNBOOK.md`](OPERATIONS_RUNBOOK.md), [`SECURITY_AND_DATA_PROTECTION.md`](SECURITY_AND_DATA_PROTECTION.md), [`VALIDATION_REPORT.md`](VALIDATION_REPORT.md), this page |

## 2. Verification gates

| Gate | Requirement | Current state |
|---|---|---|
| Python tests | Full suite run with `JOBLIB_MULTIPROCESSING=0 python -m pytest -q`; no new failures beyond the two known Windows font-path failures | See [`VALIDATION_REPORT.md`](VALIDATION_REPORT.md) for the recorded run after these changes |
| Web typecheck | `cd web && npm run typecheck` exit 0 | Verified after handoff changes |
| Web build | `cd web && npm run build` exit 0 (Next.js 16.5.2) | Verified after handoff changes |
| Browser smoke | `scripts/smoke_web.py` PASS against local API + signed-out/auth-disabled web servers | Verified locally on 2026-12-17; repeat on release candidate |
| Backup/restore drill | `bash scripts/backup_restore_drill.sh` PASS; artifact backup, tamper rejection, restore with/without models | Verified locally on 2026-12-17; PostgreSQL leg must be run against a disposable database |
| Secrets/licensing | No secrets, emails or licensed code data in the commit; licensed reference directories absent/gitignored | Checked in repository; operator must keep it true in deployment config |
| Security review | Threat model, data-flow inventory, logging scan, retention/deletion and backup procedures documented | Done in [`SECURITY_AND_DATA_PROTECTION.md`](SECURITY_AND_DATA_PROTECTION.md) |
| Deployment manifests | Render, compose, Azure Terraform and K8s manifests present and documented | Syntax-checked only for Azure/K8s; Render/compose are the verified recipes |

## 3. What is ready now

- **Demo and synthetic-data pilots**: end-to-end coding workbench, flow builder, review queue,
  validation/safety gates, edits, TPA desk, outbox, intake, training/learning loops and the landing
  experience are implemented and covered by the test suite.
- **Single-instance deployments on Render or compose** with sign-in approval, backend token and
  optional PostgreSQL, and with a persistent artifacts disk/volume.
- **Policy/rule governance as a library**: rule registry can version, review, approve, publish,
  supersede and retire rules with effective dates and no cross-market leakage.
- **Identity groundwork**: organisation/membership/service-account primitives are ready for TPA and
  API wiring.
- **Privacy operations**: operators have concrete commands for PHI log scanning, retention purge and
  artifact backup/restore rehearsal.

## 4. Blockers and owner decisions before real PHI production

These are not solved by the owner-B handoff and must be closed before handling real patient data in a
production setting:

| Blocker | Why it matters | Next step / owner |
|---|---|---|
| Wire case links across stores | One case ID must join intake, coding, TPA, export and outbox for audit and deletion | Done except claim exports (not stored) and the Cases-file-to-encounter join; see CASE_IDENTITY_MIGRATION.md |
| Replace TPA hospital free text with organisation identity | Prevents impersonation and makes approvals/partitions attributable to verified parties | Done; desk-keyed requests stay allowed and marked unverified until `CODINGICT_HOSPITAL_IDENTITY=verified` is set (owner decision) |
| Transactional TPA + outbox, reconcile unknown sends | Avoids lost/duplicated claim state on failure | Done for TPA (item 64) |
| Payment instruction/confirmation, failures, double-pay prevention | Financial correctness for India TPA flows | Done (item 65) |
| Pre-auth coverage checks, document corrections/versioned extractions, denial/appeal workflow | Claim accuracy and deletion requirements | 66, 67, 68 done; 70 (document corrections, versioned extractions) open, owner A |
| Encryption at rest and encrypted backups | Artifacts, SQLite/PostgreSQL and backups contain PHI; scripts do not encrypt | Operator / platform, documented in security pack |
| PostgreSQL backup restore drill | Required before claiming database restore readiness | Operator runs drill with `DRILL_DATABASE_URL` and throwaway `DRILL_RESTORE_DATABASE_URL` |
| US deployment region, BAAs (LLM/hosting), offshore access policy | Compliance prerequisites if serving US clients | Owner decisions in [`TODO.md`](TODO.md) |
| Licensed DRG grouper; CPT/SNOMED/RxNorm/NCCI/WHO data under licence | Must not be hand-built or committed; use licensed files under gitignored paths | Owner decisions / operator |
| Clearinghouse sandbox and 835 denial handling; EHR write-back | Needed for production revenue-cycle integrations | Built against a labelled simulator (49, 50, 53); a live clearinghouse account and conformance testing are still needed |
| Scheduled retention sweep and deletion workflow across stores/backups | Operator must run and evidence retention | Operator per security pack; extend when owner-A deletion work lands |
| Multi-replica scaling | Current stores/workers assume a single API writer; background workers are in-process threads | Move state to PostgreSQL/shared storage and split workers before horizontal scaling |

## 5. Release checklist

```bash
# Repository hygiene (no secrets, no licensed data, no walkthrough fonts committed)
git status --short
git ls-files | grep -E 'data/reference/(rxnorm|snomed|ncci|cpt|who_icd10|india)|walkthrough/fonts|\.env' || true

# Verification
cd ml && JOBLIB_MULTIPROCESSING=0 python -m pytest -q
cd ../web && npm run typecheck && npm run build
cd .. && bash scripts/backup_restore_drill.sh

# Local smoke (see OPERATIONS_RUNBOOK.md section 1 for the three servers)
python scripts/smoke_web.py --signed-out-url http://127.0.0.1:3100 \
  --app-url http://127.0.0.1:3101 --out /tmp/smoke-shots
```

Deployment release checks (`GET /health`, `GET /preflight`, signed-in workbench/flow-builder/review
queue, outbox/alerts worker logs, backup before upgrade) are in
[`OPERATIONS_RUNBOOK.md`](OPERATIONS_RUNBOOK.md#3-deployment).

## 6. Decision

**Ready for controlled synthetic-data demos/pilots and internal validation on the supported
single-instance deployment recipes.** **Not yet approved for real-PHI production** until the owner-A
wiring/transaction items and the owner/operator compliance decisions in section 4 are closed and the
PostgreSQL restore drill has passed on the target platform.
