# Clinical validation programme and Intelligence Assurance

Priorities 1 and 2 of the addendum. Part A is how CodingICT's coding is measured on real charts by people who are not
us. Part B is Intelligence Assurance: a verification subsystem that is separate from the coding path and checks it
continuously. Until Part A has produced a result, every accuracy figure in this repository is on synthetic data and
says nothing about real charts.

## Part A. Clinical validation programme (M11)

### What exists

| Piece | Where | What it does | Tests |
|---|---|---|---|
| Frozen, leakage-safe splits | `ml/codingict/validate/splits.py` | Freezes a split; refuses training on a frozen test file; checks patient overlap | `test_validate_package.py`, `test_split_guard_wiring.py` |
| Adjudicated label import | `validate/adjudication.py` | Imports two-coder labels with disagreement reasons as provenance | `test_validate.py` |
| Span-level evidence scoring | `validate/evidence_check.py` | Scores evidence spans and finding sets | `test_validate.py` |
| Risk-coverage curves | `validate/riskcov.py` | Selective risk vs coverage, by cohort | `test_validate.py` |
| STP report | `stp.py` | Coverage, selective risk, false-accept rate per risk tier | `test_stp.py` |
| Blind QA re-code | `qa.py` | Weekly random sample; the auditor codes without seeing the system's codes | `test_qa.py` |
| Calibration from QA | `router.py` `calibrate_families` | Per-family thresholds only after enough audits | `test_calibrated_gate.py` |

Maturity: **L2.** The harness is there; no study has run, and no real chart has been coded.

### Study design

1. **Partner and data.** A provider organisation or coding company supplies de-identified outpatient charts
   (HIPAA Safe Harbor or Expert Determination), under a data-use agreement and a BAA. Synthetic data is never
   counted as validation.
2. **Sample.** Stratified by specialty and visit complexity. At least 300 encounters per specialty to be reported,
   which gives roughly ±3–5 percentage points on a claim-level rate near 90–95%. The sample is drawn and frozen
   before any model sees it.
3. **Gold standard.** Two credentialed coders (CPC/CCS), not employed by us, code each chart independently. A third
   senior coder adjudicates every disagreement and records the reason. Inter-coder agreement (claim exact match and
   Cohen's kappa per code family) is reported. It is the ceiling any system can be judged against.
4. **Blinding.** The coders never see CodingICT's output. CodingICT never sees the gold labels until scoring, which
   is run by a script the partner can rerun.
5. **Endpoints**
   - Primary: claim-level exact match of billable codes and E/M against gold.
   - Secondary: per-code precision and recall; E/M level agreement; automation rate at a pre-registered
     selective-risk ceiling (for example 2%); false-accept rate; evidence-span correctness; documentation-query
     precision (did the query ask about a real gap?).
6. **Pre-registration.** Thresholds, endpoints and analysis are written down and dated before scoring.
7. **Reporting.** 95% confidence intervals, per specialty and per code family, failures included. A result below the
   pre-registered bar is published internally as is.
8. **Repeat.** Each new model release that will be used on that partner's work is scored on a fresh hold-out
   (M9 shadow + promotion), never on the set it was tuned on.

### Acceptance criteria (M11 exit)

- One completed study on at least two specialties, run by an independent coding team, with the protocol,
  inter-coder agreement, endpoints and intervals written up.
- Scoring reproducible from the frozen split, the model fingerprint (`releases.py`) and the scoring script.

### Dependencies and blockers

- A data partner and agreements (DUA, BAA). **External; needs the owner.**
- Paid coders for the gold standard, unless the partner supplies them. **Costs money.**
- A PHI-capable environment: the public demo deployment must not receive real charts (see
  [ENTERPRISE_COMPLIANCE_ROADMAP.md](ENTERPRISE_COMPLIANCE_ROADMAP.md)).

## Part B. Intelligence Assurance (M12)

### Why separate

Today the checks that guard a decision run inside the same request that makes it:

- the router's gate;
- the safety assertions (`safety.py`);
- the verifier rules V1–V6 (`intelligence/verifier.py`);
- the evidence check.

That is necessary, but it is the system checking itself. Intelligence Assurance (IA) is a second line that the coding
path cannot switch off or influence. It has its own process, its own storage and its own reviewers. It samples
finished work, re-verifies it independently, watches for drift, and can stop automation.

### What exists to build on

| Piece | Where | Role in IA |
|---|---|---|
| Verifier rules V1–V6 | `intelligence/verifier.py` | Re-run independently on finished claims |
| Evidence check, assertion context | `intelligence/tools.py` `evidence_check`, `safety.py` | Re-check every auto-coded code's support |
| Traces | `intelligence/trace.py`, `/intelligence/traces` | The record IA audits |
| Blind QA | `qa.py` | The human sampling arm |
| Shadow and release gate | `releases.py` | IA evidence feeds approval and can trigger rollback |
| Showcase / preflight | `preflight.py` | Not IA; a demo readiness check |

### Design

- **Separate process.** An `assurance` worker reads finished encounters and claims through a **read-only** view. It
  writes only to its own store (`assurance.jsonl` per tenant, append-only, hash-chained). It shares no code path
  with the decision it checks except the reference data.
- **Checks on every auto-coded claim** (cheap, deterministic):
  - every code is valid on the date of service;
  - every code has a supporting span that is not negated, historical, family or uncertain;
  - combination and companion rules hold;
  - E/M level is consistent with the MDM elements found;
  - no code was added by a rule without its audit entry;
  - the LLM's objections were resolved by a cited rule or sent to a person.
- **Sampled human review.** The QA blind re-code, stratified so rare code families and new model versions are
  over-sampled. Agreement is tracked with Wilson lower bounds.
- **Monitors.**
  - Calibration: predicted vs observed error per code family.
  - Input drift: note length, specialty mix, unseen vocabulary.
  - Output drift: code-frequency shift against the release baseline.
  - Verifier firing rates.
  - LLM disagreement rate.
- **Authority.** When a monitor crosses its threshold, IA:
  1. moves the affected code family, or the whole tenant, from auto to review. For a family it raises the auto-code
     threshold above 1, the same mechanism `router.calibrate_families` uses for a family without enough audits. For a
     tenant it switches the flow's autonomy to `shadow`, where a coder confirms every claim;
  2. opens an incident;
  3. if the breach followed a release, proposes a rollback (`releases.rollback` still needs a person).
- **Reports.** A weekly assurance report per tenant: auto-coded volume, re-verified failures by rule, QA agreement,
  drift alerts, actions taken.

### Per-capability record

| | |
|---|---|
| Existing code and integration path | Pieces above, all inside the request path. Integration: a new `ml/codingict/assurance/` package run by the existing worker pattern (`outbox/worker.py` style), reading through `ws.view` / `ws.encounters` with a read-only DB role on PostgreSQL |
| Maturity | L2 |
| Missing | The separate worker and store, the monitors, the authority to demote a family, the weekly report, a read-only DB role |
| Dependencies | M9 releases (done); QA volume for the human arm; real traffic for drift baselines |
| Acceptance criteria | The coding path cannot write to the IA store (test with the DB role); every auto-coded claim re-verified within a set time; a seeded fault (for example a negated span coded) is caught and demotes the family in a test; weekly report generated |
| Tests | Existing: `test_orchestrator.py`, `test_llm_verifier.py`, `test_qa.py`, `test_releases.py`. New ones listed in the acceptance criteria |
| Production blockers | None to build it; it needs real traffic to be meaningful |
| Milestone | M12 |
