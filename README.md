# CodingICT

**Autonomous outpatient medical coding you can see inside.** CodingICT reads a
clinical note and produces the claim: ICD-10-CM diagnosis codes and the
office E/M level. Every code links to the words that support it. An AutoML
router auto-codes a claim only when it can meet a precision target; anything
uncertain or conflicting goes to a human coder. Coder reviews then train the
model further through reinforcement learning (GRPO), behind a gate that blocks
regressions.

### ▶ Watch the intro (two films, about 2 minutes each)

**India**

https://github.com/user-attachments/assets/9f194f1f-7903-4743-aedc-23da25007111

**United States**

https://github.com/user-attachments/assets/92be28ef-9475-4a98-b443-415927311a04

*Both films have sound and captions. They also play side by side on the app's landing page: India ([`web/public/walkthrough.mp4`](web/public/walkthrough.mp4)) and the United States ([`web/public/walkthrough-us.mp4`](web/public/walkthrough-us.mp4)). Each shows the market's own screens, another system sending a note in with its own key and the finished claim going out signed, three design choices (every code shows why it was chosen, a person decides when the machine is unsure, the rules are yours to change), and ends on where the product stands: a working prototype, on synthetic data only, not clinically validated, with no hospital system connected. Filmed on 18 Dec 2026 from a production build, with no accuracy claim and no comparison with any other product; the ending was reworded on 19 Dec 2026; how they were made is in [`scripts/walkthrough/README.md`](scripts/walkthrough/README.md). Connecting your own systems: [`docs/INTEGRATION_GUIDE.md`](docs/INTEGRATION_GUIDE.md).*

### 📄 Run the demo yourself

[**CodingICT Demo Guide (PDF, 2 pages)**](docs/CodingICT_Demo_Guide.pdf): what to set up before a meeting, a
15-step run through the Showcase, the review ladder (coder, team lead, physician) and the India cashless desk, what
to do when a message appears, and what is not built yet. All data on the hosted site is synthetic.

* **Neuro-symbolic pipeline**: a label-wise-attention transformer (PyTorch, optional JEPA pretraining) and a TF-IDF model extract clinical concepts; ICD-10-CM guideline rules and MDM rules turn them into billable codes and the E/M level.
* **AutoML everywhere**: the extractor blend, decision threshold, router model family (logistic regression, random forest, extra trees, HistGradientBoosting, LightGBM, MLP) and router threshold are all chosen on held-out data.
* **Human in the loop**: drag-and-drop flows compile to **LangGraph** graphs that pause at a review node and resume when a coder approves or corrects the claim.
* **Cognitive checks**: an optional LLM second opinion (OpenRouter or local **Ollama**) and a transformer/TF-IDF discrepancy gate; the LLM also drafts compliant clinician queries.
* **Learns from feedback**: GRPO fine-tunes the concept model on reviewed claims; a new version replaces the champion only if it is no worse on held-out data.
* **Bring your data**: upload labeled notes (CSV / JSON / JSONL) on the Data page and train. No code.
* **Decision safety** (from the platform blueprint): graded hard/soft validation findings, ConText-style assertion checks (negated, historical, family, uncertain), out-of-distribution and prompt-injection stops, calibrated router (ECE, Brier, selective risk), versions recorded with every decision, an append-only audit log, governed feedback and idempotent claim hand-off. See [docs/BLUEPRINT.md](docs/BLUEPRINT.md) for the section-by-section traceability matrix.
* **Pre-bill claim edits** (after an Optum benchmark): a versioned, deterministic edit engine judges whether a claim can be billed as built: Excludes1, secondary-only codes, integral symptoms, specificity, age, new vs established, E/M support, and code-set validity on the date of service. Each edit has a source, an effective-date window and a payer scope. Packs are content-hashed and recorded with each decision, and any past claim can be replayed against today's packs. `POST /edits/check` is a model-free claim pre-check.
* **Autonomy you control**: set any router to *shadow*. A coder confirms every claim while the router's would-be decisions are recorded, and the Learning page shows agreement with a 95% lower bound, so automation is switched on only where it has been earned. See [docs/COMPETITIVE.md](docs/COMPETITIVE.md).
* **Approval-only access**: Google or Microsoft sign-in; an admin approves each person. Deploys to Render with one Blueprint.

> The bundled model is trained on **synthetic** notes from `ml/codingict/synth.py`, and the gold codes come from the same rule engine the pipeline uses. Numbers below show the system works end to end; they are not a claim about accuracy on real clinical notes. Do not put real PHI into a demo deployment.

## Results on the synthetic test set

Held-out test set: 2,000 synthetic encounters (7 specialties, 303 ICD-10-CM codes; 287 concept labels). Nothing was tuned on it.

| Approach | Claim codes micro-F1 | Claim exact match |
|---|---|---|
| TF-IDF predicting final codes directly | 87.2% | 62.0% |
| Transformer concepts + guideline rules | 89.7% | 65.4% |
| TF-IDF concepts + guideline rules | 88.0% | 63.9% |
| **AutoML ensemble + guideline rules** (shipped) | **96.7%** | **85.9%** |

| Pipeline | |
|---|---|
| E/M level accuracy | 98.6% |
| Whole-claim accuracy (codes and E/M) | 85.1% |
| Auto-coded without a human (target precision 98.0%) | **75.9%** |
| Accuracy of auto-coded claims | **98.1%** |
| Wrong claims that were sent to review | 90.3% |
| Selective risk (wrong among auto-coded) | 1.9% |
| Router calibration | ECE 2.0%, Brier 0.028 |
| Router model chosen by AutoML | hist_gradient_boosting (from 6 candidates) |
| Unsupported / missed codes | 2.27% / 4.34% of billed / gold codes |
| Predicted claims the core edits would deny | 0.40% (37.5% of them were wrong claims; the rest hit contradictory synthetic labels) |
| Gold claims the core edits would deny | 0.45% (the generator's label noise, type 1 + type 2 diabetes) |

What these show: guideline rules on top of concept extraction beat predicting billing codes directly (exact match 62.0% → 85.9%), and the router meets its precision target on unseen data. On these templated synthetic notes the TF-IDF and from-scratch transformer extractors are close (concept micro-F1 88.4% vs 89.7%), so AutoML gave the transformer a blend weight of 0.25 at a decision threshold of 0.25; the transformer also provides the evidence highlighting. Real notes, which are longer and less regular, are where a pretrained transformer encoder is expected to win; `models/transformer.py` is written so that swapping in one changes a single class.

One catalog code (I13.0) had no examples in the 2,000-note test split, so per-code precision/recall is reported for the other 302 codes in `artifacts/models/synthetic-v1/report.json` under `per_code` (sorted by test support). 223 of 302 codes had precision 1.00; 22 were below 0.90 and 4 below 0.80.

Full report: `artifacts/models/synthetic-v1/report.json`, or the **Model metrics** page.

Other experiments (also synthetic):

| Experiment | Result |
|---|---|
| LLM second opinion, Llama 3.3 70B via OpenRouter, 20 claims (`experiments/llm_audit.py`) | Caught 10 / 10 claims with an added undocumented code, but rejected 5 / 10 correct claims. Useful as a strict audit on a sampled or high-risk path; too conservative to sit on every claim |
| GRPO on 600 simulated coder reviews of unseen notes (`experiments/grpo_feedback.py`, 3 epochs, 56-code catalog before the 303-code expansion) | Promotion gate passed. Whole-claim accuracy unchanged at 97.2 % (test) and 96.6 % (held-out feedback); automation rose from 45.6 % to 58.2 % with auto-coded accuracy 98.3 % (target 98 %). The fine-tuned transformer gives the router cleaner agreement signals, so more claims clear the bar |

## How it fits together

```mermaid
flowchart LR
  N[Clinical note or upload] --> I[Ingest: OCR, extraction, versioned corrections]
  I --> C[Coding: models, rules, MDM, AutoML router]
  C --> V[Second look: tool registry, evidence check, documentation gaps, verifier V1-V6]
  V -->|confident and verified| A[Auto-coded]
  V -->|anything uncertain| H[Coder review]
  A & H --> K[Canonical case per tenant]
  K --> US[US claims: 837P, 999, 277CA, 835, denials, appeals]
  K --> IN[India TPA: cashless, reimbursement, clocks, settlement, reconciliation]
  H --> L[Coder feedback, GRPO behind a regression gate]
```

| Module (`ml/codingict/`) | Responsibility |
|---|---|
| `ingest/` | Read documents, extract fields, keep each correction as a new version |
| `pipeline`, `router`, `rules`, `mdm` | Propose codes and the E/M level; decide auto-code or review |
| `intelligence/` | Tool registry with permissions, traces, verifier, decision engine, documentation gaps |
| `retrieval/`, `graphstore/`, `policies/` | Guideline and policy evidence; payer policy registry |
| `case_registry`, `memberships`, `identity_guard` | One case id per tenant, tenant directory, startup safety checks |
| `rcm/` | US claims from a coded encounter to payment |
| `tpa/` | India cashless and reimbursement claims from pre-auth to payment |
| `market` | Keeps US and India apart: each tenant sees only its market's claim endpoints |

**Stack:** FastAPI, LangGraph, scikit-learn and PyTorch on the backend; Next.js 16 on the web; SQLite or PostgreSQL;
deployed on Render. The optional LLM second opinion runs through OpenRouter, and only synthetic data is sent to it.

**Markets:** a tenant is either US or India. US tenants get `/rcm/*` (X12 claims); India tenants get `/tpa/*` (TPA desk).
A request to the other market's claim endpoints is refused with 403.

**Status:** milestones 0–2 meet their exit conditions; 3–18 do not yet, and no capability is past L3 (built and tested on
synthetic data). The next priorities are clinical validation, Intelligence Assurance, real-world integrations and
enterprise security, ahead of new AI features. See [docs/ROADMAP.md](docs/ROADMAP.md) and
[docs/COMPETITIVE_GAP_ANALYSIS.md](docs/COMPETITIVE_GAP_ANALYSIS.md).

| Area | Document |
|---|---|
| What is built, per milestone | [IMPLEMENTATION_STATUS](docs/IMPLEMENTATION_STATUS.md), [ROADMAP](docs/ROADMAP.md) |
| Gap against competitive readiness, and how superiority would be measured | [COMPETITIVE_GAP_ANALYSIS](docs/COMPETITIVE_GAP_ANALYSIS.md) |
| Specialties, care settings, code sets by date; HCC and quality measures | [SPECIALTY_CODING_COVERAGE](docs/SPECIALTY_CODING_COVERAGE.md) |
| Independent validation study and Intelligence Assurance | [CLINICAL_VALIDATION_PROGRAM](docs/CLINICAL_VALIDATION_PROGRAM.md) |
| FHIR, HL7 v2, C-CDA, X12, API, batch and RPA | [EHR_INTEGRATION_STRATEGY](docs/EHR_INTEGRATION_STRATEGY.md) |
| HIPAA, SOC 2, ISO 27001, business continuity | [ENTERPRISE_COMPLIANCE_ROADMAP](docs/ENTERPRISE_COMPLIANCE_ROADMAP.md), [SECURITY_AND_GOVERNANCE](docs/SECURITY_AND_GOVERNANCE.md) |
| Denial prediction, underpayment, A/R, charge recovery | [REVENUE_INTELLIGENCE_DESIGN](docs/REVENUE_INTELLIGENCE_DESIGN.md) |
| Customer configuration, onboarding, SLA, pricing, ROI | [CUSTOMER_ONBOARDING_AND_ROI](docs/CUSTOMER_ONBOARDING_AND_ROI.md) |
| Per market | [US_SANDBOX_VALIDATION](docs/US_SANDBOX_VALIDATION.md), [INDIA_TPA_VALIDATION](docs/INDIA_TPA_VALIDATION.md) |

**Known limitations**

- Every figure in this README is on synthetic data. Nothing has been validated on real charts or claims.
- The US claim cycle runs against CodingICT's own simulator, not a clearinghouse. 837I is not built.
- NHCX and ABHA are not built; no insurer, TPA or hospital interface is connected.
- No licensed code sets (CPT, SNOMED, NCCI tables) are in this public repository.
- The LLM second opinion varies from run to run; an objection no rule settles always goes to a coder.
- Coverage is outpatient office coding only: 303 ICD-10-CM codes in seven specialties and office E/M. No ED, facility,
  inpatient, HCC or quality measures.
- No EHR is connected; FHIR in, HL7 v2 and C-CDA are not built.
- No certification or independent security assessment (HIPAA, SOC 2, ISO 27001). The live demo must not receive real
  patient data.
- No competitive superiority is claimed. It would need comparable, independently measured accuracy, automation,
  denial, turnaround and cost results.
- The AI never approves, pays or submits on its own.

## Run it locally

```bash
# backend (Python 3.11+)
python -m venv .venv && . .venv/bin/activate
pip install -e "ml[dev]"
cd ml && uvicorn codingict.api:app --port 8000      # serves artifacts/models/synthetic-v1

# frontend (Node 22)
cd web && cp .env.example .env.local                  # AUTH_DISABLED=1 for local development
npm install && npm run dev                            # http://localhost:3000
```

Or `docker compose up` (set `AUTH_SECRET`, and the sign-in variables below, in your shell or a `.env` file).

**Keys and settings:** [`ml/.env.example`](ml/.env.example) lists every key the API reads and
[`web/.env.example`](web/.env.example) every key the web app reads, each marked `[SECRET]`, `[REQUIRED]` or `[OPTIONAL]`,
with where its value comes from. Only these examples are committed; real `.env` files are git-ignored. Deployed values
live in the Render dashboard (or AWS Secrets Manager, `infra/aws-ecs`).

Tests: `cd ml && pytest` (rules, MDM, pipeline, LangGraph pause/resume, flow validation, GRPO, LLM routing with a fake model, sign-in approval, backend token, the blueprint's Appendix B safety scenarios, claim edits with effective dates and replay, shadow mode, and several request threads at once). `cd web && npm run typecheck && npm run build`.

## Train on your own data

Upload on **Data & training**, or:

```bash
cd ml
python -m codingict.train --data my_notes.jsonl --out ../artifacts/models/my-v1 \
    [--jepa-epochs 5 --unlabeled more_notes.jsonl] [--feedback ../artifacts/feedback.jsonl]
```

Each record needs `text` and `codes` (ICD-10-CM list, or a `;`/`,` separated string in CSV). Optional: `em` (99202–99215), `concepts` (pre-rule labels), `specialty`, `id`. Splits are 2/3 train, 1/6 dev (all AutoML choices), 1/6 test (every reported number). At least 60 usable records are required; a few thousand are needed for useful numbers.

## Learning from coder feedback

Every claim a coder approves or corrects is appended to `artifacts/feedback.jsonl`. Start a GRPO run from the **Learning (RL)** page, or set `CODINGICT_AUTOLEARN_EVERY=50` to start one after every 50 new reviews. Manual run:

```bash
python -m codingict.rl --base ../artifacts/models/synthetic-v1 --feedback ../artifacts/feedback.jsonl \
    --out ../artifacts/models/synthetic-v1-rl1 --champion ../artifacts/champion.json
```

## LLM providers

| Variable | Meaning |
|---|---|
| `CODINGICT_LLM_PROVIDER` | `openrouter`, `ollama` or `none` (default) |
| `OPENROUTER_API_KEY`, `OPENROUTER_MODEL` | OpenRouter key (environment only, never in the repo) and model, default `meta-llama/llama-3.3-70b-instruct` |
| `OLLAMA_BASE_URL`, `OLLAMA_MODEL` | Local Ollama, default `http://127.0.0.1:11434` and `llama3.1:8b` |

OpenRouter sends note text to a third party; use Ollama (or a provider under a BAA) for real notes.

## Deploy on Render

1. Push this repository to GitHub.
2. Create OAuth apps:
   * **Google**: Google Cloud console → APIs & Services → Credentials → OAuth client ID (Web). Redirect URI `https://<your-web-service>.onrender.com/api/auth/callback/google`.
   * **Microsoft**: Azure portal → Microsoft Entra ID → App registrations → New registration, "Accounts in any organizational directory and personal Microsoft accounts". Redirect URI (Web) `https://<your-web-service>.onrender.com/api/auth/callback/microsoft-entra-id`. Create a client secret.
3. Render dashboard → **New → Blueprint** → choose the repository. `render.yaml` creates:
   * `codingict-api`: private Docker service (FastAPI, models, LangGraph) with a 5 GB disk for models, flows, coder feedback and training jobs.
   * `codingict-web`: Next.js web service with sign-in and the authenticated proxy.
4. Render asks for the values marked `sync: false`:

   | Variable | Service | Value |
   |---|---|---|
   | `DATABASE_URL` | api | the **Internal Database URL** of your existing Render PostgreSQL (same region as the API). Encounters, the audit log, sign-in approvals and paused review threads (LangGraph checkpoints) are stored there in schema `codingict`, created on first start. Leave empty to use SQLite on the disk |
   | `ADMIN_EMAILS` | api | the administrator who approves sign-ins |
   | `APPROVED_EMAILS` | api | people approved on first sign-in, e.g. a reviewer (comma separated) |
   | `OPENROUTER_API_KEY` | api | your OpenRouter key |
   | `AUTH_GOOGLE_ID`, `AUTH_GOOGLE_SECRET` | web | from step 2 |
   | `AUTH_MICROSOFT_ENTRA_ID_ID`, `AUTH_MICROSOFT_ENTRA_ID_SECRET` | web | from step 2 |

   `APPROVED_DOMAINS` is empty in `render.yaml`, so everyone waits for an admin; a domain entered for the API service on Render lets Google-verified addresses in it skip approval. `AUTH_SECRET` and `BACKEND_TOKEN` are generated by Render.
5. Open the web service URL. Anyone can sign in with Google or Microsoft, but only approved people get past the landing page. Admins see **Access approvals** in the sidebar with the number of people waiting.

Database: with `DATABASE_URL` set, nothing else needs configuring. CodingICT creates its own schema (`CODINGICT_DB_SCHEMA`, default `codingict`), so it can share a database that already holds other tables. It needs the right to create a schema; otherwise create it once and grant the user rights on it. Locally, `docker compose up` starts a Postgres container, and running without `DATABASE_URL` uses SQLite. The test suite passes on both (`DATABASE_URL=... pytest` gives every test its own schema).

Plans: the API uses `standard` (2 GB RAM) because PyTorch, the models and RL fine-tuning need it; private services and disks need a paid plan. The first API deploy builds a large image (CPU PyTorch) and takes several minutes.

## To do and who builds it

The backlog is in [docs/TODO.md](docs/TODO.md). The 17 Dec 2026 additions (items 37-59) come from the RCM blueprint v4.0 and the operating-process review: a US-or-India market setting per tenant, IRDAI 1-hour and 3-hour timers, encounter assembly, clearinghouse and 835 denial handling, date-of-service code sets and calibrated auto-coding. Each item names its owner: this bot for intake, outbox, end-to-end and the TPA screens; the other bot for validation, the graph store, retrieval, policies and the router.

## Repository

```
ml/codingict/     Python package: models, rules, MDM, AutoML, router, LangGraph flows, API, RL, LLM, users
ml/tests/         pytest suite
web/              Next.js 16 app: landing, workbench, flow editor, review queue, data, metrics, learning, admin
artifacts/models/ trained demo model (synthetic-v1)
experiments/      LLM audit and GRPO feedback experiments
scripts/integration/  a sender and a stand-in billing receiver, for connecting other systems (docs/INTEGRATION_GUIDE.md)
video/            narration script, frame renderer and ffmpeg assembly for the landing-page video
docs/             ARCHITECTURE.md, BLUEPRINT.md, COMPETITIVE.md, SCALING.md
render.yaml       Render Blueprint
```

The landing-page videos are generated: `scripts/walkthrough/record7.py` records `web/public/walkthrough.mp4` (India) and `web/public/walkthrough-us.mp4` (United States) from a production build of the real app, with voice-over and captions (see `scripts/walkthrough/README.md`). The older slideshow pipeline remains in `video/` (`node video/frames.js video/build/frames`, `python video/tts.py --out video/build/vo`, `python video/build.py --frames video/build/frames --vo video/build/vo --out web/public`).

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for how it works, [docs/BLUEPRINT.md](docs/BLUEPRINT.md) for what is built against the platform blueprint, [docs/COMPETITIVE.md](docs/COMPETITIVE.md) for positioning against Optum's public products and the claims this project does not make, and [docs/SCALING.md](docs/SCALING.md) for the path to production.
