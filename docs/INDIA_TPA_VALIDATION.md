# India TPA validation

Milestone 7 (India TPA). Its exit condition is validated representative TPA workflows, plus partner integration where
available. **That condition is not met.** The workflows below are built and tested on synthetic cases only. No insurer,
TPA or hospital data has been used, and no partner interface is connected.

## What is built and tested

| Area | Status | Where | Evidence |
|---|---|---|---|
| Cashless: pre-auth, approve, enhance, discharge, settle | Built | `tpa/claims.py` | `test_full_cashless_path_with_enhancement_and_capped_settlement` |
| Reimbursement: bills to settlement | Built | `reimburse` | `test_reimbursement_claim_from_bills_to_settlement` |
| Waiting periods; an override needs a written reason | Built | `tpa/eligibility.py` | `test_waiting_periods_reported_and_override_needs_a_note`, `test_reimbursement_within_waiting_period_needs_a_reason_to_pay` |
| Coverage and exclusions at pre-auth | Built (configured policy, not insurer wordings) | `eligibility.coverage` | `test_coverage_check_at_preauth` |
| Document checklist, requests and reminders | Built | `tpa/documents.py` | `test_claim_file_checklist_letter_and_reminder` |
| Hospital queries; a denial needs a reason and a clause | Built | `query`, `deny` | `test_query_and_denial_need_words` |
| IRDAI 1-hour cashless and 3-hour discharge clocks | Built | `tpa/clocks.py` | `test_clock_statuses_from_events`, `test_claim_carries_running_clock_and_desk_summary` |
| Maker-checker: money is approved or settled by a person, never the requester, within an approval limit | Built | `_approver`, `_limit` | `test_people_and_amount_rules`, `test_approval_limit_assignment_and_ageing` |
| Hospital staff cannot approve, deny, settle or instruct payment | Built | `tpa_api._not_hospital_staff` | `test_tpa_hospital_identity.py` |
| Investigation blocks settlement until someone else closes it | Built | `refer`, `investigate` | `test_investigation_blocks_settlement_until_closed_by_someone_else` |
| Payment instruction, TDS, failure and retry | Built | `instruct_payment`, `fail_payment` | `test_payment_tds_advice_and_reconciliation`, `test_failed_payment_then_new_instruction_and_statement_confirms` |
| Reconciliation by UTR and amount | Built | `reconcile` | `test_reconcile_by_utr_and_amount_mismatch` |
| Denial letter, appeal, grievance | Built | `denial_letter`, `appeal`, `grievance` | `test_denial_letter_appeal_and_grievance` |
| Outbound letters and alerts through an outbox | Built | `enqueue`, `dispatch` | `test_outbox_commits_with_state_retries_and_unknown_needs_a_person` |
| NHCX claim exchange, ABHA ID | **Not built** | `market.py` lists it as not_built | n/a |
| Payer/NHCX eligibility call | Seam only; reports `not_configured` | `bill.py` | n/a |

## What each case records

| Plan field | Recorded |
|---|---|
| Policy version | Policy id and the configured policy at request time |
| Member and policy context | Patient, policy, member id, policy start |
| Hospital | Name; organisation id when the hospital user is verified |
| Treatment | Diagnosis and the bill |
| Requested and approved amounts | Estimate, each enhancement, each approval |
| Eligible benefits and exclusions | Coverage result and waiting-period result |
| Missing documents | Checklist state |
| Approval and settlement status | Claim state and the event log |
| Payment reconciliation reference | UTR, paid-on date, amount |

A configured estimate is never treated as an authorised settlement. Settlement needs a person, is capped by the approved
amount and the remaining sum insured, and is blocked while an investigation is open.

## Not yet done (needed for the exit condition)

1. Representative de-identified cases from a TPA or hospital partner, with known outcomes, to validate against.
2. Real policy wordings, entered through the policy registry with maker-checker approval.
3. NHCX: confirm the current specification and participant onboarding, then build the FHIR claim bundle. Needs a partner and registration.
4. Insurer/TPA interface specifications from a partner.

Until then, the product must not claim live interoperability or validated TPA accuracy.
