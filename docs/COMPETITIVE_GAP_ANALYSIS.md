# Competitive gap analysis

Reconciliation of the repository against the "Missing capabilities and competitive readiness" addendum, 18 Dec 2026.
It records what exists, how mature it is, and what stands between it and a product that can be compared with
established coding and revenue-cycle vendors.

**Feature presence is not superiority.** Nothing in this repository has been measured on real charts, claims or
remittances. Superiority can only be shown with comparable, independently measured results (see the last section).
Until then, this document claims no advantage over any competitor. [COMPETITIVE.md](COMPETITIVE.md) covers
positioning against Optum's public products and the claims this project does not make.

## Maturity scale

| Level | Meaning |
|---|---|
| L0 | Absent |
| L1 | Designed: a written design, no code |
| L2 | Prototype: partial code, synthetic data, few or no tests |
| L3 | Built and tested on synthetic data in CI (SQLite and PostgreSQL) |
| L4 | Validated on real de-identified data, measured independently, results published internally |
| L5 | In production with customers, with independent evidence (audit, assessment or adjudicated study) |

No capability is above L3 today.

## Summary

| # | Capability | Maturity | Detail in | Milestone | Priority |
|---|---|---|---|---|---|
| 1 | Coding coverage by specialty, care setting, code set and date | L3 (narrow: outpatient office, 303 ICD-10-CM codes, office E/M) | [SPECIALTY_CODING_COVERAGE.md](SPECIALTY_CODING_COVERAGE.md) | M18 | After 3, 4 |
| 2 | HCC and quality-measure coding | L1 | [SPECIALTY_CODING_COVERAGE.md](SPECIALTY_CODING_COVERAGE.md#part-b-hcc-and-quality-measures) | M17 | After 3, 4 |
| 3 | Independently adjudicated clinical validation programme | L2 (harness exists, no study) | [CLINICAL_VALIDATION_PROGRAM.md](CLINICAL_VALIDATION_PROGRAM.md) | M11 | **1** |
| 4 | Intelligence Assurance as a separate verification subsystem | L3 (separate worker and hash-chained log; its pause binds every flow; on PostgreSQL the store can sit behind database roles the application can only read through: tested, not enabled on live) | [CLINICAL_VALIDATION_PROGRAM.md](CLINICAL_VALIDATION_PROGRAM.md#part-b-intelligence-assurance) | M12 | **2** |
| 5 | Enterprise EHR interoperability | L2 (FHIR out, X12 837P, file intake; FHIR, HL7 v2 and C-CDA readers, and a keyed door another system can post them to, tested on synthetic messages; no live EHR) | [EHR_INTEGRATION_STRATEGY.md](EHR_INTEGRATION_STRATEGY.md) | M13 | **3** |
| 6 | Customer-specific coding, payer and provider configuration | L3 (masters and enforceable conventions, approved by a second person; synthetic data only) | [CUSTOMER_ONBOARDING_AND_ROI.md](CUSTOMER_ONBOARDING_AND_ROI.md#part-a-customer-configuration) | M15 | 5 |
| 7 | Denial prediction, underpayment, A/R intelligence, charge recovery | L2 (denial categories and A/R ageing; no prediction or underpayment) | [REVENUE_INTELLIGENCE_DESIGN.md](REVENUE_INTELLIGENCE_DESIGN.md) | M8 | 6 |
| 8 | SOC 2, ISO 27001, HIPAA, business continuity | L2 (technical controls; no programme, no assessment) | [ENTERPRISE_COMPLIANCE_ROADMAP.md](ENTERPRISE_COMPLIANCE_ROADMAP.md) | M14 | **4** |
| 9 | Onboarding, tickets, SLA, pricing, ROI reporting | L0–L1 | [CUSTOMER_ONBOARDING_AND_ROI.md](CUSTOMER_ONBOARDING_AND_ROI.md) | M16 | 7 |
| 10 | Distinct US RCM and India TPA implementations | L3 | [US_SANDBOX_VALIDATION.md](US_SANDBOX_VALIDATION.md), [INDIA_TPA_VALIDATION.md](INDIA_TPA_VALIDATION.md) | M6, M7 | Maintain |

The priority column follows the addendum: clinical validation, Intelligence Assurance, real-world integrations
and enterprise security come before any further AI features.

## Capability 10: distinct US RCM and India TPA implementations

| | |
|---|---|
| Existing code | `ml/codingict/market.py` (`MARKET_ONLY`, per-tenant market), `api.py` middleware `_market_refusal`; US in `rcm/`, India in `tpa/` and `policies/india.py`; shared platform: case registry, outbox, orchestrator |
| Integration path | Each tenant has one market. `/rcm/*` is refused with 403 for India tenants and `/tpa/*` for US tenants. Tools declare `markets`; the orchestrator skips US-only tools (ICD-10-CM editions) outside the US |
| Maturity | L3 |
| Missing | Separate India code-set editions by date (WHO ICD-10 is a starter subset); NHCX; separate release trains per market |
| Dependencies | Partner data per market |
| Acceptance criteria | No endpoint, tool or rule pack of one market reachable from the other; a test per market boundary |
| Tests | `test_market.py`, `test_tenant_desks.py`, `test_rcm.py`, `test_tpa_claims.py`, `test_orchestrator.py` (market skip) |
| Production blockers | Milestones 6 and 7 exit conditions |
| Milestone | M6, M7 (maintain) |

## How superiority will be shown

A claim against a competitor needs the same cases, the same definitions and someone other than us doing the measuring.

| Measure | Definition | How measured | Independent of us how |
|---|---|---|---|
| Coding accuracy | Claim-level exact match of billable codes (ICD-10-CM, CPT/HCPCS, E/M, modifiers) against a two-coder adjudicated gold standard; also per-code precision and recall | Held-out, de-identified charts from a partner, frozen before any model sees them (`validate/splits.py` freezes and guards splits) | Gold set built by credentialed coders not employed by us; adjudicator breaks ties; we never see the gold labels before scoring |
| Automation rate | Share of encounters finalised without a person, at a stated selective-risk ceiling | `stp.py` definitions: coverage, selective risk, false-accept rate per risk tier | Same partner set; QA re-code of an auto-coded sample by the partner's auditors (`qa.py` blind audit) |
| Denial performance | Initial denial rate, first-pass acceptance, denial overturn rate, write-offs as a share of charges | 835 remittances for the same claims; `rcm/claims.py` `metrics` | Partner's clearinghouse and remittance data, compared with their own baseline period |
| Workflow turnaround | Note-to-claim time, claim-to-payment days, coder minutes per encounter | Event timestamps; time-and-motion sample | Partner's own coding-productivity reports |
| Total operating cost | Cost per coded encounter including review, rework and denials | ROI model in [CUSTOMER_ONBOARDING_AND_ROI.md](CUSTOMER_ONBOARDING_AND_ROI.md) | Partner finance confirms inputs |

A comparison with a named competitor also needs that competitor's numbers on the **same** cases, for example from a
customer running both in parallel, or from a published, independently audited study with the same definitions.
Vendor marketing figures are not comparable and will not be cited as a basis for superiority.
