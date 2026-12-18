# Customer configuration, onboarding and ROI

Addendum items 6 and 9. Part A covers what a customer can configure: coding conventions, payers and providers. Part B
covers how a customer is onboarded and supported, and how price and ROI are reported. None of Part B exists as code
today.

## Part A. Customer configuration (M15)

### What a customer can configure today

| Area | Existing code | How it is set | Versioned | Approval |
|---|---|---|---|---|
| Market (US or India) per tenant | `market.py`, `market_api.py` | API / admin | No | Admin |
| Coding flow: model, thresholds, autonomy (auto or shadow), LLM step, review queues | `flow.py`, `graph.py` flows per tenant | Flow builder UI | Yes, snapshots (`flow_versions.py`) | No second person |
| Per-code-family auto-code thresholds from QA audits | `router.py` `calibrate_families`, `qa.py` | QA audits | With the model | Through model release (`releases.py`) |
| Claim edits and payer packs (illustrative) | `edits.py`, `ncci.py` | Code and data files | Effective-date windows | Code review |
| Payer and market policy rules | `policies/registry.py`, `/policy-registry` | Admin API (no screen yet) | Immutable versions | Reviewer and approver other than the author, each taken from the sign-in |
| Organisations (hospitals, TPAs, insurers), memberships, service accounts | `orgs.py`, `memberships.py`, `tenants_api.py` | Platform admin | Event log | Verified by a second person |
| TPA desk: approval limits by role, TDS rate, alert email | `tpa_api.py` `settings` | Environment variables | No | Deploy |
| Bill risk limits by hospital tier | `bill_risk.py` (`limits=`) | Code | No | Code review |
| US claim: billing provider, NPI, payer, subscriber | Per claim in `rcm/claims.py` | Entered per claim | Claim events | n/a |

### Missing

- **Customer coding conventions.** Client-specific rules (for example "always code laterality from the imaging
  report", "do not auto-code behavioural health") as versioned, approved rule records. They would run through the
  same engine as `policies/registry.py`.
- **Provider master.** Rendering and billing providers with NPI (Luhn check exists in `x12.npi_valid`), taxonomy,
  credentials, locations and payer enrolment. Claims would pick them from the master instead of free text.
- **Payer master.** Payer IDs per clearinghouse, plan types, timely-filing limits (today one default of 365 days),
  prior-authorisation rules and contract links for underpayment detection.
- **Configuration as one versioned, approved bundle per tenant**, with diff, effective date, rollback, and an export
  for the customer's own audit.
- **Settings in the UI** instead of environment variables (TPA limits, TDS).

| | |
|---|---|
| Integration path | A `customer_config` package holding provider and payer masters and conventions as records with the `policies/registry.py` lifecycle (draft → review → approve → effective window). The pipeline, edits, RCM and TPA read the effective version for the date of service |
| Maturity | L2 |
| Dependencies | A design partner's provider and payer lists; clearinghouse payer IDs (M6) |
| Acceptance criteria | A change needs a reviewer and an approver; every claim records the config version it used; replaying an old claim with its recorded version gives the same edits |
| Tests | Existing: `test_policy_engine.py`, `test_rule_registry.py`, `test_flow_versions.py`, `test_market.py`, `test_orgs.py`. New: config replay test |
| Production blockers | None to build; real lists from a partner |
| Milestone | M15 |

## Part B. Onboarding, support, SLA, pricing and ROI (M16)

### Onboarding

| Step | What happens | Exists today |
|---|---|---|
| 1. Discovery | Specialties, volumes, EHR, clearinghouse, payers, current KPIs (baseline) | `preflight.py` is a demo check only |
| 2. Contracts | MSA, BAA, DPA, DUA for validation data | No |
| 3. Tenant setup | Tenant, market, organisations, users and roles | Yes (`tenants_api.py`, `users.py`) |
| 4. Configuration | Provider and payer masters, conventions, flows | Partial (Part A) |
| 5. Integration | EHR and clearinghouse connections | No (M13) |
| 6. Baseline and validation | Customer's current KPIs measured; adjudicated sample per [CLINICAL_VALIDATION_PROGRAM.md](CLINICAL_VALIDATION_PROGRAM.md) | Harness only |
| 7. Shadow period | Flow autonomy `shadow`: coders confirm every claim; agreement tracked with Wilson lower bound | Yes (`flow.py` autonomy, `/autolearn` shadow stats) |
| 8. Go-live by code family | Families move to auto only when calibrated from audits | Yes (`router.calibrate_families`) |
| 9. Hypercare and steady state | Weekly assurance report (M12), monthly ROI report | No |

Each step has an onboarding checklist item with an owner and a date. The checklist is part of M16.

### Support, tickets and SLA

| Item | Design | Exists |
|---|---|---|
| Ticket intake | In-app "Report a problem" on any encounter or claim, carrying the encounter or claim id and trace id (no note text), into a ticketing tool (connector), or a built-in queue for small deployments | No |
| Severity | S1: no coding or claims flowing. S2: a workflow degraded. S3: a single case wrong. S4: question | No |
| SLA (proposal, for the owner to set) | Availability 99.5% monthly for the pilot. Response: S1 1 h, S2 4 h, S3 1 business day, S4 2 business days. A coding-accuracy SLA only after M11 gives a measured base | No |
| Status page and incident comms | Public status page; incident template | No |
| Measurement | Uptime from health checks; ticket timestamps; monthly SLA report | Health endpoint only |

### Pricing (options for the owner; no price is set here)

| Model | Fits | Risk |
|---|---|---|
| Per coded encounter | Coding companies, clinics | Customer pays for review-routed encounters too |
| Per auto-coded encounter plus a platform fee | Aligns price with automation | Revenue depends on automation rate |
| Percent of recovered revenue (charge recovery, underpayments) | RCM services | Incentive to over-recover; compliance review needed |
| Per claim processed (TPA desk, India) | TPAs | Volume-dependent |

Pricing should be set after M11 shows the automation rate at the agreed risk ceiling.

### ROI reporting

A monthly report per customer that compares a measured baseline period with the current period, using the same
definitions:

| Line | Source |
|---|---|
| Encounters coded; share auto-coded at the agreed risk ceiling | `stp.py`, encounter status |
| Coder minutes per encounter (baseline vs now) | Review timestamps (time in review); baseline from the customer |
| Coding accuracy from blind QA | `qa.py` report |
| Initial denial rate, first-pass acceptance, days in A/R | `rcm/claims.py` `metrics` (US); `tpa/metrics.py` (India) |
| Dollars recovered and confirmed (underpayment, charge recovery) | M8 |
| Cost: subscription plus remaining coder and rework cost | Customer finance inputs |
| Net benefit and payback period | Computed, with every input shown |

The report shows its inputs and states which figures the customer supplied. It makes no claim beyond the measured
period.

| | |
|---|---|
| Existing code and integration path | Pieces only: tenants, users, shadow mode, calibrated families, STP, QA, RCM and TPA metrics. Integration: an `onboarding` package (checklist records per tenant) and a `roi` report built from the existing metric functions |
| Maturity | L0 to L1 |
| Missing | Checklist, ticketing, SLA measurement, status page, pricing decision, ROI report |
| Dependencies | Owner decisions on SLA and pricing; a ticketing tool if not built in; M11 and M8 results for meaningful ROI |
| Acceptance criteria | A pilot customer onboarded through the checklist; tickets tracked against SLA for a month; one ROI report reviewed and accepted by the customer's finance contact |
| Tests | New: checklist state machine, ROI arithmetic with worked examples, SLA calculation |
| Production blockers | No customer |
| Milestone | M16 |
