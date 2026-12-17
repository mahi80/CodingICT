# Competitive positioning: CodingICT and UnitedHealth Group / Optum

This note records what an Optum benchmark (a competitive-intelligence review of public Optum and
UnitedHealth Group material, December 2026) changed in CodingICT. It also lists the claims this
project does **not** make.

Optum facts below are as that review reports them from Optum's public product pages, API sheets and
UHG earnings remarks. Nothing here describes Optum's internal architecture, models or performance,
which are not public.

## What Optum offers (public positioning)

| Optum product | What it is publicly described as | Closest CodingICT piece |
|---|---|---|
| Integrity One | Middle-revenue-cycle platform: AI plus Clinical Language Intelligence automate documentation review, case identification and code assignment, with exception-based workflows. Covers coding, CDI and auditing. | Flows (router, validation gate, review queue), CDI query drafting |
| Clinical Language Intelligence (CLI) | Long-running clinical NLP/ML capability (ICD-10-CM/PCS, CPT, HCPCS, SNOMED, RxNorm) behind CAC, CDI and decision support | Label-attention transformer, TF-IDF, assertion status, guideline rules |
| Claims Manager | Provider-side pre-submission claim editing to prevent denials | **Pre-bill claim edits** (`edits.prebill`, `/edits/check`) |
| Claims Edit System | Payer-side edits against government, commercial and internal policy; managed rule content | Payer edit packs with effective dates and versions (illustrative only) |
| Optum Real | Real-time eligibility, claim pre-check, prior auth, claim status and document APIs (X12, FHIR) | Webhook output only; connectivity is roadmap |
| Agentic adjudication (Optum AI) | Publicly mentioned Medicaid engagement adjudicating complex claims "in seconds rather than days" | Not in scope; the LLM here is advisory only |

## What the benchmark changed in CodingICT

1. **Compete on the evidence-to-claim chain, not on code suggestions.** A coding suggestion is not
   enough: the claim must survive edits before it leaves. CodingICT now has a deterministic
   **pre-bill claim-edit engine** (`ml/codingict/edits.py`):
   - Every edit carries a source, a severity (`deny` = rejected as built; `review` = denial or audit
     risk), an effective-date window and a payer scope.
   - Packs are content-hashed. A decision records the pack versions it ran with, and
     `GET /encounters/{id}/edits/replay` re-runs today's packs on a past claim and reports what changed.
   - `POST /edits/check` is a model-free claim pre-check for any claim (provider-side use).
   - The core pack holds structural ICD-10-CM and E/M edits: Excludes1 pairs, secondary-only codes
     listed first, integral symptoms, unspecified-where-documented, adult-only codes, new versus
     established patient, high-level E/M support, and code-set validity on the date of service.
   - The two payer packs are **fictional**. They show scope and effective dating; real packs come from
     contracts and companion guides and need clinical and legal review.
2. **Autonomy the customer controls, earned on evidence.** Every router node has an
   `autonomy: auto | shadow` setting.
   - In shadow mode a coder confirms every claim while the router's would-be decision is recorded.
   - The Learning page reports coder agreement with a one-sided 95% Wilson lower bound, so autonomy is
     switched on for a cohort only when it has been earned.
   - The built-in flow *Pilot: shadow mode + pre-bill edits* is the starting configuration for a new
     customer.
3. **Clinical understanding kept separate from reimbursement logic.** Assertion status, evidence spans
   and guideline rules sit in their own layer. Edits never change what the note says; they judge
   whether a claim built from it can be billed.
4. **The evaluation protocol the benchmark asks for.** `report.json` and the metrics page now add:
   - unsupported-code rate and missed-code rate;
   - evidence coverage;
   - how often the core edits would deny predicted claims and gold claims.

   These sit next to the existing concept F1, claim exact match, calibration (ECE, Brier), coverage
   and selective risk, latency and automation.

### What the new metrics show (2,000 synthetic test notes)

| Metric | Value | Reading |
|---|---|---|
| Unsupported codes (billed, not in gold) | 0.42% | |
| Missed codes (in gold, not billed) | 0.42% | |
| Evidence coverage (model codes with a source span) | 100% | Attention always returns a span. This shows traceability, not that the span is right. |
| Predicted claims the core edits would deny | 0.45% | Every one matched the gold codes. |
| Gold claims the core edits would deny | 0.60% | The generator's 1% label noise and notes documenting both type 1 and type 2 diabetes. A real coder would query the provider. |

On synthetic data the edits catch documentation and labelling problems, not model errors. They
complement accuracy metrics rather than raise them.

## Claims this project does not make

- That CodingICT is more accurate than CLI, Integrity One or any Optum product. No comparison on
  representative data under a shared protocol exists. All numbers here are on synthetic notes.
- That any Optum product uses or lacks a particular model, graph database or orchestration framework.
- That the fictional payer packs reflect any real payer's policy.
- That public automation claims ("100% review automation", "seconds not days") describe typical
  production performance, Optum's or ours.

## Where a focused product could still differentiate

These are hypotheses to test with design partners, not facts:

- **Narrow, measurable wedge.** One specialty or chart type for one US RCM/BPO partner: evidence-linked
  coding plus pre-bill edits, measured on clean-claim rate, denial rate and coder minutes. This is
  stage 1 in the benchmark's roadmap.
- **Transparency as a product feature.** Every code has its evidence, every gate its reason, every
  decision its model, rule, safety and edit-pack versions, plus an append-only audit trail and replay.
- **Customer-controlled deployment and autonomy.** Bring-your-own labelled data (AutoML, no code), local
  LLM via Ollama, per-flow autonomy with shadow mode, and tenant-specific payer packs.
- **Payer-side and international workflows.** One example is Indian TPA itemised-bill adjudication. It
  is outside CodingICT today and would need its own data, policy expertise and legal review.

## Roadmap mapping (benchmark stages)

| Stage | Benchmark focus | CodingICT today |
|---|---|---|
| 1. US RCM wedge | One specialty, evidence-linked coding and pre-bill edits | Coding, edits, review queue, audit; synthetic data only |
| 2. India TPA wedge | Itemised bills, policy calculation | Not started |
| 3. Shared adjudication core | Assertion model, terminology graph, retrieval, rules, audit | Assertions, rules, edits, audit; no terminology graph or retrieval layer |
| 4. Controlled straight-through processing | Calibrated thresholds, false-accept targets, rollback | Router at a target precision, calibration, selective risk, shadow mode, promotion gate |
| 5. Real-time ecosystem | FHIR, X12, HL7, payer APIs | Idempotent webhook only |
| 6. Global expansion | Jurisdiction packs | Edit packs are the mechanism; only US demo content |

## Questions to ask a design partner first

1. Which coding and claim steps consume the most human minutes, by specialty and document type?
2. What share of cases are routine, ambiguous, incomplete, high-value or disputed?
3. Which codes, edits and policy rules are authoritative for each payer, product and date of service?
4. Who has authority to approve, deny, adjust or submit a claim?
5. What evidence must accompany every code, edit and claim decision?
6. Which APIs, file formats, portals and acknowledgement workflows must be integrated?
7. Which error classes are unacceptable for straight-through processing?
8. What baseline metrics and control group will demonstrate economic value?
