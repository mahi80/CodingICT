# US sandbox validation

Milestone 6 (US RCM). Its exit condition is a verified transaction lifecycle in a **supported** sandbox, meaning a real
clearinghouse's test environment. **That condition is not met.** Everything below runs against CodingICT's own simulator
(`ml/codingict/rcm/sandbox.py`). The simulator marks every file SANDBOX in its sender ID and is not a payer.

## What is built and tested

| Area | Status | Where | Evidence |
|---|---|---|---|
| 837P build (professional) | Built | `rcm/x12.py` `build`, `validate` | `test_837p_structure`, `test_full_cycle_paid_with_sandbox` |
| 837I (institutional) | **Not built** | n/a | n/a |
| Pre-submit checks: NPI Luhn, required fields, timely filing | Built | `x12.validate`, `UsClaims.timely` | `test_rcm.py::test_timely_filing_and_unmatched_remittance` |
| Outbound queue committed in the same transaction as the state change, with an idempotency key | Built | `UsClaims.submit` / `us_outbox` | `test_rcm.py` |
| Unknown send outcome is never resent automatically; a person resolves it | Built | `dispatch`, `resolve_send` | `test_unknown_send_outcome_is_not_resent` |
| 999 acknowledgement applied by group control number | Built | `receive` | `test_rcm.py` |
| 277CA acceptance or rejection by patient control number | Built | `receive` | `test_rcm.py` |
| 835 remittance, with CARC/RARC explained and work items | Built | `receive`, `carc.py` | `test_rcm.py`, `test_carc_groups` |
| Unmatched responses returned, never guessed | Built | `receive` | `test_timely_filing_and_unmatched_remittance` |
| **Replay safety:** the same 999/277CA/835 received twice is applied once | Built (18 Dec 2026) | `receive` / `us_inbound` | `test_the_same_835_received_twice_is_applied_once` |
| Corrected claim (frequency 7), appeal packet, write-off asked for by one signed-in person and approved by another | Built | `corrected_claim`, `appeal`, `close`, `approve_write_off`, `reject_write_off` | `test_appeal_packet_and_write_off_needs_second_person`, `test_signed_in_approvals.py` |
| 270/271 eligibility, 276/277 status inquiry | Built against the simulator | `check_eligibility`, `status_inquiry` | `test_eligibility_271_reading`, `test_silent_claims_and_status_inquiry` |
| FHIR write-back to an EHR | Bundle and queue built; no real EHR tested | `rcm/fhir.py`, `rcm/adapters.py` `FhirEhrAdapter` | `test_fhir_writeback_bundle_and_queue` |
| NCCI edits | Edit engine with a small synthetic fixture; no licensed NCCI tables are committed | `codingict` NCCI packs | `test_ncci.py` |

## Lifecycle states

The plan asks the system to keep these states apart. Here is how `UsClaims` stores each one.

| Plan state | Stored as | Set by |
|---|---|---|
| Created / validated | `ready` (validation runs at submit and blocks it) | `create`, `submit` |
| Approved | Coder sign-off on the encounter, before a claim exists | review queue |
| Submitted | `submitted` | `submit` |
| Accepted | `accepted` (999 A) or `rejected_999` | `receive` |
| Acknowledged | `acknowledged` (277CA A1) or `rejected_277` | `receive` |
| Paid / partially paid / denied | `paid`, `partially_paid`, `denied` (835) | `receive` |
| Corrected | `corrected` (replaced by a frequency-7 claim) | `corrected_claim` |
| Appealed | `appealed` | `appeal` |
| Closed | `closed`, `written_off` | `close` (closed, or a write-off request), then `approve_write_off` by a second person |

`submitted` never implies `paid`, and a 999 acceptance never sets a payment.

## Simulator scenarios

`paid`, `deductible`, `denied_coding` (CO-11), `denied_auth` (CO-197), `denied_necessity` (CO-50), `bundled` (CO-97),
`rejected_999`, `rejected_277`. Each scenario has a test or a showcase case.

## Not yet done (needed for the exit condition)

1. Choose a clearinghouse and get access to its test environment. **This costs money and needs the owner's decision.**
2. Run its conformance files (837P, and 837I if institutional claims are in scope) and record each 999 and 277CA it returns.
3. Map its real response variants into `responses.parse`. The simulator covers only the shapes listed above.
4. Build 837I if institutional claims are in scope.
5. Load licensed code sets (CPT, NCCI) under the owner's licence. None are in this public repository.

Until steps 1–3 are done, the product must not claim clearinghouse readiness.
