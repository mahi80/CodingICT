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
| US claim: billing provider, NPI, payer, subscriber | Per claim in `rcm/claims.py`, checked against the masters below when they exist | Entered per claim | Claim events | n/a |
| Provider master, payer master, coding conventions | `customer_config/`, `/customer-config`, Customer setup screen (`/admin/setup`) | Admin screen or API | Immutable versions with an effective-date window | Reviewer and approver other than the author, each taken from the sign-in |

### Built 18 Dec 2026: provider master, payer master and conventions

Records live in `customer_config.json` in the workspace and follow the policy registry's lifecycle
(draft → reviewed → approved → published; a change is a new version with a later start date). All data used to
build and test this is synthetic. No customer's lists have been loaded.

| Record | What it holds | What the product does with it |
|---|---|---|
| Provider (US) | Name, NPI (check digit verified), role (billing, rendering or both), taxonomy, tax id, credentials, specialty, address, locations, payer enrolment | Once any provider is in force, a US claim whose billing NPI is not in the master for its date of service is `incomplete`. So is one billed under a rendering-only provider, or under a provider not enrolled with the claim's payer |
| Provider (India) | Name, registration number, specialty | Stored and exported; not yet used by the TPA desk |
| Payer | Name, other names it goes by, clearinghouse payer ids, filing limit in days, which claim-edit pack applies, plan types | A US claim takes its filing limit from the payer's record (a limit typed on the claim wins; 365 days when there is no record). An unknown payer id makes the claim `incomplete` once any payer is in force. A payer name in an EHR document maps to the edit pack by exact name or alias |
| Convention | One of two enforceable rules: never finalize codes with given prefixes without a coder; or a coder reviews any note that mentions given phrases. Each has the reason the coder is shown and an optional review queue | A matching claim is held for a coder on **every** coding flow: a hold gate sits in front of each "Finalize claim" step, so the flow's shape cannot route around it. A matching claim that reaches a coder for any reason goes to the convention's queue, and the coder is told which convention applies |

How the acceptance criteria are met:

| Criterion | How | Test |
|---|---|---|
| A change needs a second person | The reviewer and the approver must differ from the author; each is the signed-in caller, and a name in the request is refused. Nothing is in force before publication | `test_a_record_needs_a_second_person_and_cannot_change_once_published`, `test_the_lifecycle_over_http_uses_the_signed_in_people` |
| Every claim records the version it used | An encounter stores the snapshot (record versions and a fingerprint) for its date of service in its first event and its state. A US claim stores the provider and payer records it was checked against | `test_a_convention_holds_a_claim_on_a_flow_without_a_router_and_replays`, `test_a_claim_is_checked_against_the_masters_and_keeps_the_versions_used` |
| Replaying an old claim gives the same answer | `customer_config.replay` and `GET /customer-config/replay/{encounter}` work from the recorded versions, not today's. A published record edited outside the lifecycle fails the fingerprint check and holds the claim | `test_snapshot_and_replay_use_the_exact_record_versions`, `test_a_published_record_edited_behind_the_lifecycle_holds_the_claim` |

Also in place: a field-by-field diff between two versions, an audit export of everything in force on a date with
who wrote, reviewed and approved it, and an independent Intelligence Assurance check that flags any auto-coded claim
a convention said to hold.

### Still missing

- **Conventions that instruct rather than hold.** A rule such as "always code laterality from the imaging report"
  is refused today, because nothing would enforce it. Showing such instructions to the coder is not built.
- **Prior-authorisation rules and contract links** on the payer record (needed for underpayment detection, M8).
- **Claims filled from the master.** A claim is checked against the masters; the biller still types the provider
  and payer details. Picking them from the master, server-side, is not built.
- **Masters on the India TPA desk.** Indian provider and payer records are stored but not yet read by the desk.
- **One bundle for all configuration.** Flows, thresholds and TPA settings are versioned separately from these
  records. There is no single rollback across them.
- **Settings in the UI** instead of environment variables (TPA limits, TDS).

| | |
|---|---|
| Integration path | `customer_config/registry.py` (records and checks), `customer_config/apply.py` (snapshot, holds, lookups, replay, diff, export), read by `flow.py` (hold gate), `graph.py` (snapshot per encounter), `rcm/claims.py` (masters), `interop_api.py` (payer names), `assurance/checks.py` |
| Maturity | L3: built and tested on synthetic data in CI. No customer lists loaded; nothing exercised on real traffic |
| Dependencies | A design partner's provider and payer lists; clearinghouse payer IDs (M6) |
| Tests | `test_customer_config.py` (32), plus `test_policy_engine.py`, `test_rule_registry.py`, `test_signed_in_approvals.py` |
| Production blockers | Real lists from a partner; at least two admins, since one person cannot publish a record alone |
| Milestone | M15 |

## Part B. Onboarding, support, SLA, pricing and ROI (M16)

### Onboarding

| Step | What happens | Exists today |
|---|---|---|
| 1. Discovery | Specialties, volumes, EHR, clearinghouse, payers, current KPIs (baseline) | `preflight.py` is a demo check only |
| 2. Contracts | MSA, BAA, DPA, DUA for validation data | No |
| 3. Tenant setup | Tenant, market, organisations, users and roles | Yes (`tenants_api.py`, `users.py`) |
| 4. Configuration | Provider and payer masters, conventions, flows | Yes for masters, conventions and flows (Part A); the lists themselves come from the customer |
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
