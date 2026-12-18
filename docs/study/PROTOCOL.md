# M11 study protocol (template)

This is the protocol the clinical validation programme
([CLINICAL_VALIDATION_PROGRAM.md](../CLINICAL_VALIDATION_PROGRAM.md), Part A) is run under. It is ready for a data
partner. **No study has run yet, so no result exists.** Synthetic data is never counted as validation.

## Roles

| Role | Who | Sees |
|---|---|---|
| Partner study lead | The provider organisation or coding company | Everything; holds the gold set |
| Coders 1 and 2 | Two credentialed coders (CPC/CCS), not employed by CodingICT | The charts only |
| Adjudicator | A senior coder, independent of both coders | Both code sets; records a reason for each disagreement |
| CodingICT | The owner and engineers | The charts, then its own frozen predictions; the gold set only at scoring |

## Steps, in order

1. **Agreements.** A data-use agreement and a BAA are signed. The environment holding real charts is PHI-capable.
   The public demo is not.
2. **Sample.** The partner draws a stratified sample by specialty and visit complexity, at least 300 encounters
   per specialty to be reported, and de-identifies it.
3. **Gold set.** Coders 1 and 2 code each chart independently. The adjudicator settles every disagreement. The
   partner writes `gold.jsonl`, one line per encounter:
   `encounter_id, specialty, coder1_codes, coder2_codes, adjudicated_codes, adjudicated_em, disagreement_reason`.
   The partner computes its sha256 and keeps the file.
4. **Pre-registration.** Both sides fill in and sign [prereg.template.json](prereg.template.json). It records the
   split hash, the model fingerprint, the specialties, the primary bar (judged on the lower 95% bound), the
   selective-risk ceiling and the dates. It is dated **before** the predictions are frozen.
5. **Predictions.** CodingICT codes the charts (note text only, no gold), with the pre-registered model. It writes
   `predictions.jsonl`: `encounter_id, codes, em, automated, model_fingerprint`. The file is sent to the partner
   and is not changed afterwards.
6. **Scoring.** The partner runs:

   ```
   python -m codingict.validate.study --prereg prereg.json --gold gold.jsonl --pred predictions.jsonl --out result.json
   ```

   The script refuses to score when the gold file is not the frozen split, a prediction comes from another
   model, the pre-registration is dated after the predictions, or an encounter is missing or duplicated.
7. **Report.** The write-up includes:
   - the result file and inter-coder agreement (exact match and Cohen's kappa per code family);
   - 95% intervals per specialty and per code family;
   - the failures.

   A result below the bar is reported as it is.

## What the script reports

| Endpoint | How |
|---|---|
| Claim exact match (primary) | Billable codes and E/M equal the adjudicated set; Wilson 95% interval |
| Code precision and recall | Micro, with an encounter-level bootstrap 95% interval (codes cluster by chart) |
| E/M agreement | Where the gold set has an E/M level |
| Automation rate and false-accept rate | Automated claims that were not an exact match; the ceiling is met when the upper 95% bound is at or below it |
| Inter-coder agreement | The two coders before adjudication: the ceiling for any system |

The script does not score evidence-span correctness or documentation-query precision. Those need span-level
gold labels, and the protocol adds them only if the partner's coders mark spans.

## Comparison with other systems

A comparison with XpertDox or any other vendor is made only on the same adjudicated cases, scored by this script,
under the same pre-registration.
