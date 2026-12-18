# Revenue intelligence design

Addendum item 7: denial prediction, underpayment detection, A/R intelligence and evidence-backed charge recovery.
These belong to Milestone 8, which is evaluated on historical de-identified cases with verified outcomes. Everything
below runs on simulator data today, so no figure here is a measured revenue result.

## Principle

Revenue intelligence may only recover what the documentation supports. Every suggestion carries the note text, the
code-set rule, or the contract clause behind it. Suggestions go to a person and never change a claim by themselves.
"Optimising" codes beyond the documentation is out of scope; it is upcoding.

## 1. Denial prediction (pre-submission)

| | |
|---|---|
| Existing code | Deterministic pre-bill edits (`edits.py`, `ncci.py`, `x12.validate`), payer policy engine (`policies/`), documentation gaps (`intelligence/documentation.py`), CARC categories (`rcm/carc.py`) |
| Integration path | A `denial_risk` read tool in the intelligence registry. It runs in the second look before submit and feeds the decision engine as `NEEDS_POLICY_REVIEW` above a threshold |
| Maturity | L2: rules catch known causes; nothing predicts from history |
| Missing | A model trained on the customer's own 837 and 835 history (payer, CPT/ICD pairs, modifiers, provider, prior-auth flags → denial category); calibration; per-payer explanation |
| Dependencies | 12+ months of the customer's de-identified claims with remittances (M8 data); M13 clearinghouse feed |
| Acceptance criteria | On a time-split hold-out (train on earlier months, test on later), AUC and calibration reported per payer; at a working threshold, precision of flagged claims and share of actual denials caught; edits explain at least the top categories |
| Tests | Existing: `test_claim_edits.py`, `test_ncci.py`, `test_policy_engine.py`, `test_rcm.py`. New: time-split leakage test, calibration test |
| Production blockers | No historical data |
| Milestone | M8 |

## 2. Underpayment detection

| | |
|---|---|
| Existing code | 835 parsing with CARC/RARC explanations and paid, allowed and patient-responsibility amounts (`rcm/claims.py` `receive`, `rcm/carc.py`). India: package-rate tables and settlement arithmetic (`policies/india.py`, `tpa/claims.py`) |
| Integration path | An `expected_payment` calculator per claim line from a contract model (fee schedule, percent of Medicare, case rate, carve-outs, multiple-procedure reduction). On each 835, compare allowed with expected; a variance above a tolerance becomes a work item with the contract clause cited |
| Maturity | L1 for US (no contract model); L2 for India (package-rate arithmetic on demo tables) |
| Missing | Contract loader and versioning by effective date; Medicare fee schedule (public) as a reference; variance work queue; recovery tracking |
| Dependencies | Customer payer contracts (confidential); the customer's 835 history |
| Acceptance criteria | On historical remittances, flagged variances reviewed by the customer's contract analyst: precision ≥ an agreed bar; dollars confirmed recoverable reported separately from dollars flagged |
| Tests | Existing: `test_rcm.py` (835 application), `test_india_policy.py`. New: contract-pricing unit tests with worked examples |
| Production blockers | No contracts; no historical 835s |
| Milestone | M8 |

## 3. A/R intelligence

| | |
|---|---|
| Existing code | `rcm/claims.py` `metrics`: first-pass rate, denial dollars by category, ageing buckets (0–30, 31–60, 61–90, 90+), days to payment; `silent` (claims with no response) and `status_inquiry`; timely-filing clock. India: `tpa/metrics.py` desk metrics and ageing |
| Integration path | A work-list ranker. Each open claim gets an expected value (balance × probability of collection) and a deadline (timely filing, appeal window), and the A/R team works the highest first. The existing `work_items` are its inputs |
| Maturity | L2 |
| Missing | Collection-probability model; prioritised work list UI; payer follow-up cadence; trend reporting |
| Dependencies | Historical A/R with outcomes |
| Acceptance criteria | Backtest: working claims in the model's order recovers more dollars in the first N touches than the customer's current order, on held-out months |
| Tests | `test_rcm.py` (`test_silent_claims_and_status_inquiry`, timely filing), `test_tpa_claims.py` (`test_desk_metrics`) |
| Production blockers | No historical data |
| Milestone | M8 |

## 4. Evidence-backed charge recovery

| | |
|---|---|
| Existing code | `advisor.py` recommendations from model scores; `evidence_check`; MDM-based E/M levelling (`mdm.py`); the LLM second opinion's `missing_codes`, checked by verifier rules |
| Integration path | A `charge_recovery` read tool that lists, per finished encounter, codes or E/M elements the **note supports** but the claim lacks. Each item has a span, the guideline, and whether it changes payment. Low-risk items go to a coder queue, and post-bill items go through a corrected claim (frequency 7), which already exists |
| Maturity | L2 |
| Missing | A dollar value per item (needs the contract model); a post-bill audit sampling workflow; guardrails against items with no span |
| Dependencies | Contract model (item 2); M12 Intelligence Assurance sampling of accepted recoveries |
| Acceptance criteria | Every recovered item has a cited span; adjudicated precision of suggested items ≥ an agreed bar; zero accepted items later reversed in audit above a tolerance |
| Tests | Existing: `test_advisor.py`, `test_llm_verifier.py`, `test_rcm.py` (corrected claim). New: no-span suggestions refused |
| Production blockers | Compliance review of the workflow; no contract data |
| Milestone | M8, with M12 oversight |

## Metrics to report once data exists

- Initial denial rate.
- First-pass acceptance.
- Denial overturn rate.
- Days in A/R.
- Share of A/R over 90 days.
- Underpayment dollars confirmed and recovered.
- Charge-recovery dollars confirmed by audit.
- Cost to collect.

All of these are compared with the customer's own baseline period, measured the same way.
