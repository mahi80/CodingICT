# Autonomous coding design

How a clinical document becomes a coded claim, which parts decide what, and what is built. Plan §6, Milestone 4.
Status as of 18 December 2026. Every result below comes from synthetic notes; no accuracy is claimed.

## The path of one document

| Step | What happens | Code | Built |
|---|---|---|---|
| 1 Intake | File type, size and malware checks; the original stored once by its hash | `ingest/secure.py`, `intake.py` | Yes |
| 2 Reading | Text and layout (Tesseract, OCRia-nano cross-checked, optional vision model); Hindi and handwriting flagged | `ingest/` | Yes |
| 3 Versioned reading | The reading stored as version 1; corrections make new versions with before, after, reason and reviewer | `ingest/extractions.py` | Yes |
| 4 Case | Pages filed with the right patient (hospital ID, ABHA, name and admission date) and joined to a canonical case | `ingest/assemble.py`, `case_registry.py` | Yes |
| 5 Facts and candidates | Label-attention transformer and TF-IDF propose clinical concepts with evidence spans | `models/`, `flow.py` | Yes |
| 6 Rules | Guideline rules turn concepts into codes: combination codes, Excludes1, integral symptoms, BMI, laterality | `rules.py` | Yes |
| 7 E/M level | Office E/M by medical decision making | `mdm.py` | Yes |
| 8 Claim edits | Code set by date of service, NCCI pairs (operator-supplied data), payer edits | `edits.py`, `codeset.py`, `ncci.py` | Yes; NCCI data needs a licence |
| 9 Router | Claim-level score decides auto or review against a calibrated threshold | `router.py` | Yes |
| 10 Second opinion | An LLM audits codes and E/M; its objections are checked by cited rules | `llm.py`, `intelligence/verifier.py` | Yes |
| 11 Second look | Typed plan of checks: code validity, evidence, documentation gaps, objections; decision state | `intelligence/orchestrator.py` | Yes, read-only |
| 12 Review | A coder approves, corrects with a reason, or sends a provider query | `graph.py`, `queries.py` | Yes |
| 13 Claim | Finalized claim to 837P, FHIR or the billing webhook through the outbox | `claimout.py`, `outbox/`, `rcm/` | Yes |

## What decides

| Decision | Made by | Never made by |
|---|---|---|
| A code is valid on the date | The official code set for that fiscal year | A model |
| A code is supported | The evidence check over the cited text (negated, historical, family, uncertain) | A model's confidence alone |
| A claim may skip review | Router score above the calibrated threshold, no hard rule flag, LLM agreement or every objection rejected by a rule | The LLM alone |
| A documentation query is needed | Documentation-gap rules | |
| A code is changed | A coder, with a reason | The second opinion or the second look |
| A correction becomes training data | Only reasons marked trainable, then the promotion gate | Every override automatically |

## Clinical distinctions

| Distinction | How it is handled |
|---|---|
| Confirmed vs suspected | Uncertain wording (probable, possible, suspected, rule out, likely, ...) is not coded as a diagnosis in outpatient coding (Guidelines IV.H); the evidence check marks it, the verifier rejects LLM suggestions built on it, and the gap detector drafts a status query |
| Negated, historical, family | The evidence check refuses such text as support |
| Symptoms integral to a diagnosis | Rule R10 drops them (Guidelines I.B.5) |
| Laterality | Rule R11 and the gap detector query when a site has no side |
| Conflicting diagnoses | The gap detector flags pairs such as type 1 and type 2 diabetes, or I10 with I11/I12 |
| Specificity | Unspecified codes with documented alternatives: a query for heart failure, CKD, atrial fibrillation, depression, diabetes, COPD and asthma; advice for the rest |

## Provider queries

Drafted by the gap detector, never sent by it. Each draft lists the documented facts, asks one question, offers every
clinically reasonable answer plus "Other" and "Clinically undetermined", and says that it suggests no answer. It
mentions no payment. The provider's reply becomes a dated addendum through the query flow; the original note is never
edited.

## The second look on the review screen

The review screen has a Second look panel. It runs the checks for that encounter, shows the decision state, what each
check found, and copyable query drafts. It is labelled as a recommendation and changes nothing.

## Limits

- The code catalogue the models know is 303 outpatient ICD-10-CM codes; CPT is limited to E/M without an AMA licence.
- No ICD-10-PCS, no inpatient (DRG) coding.
- Every accuracy figure comes from synthetic notes. Milestone 4's exit condition needs independently adjudicated,
  de-identified cases, double-coded by certified coders, which do not exist yet.
- The gap detector's rules are deliberately few; each new rule needs a source and a test.
