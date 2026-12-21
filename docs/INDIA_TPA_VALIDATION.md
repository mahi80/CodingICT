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
| NHCX claim bundle (FHIR R4, NRCeS ABDM guide 6.5.0 ClaimBundle and Claim profiles), with a structural check | Built, **not sent** | `nhcx.py`, `GET /tpa/claims/{id}/nhcx` | `test_nhcx.py` |
| ABHA number (any common format) and ABHA address read from documents; cases match on them | Built, **no ABDM lookup** | `ingest/assemble.py` | `test_abha.py` |
| Official PM-JAY / CGHS rate files loaded from Excel, CSV or PDF | Importer built; **files not loaded** | `scripts/import_india_rates.py` | `test_import_india_rates.py` |
| Handwriting read by a vision model in the same AWS account (Bedrock) | Built on the AWS branch, **off** | `ingest/llm_ocr.py` (PR #89) | `test_ocr_bedrock.py` |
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

## Owner to-do (things code cannot do)

| # | What | Who / where | Unblocks |
|---|---|---|---|
| 1 | Download the current PM-JAY health benefit package master and the CGHS rate list for the hospital's city and accreditation (NABH or not); run `python scripts/import_india_rates.py --program pmjay|cghs <file>` and check the review file | NHA PM-JAY and CGHS websites | Real package rates instead of demo rows |
| 2 | Obtain the WHO ICD-10 code files under WHO's terms (or a national release) and place them under `data/reference/who_icd10/` (`CODINGICT_WHO_ICD10`) | WHO / the national release | The full WHO ICD-10 code set |
| 3 | Register as an NHCX participant through a partner (insurer, TPA or integrator); get sandbox access; run the bundles through the official NRCeS/NHCX validator (HAPI FHIR) | NHA NHCX onboarding | Sending claims over NHCX |
| 4 | Register on the ABDM sandbox (HIP/HIU) for ABHA verification and lookup | ABDM sandbox | Verifying an ABHA instead of only reading it |
| 5 | De-identified cases from a TPA or hospital, with known outcomes, under a data-processing agreement | A partner | Validated accuracy; the milestone's exit condition |
| 6 | Move to AWS (PR #89), accept the BAA, choose a Bedrock vision model, set `ocr_vision_model_id` | AWS account | Reading handwriting automatically |

## Not yet done (needed for the exit condition)

1. Representative de-identified cases from a TPA or hospital partner, with known outcomes, to validate against.
2. Real policy wordings, entered through the policy registry with maker-checker approval.
3. NHCX: confirm the current specification and participant onboarding, then build the FHIR claim bundle. Needs a partner and registration.
4. Insurer/TPA interface specifications from a partner.

Until then, the product must not claim live interoperability or validated TPA accuracy.
