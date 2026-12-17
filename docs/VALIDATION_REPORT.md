# Validation Report

Recorded validation for the owner-B handoff items 61, 69, 62, 63, 71 and 72 on 17 December 2026, branch
`claude/elegant-cannon-haqihy` off baseline commit `31b03ea00bc46c0257fda5d6e27bd741cfbe1ee2`.
Results below are from local runs on the recorded environment; they are not a claim that external
production integrations were exercised.

## 1. Environment

| Component | Value |
|---|---|
| OS | Windows 10.0.26300 x64 |
| Python | 3.14.3 |
| Node.js / npm | v24.13.0 / 11.6.2 |
| Postgres | not run for this validation (no disposable server configured) |
| Browser smoke | local API on port 8010, signed-out web on 3100, `AUTH_DISABLED=1` web on 3101 |

The repository ships `python:3.12-slim` and Node 22 containers; local validation used the host
toolchain above.

## 2. Python tests

Command, run from `ml/`:

```bash
JOBLIB_MULTIPROCESSING=0 python -m pytest -q
```

| Run | Result | Notes |
|---|---|---|
| Baseline (`31b03ea`) | 393 passed, 2 failed, 13 skipped, 83 warnings in 239.47 s | Two pre-existing Windows font-path failures |
| After handoff changes (rebased on remote `95642c8`) | **431 passed, 2 failed, 13 skipped, 83 warnings in 187.95 s** | 32 tests from this handoff plus 6 incoming TPA tests; only the same two pre-existing failures remain |

A pre-rebase run on commits `7de984e`..`b1d7f1b` recorded 425 passed, 2 failed, 13 skipped; the
difference is the six tests added by the remote TPA commits integrated before pushing.

The two failing tests are unchanged from baseline and fail because the Windows host has no Linux
`DejaVuSans.ttf` at the path they use:

- `tests/test_ingest_llm.py::test_off_by_default_and_offsite_needs_explicit_permission`
- `tests/test_ingest_llm.py::test_llm_only_reading_goes_to_a_person`

New tests included in the 431 passed total:

| File | Tests | Covers |
|---|---|---|
| `ml/tests/test_rule_registry.py` | 5 | Lifecycle, independent approval, immutable published versions, strict market/effective-date resolution, no cross-market fallback |
| `ml/tests/test_case_schema.py` | 13 | Canonical case fields/derived country, care settings, organisation refs, six-surface case links |
| `ml/tests/test_orgs.py` | 5 | Verified hospital/TPA/insurer orgs, membership roles, hashed service tokens, hospital auth rejecting free-text actors, tenant isolation |
| `ml/tests/test_privacy.py` | 9 | PHI log scanning without echoing values, logsafe self-check, audit scan, retention plan and confirm-gated purge, original deletion safety, security report, CLI exit codes |

### 2.1 Test-harness robustness fix

During full-suite runs on this Windows host, four existing tests intermittently failed with
`WinError 6` (`DuplicateHandle` invalid handle) or `WinError 1314` (symlink privilege) because the
Windows junction fallback in `ml/codingict/tenant.py` and a subprocess test invoked
`subprocess.run` without replacing an invalid stdin handle in some shell contexts. They passed
individually and failed when run after other tests. The fix adds `stdin=subprocess.DEVNULL` to
the junction fallback and to `test_rl_refuses_to_overwrite_base_in_place`. The final full-suite
run above completed with no handle or symlink failures beyond the two known font failures.

## 3. Web checks

Run from `web/`:

```bash
npm run typecheck
npm run build
```

Both exited 0 after the handoff changes. The production build succeeded with Next.js 16.5.2 /
React 19.3.1 and the expected routes (`/`, `/_not-found`, `/admin`, `/api/[...path]`,
`/api/auth/[...nextauth]`, `/billing`, `/cases`, `/data`, `/flows`, `/flows/[id]`, `/learning`,
`/metrics`, `/pending`, `/queue`, `/run`, `/showcase`, `/signin`, `/tpa`, `/welcome`).

## 4. Browser smoke test

Recorded in [`BASELINE_AUDIT.md`](BASELINE_AUDIT.md) after fixing a stale selector in
`scripts/smoke_web.py` (the landing video moved into the header `.hero-film`; selectors now target
the first `video` element). Command pattern and result:

```bash
python scripts/smoke_web.py --signed-out-url http://127.0.0.1:3100 \
  --app-url http://127.0.0.1:3101 --out /tmp/smoke-shots
```

```text
PASS landing: video playing at 0.83s, protected routes redirect to /welcome
PASS workbench: 1 code card(s), decision '⏸ Waiting for coder · general'
PASS flow builder: 9 steps on the canvas, test run decision '⏸ Waiting for coder · general'
exit 0
```

Temporary local servers and artifact directories used for the smoke run were removed afterwards.

## 5. Backup and restore drill

Command:

```bash
bash scripts/backup_restore_drill.sh
```

Result: PASS for the artifact backup, checksum verification, tamper rejection (no artifacts
written before checksum verification), restore without models and restore with models. The
optional PostgreSQL leg was skipped because no disposable `DRILL_DATABASE_URL` /
`DRILL_RESTORE_DATABASE_URL` pair was available on this host. Command details and the deletion /
retention procedures are in [`SECURITY_AND_DATA_PROTECTION.md`](SECURITY_AND_DATA_PROTECTION.md).

## 6. Not validated here

The following were reviewed or syntax-checked but not exercised in this validation and remain
operator/release-candidate checks:

- PostgreSQL-backed workspace/user/organisation stores and the PostgreSQL restore leg of the drill.
- Azure Container Apps Terraform apply and Kubernetes manifest apply (`infra/azure-aca`,
  `infra/k8s`; syntax-checked only).
- Render deployment, Google/Microsoft OAuth sign-in, authenticated browser end-to-end flows.
- Live SMTP alerts, billing webhook delivery, clearinghouse/EDI integrations, outbound LLM
  providers, Tesseract/OCR and ClamAV malware scanning.
- Encryption at rest and encrypted backups (documented gap, not implemented by these changes).
- Real PHI handling; see [`RELEASE_READINESS.md`](RELEASE_READINESS.md) for blockers.

## 7. Reproduce

```bash
cd ml && JOBLIB_MULTIPROCESSING=0 python -m pytest -q
cd ../web && npm run typecheck && npm run build
cd .. && bash scripts/backup_restore_drill.sh
```

Expected local result on this Windows host: 431 passed, 2 failed (the two known
`test_ingest_llm.py` font-path tests), 13 skipped; web typecheck and build exit 0; drill PASS with
the PostgreSQL leg skipped unless disposable database URLs are supplied.
