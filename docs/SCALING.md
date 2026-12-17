# How I'd take this from demo to a production autonomous-coding platform

This plan is written from the point of view of the ML lead on an autonomous
outpatient coding product.

## 1. Data first: the moat is labeled encounters and coder corrections

* **Ingest**: EHR integrations (eClinicalWorks, athenahealth, Epic, NextGen) deliver notes, and PM systems deliver the billed codes and remits. Train on billed codes that were *not denied*; treat denials and coder edits as hard negatives.
* **Close the loop**: every `review.human` decision is already logged with what the model proposed and what the coder chose. That data is cheap, on-distribution and specialty-specific. Retrain weekly per specialty.
* **Label quality**: double-code a sample each week and track coder-to-coder agreement. The router can never be more precise than that ceiling.

## 2. Models

* **Encoder**: replace the from-scratch encoder with a pretrained clinical model (domain-adapted BERT/Longformer, or a small decoder LM fine-tuned for extraction). Keep the label-attention head, because it gives auditors evidence spans for free.
* **Long notes**: chunk by section, pool label attention across chunks, and weight Assessment & Plan above copied-forward history.
* **Rare codes**: retrieval over code descriptions (dual encoder) to propose candidates, and the classifier to verify them. That covers the long tail without a 70k-way softmax.
* **LLMs**: use them where they win, such as drafting provider queries, summarizing evidence for coders, and generating hard synthetic cases. Keep the final code decision in a calibrated, auditable path. The `llm.review` node is a strict second opinion: on 20 synthetic claims with Llama 3.3 70B it caught every claim with an added undocumented code but also rejected half of the correct ones, so it belongs on a sampled audit path or a high-risk branch, not on every claim.
* **Self-supervised pretraining**: JEPA on the client's unlabeled notes adapts the encoder to their templates before any labels exist. At scale, pretrain once per specialty on de-identified notes and fine-tune per client.
* **Learning from coders**: GRPO turns every review into a reward without needing token-level labels. Keep the promotion gate strict (held-out test set and held-out feedback must not drop), log every champion change, and roll back with one file (`champion.json`).

## 3. Autonomy is a calibration problem

* What matters is **accuracy on auto-coded claims at a given automation rate**, measured per specialty and per payer. Report it as a curve, not as one number.
* Calibrate the router threshold per specialty and per client. Ship conservatively, then lower the bar as measured precision holds.
* Hard stops (Excludes1 conflicts, laterality queries, new-patient E/M disputes, high-dollar procedures) always go to a person, whatever the score.
* Watch drift: feature distributions, unknown-token rate, router score histograms, and auto-coded denial rate (a lagging but true label).

## 4. Access and compliance

* Single sign-on with approval: only people an admin approves, or verified addresses in an approved domain, get in. Map roles (coder, auditor, admin) from the identity provider next.
* The API is private and only accepts calls signed by the web tier. Add per-client tenancy, audit logs of who saw which note, and encryption at rest before real PHI.

## 5. Guidelines as code

* Every rule has an ID, a guideline citation, unit tests and an effective date. The October ICD-10-CM and January CPT/HCPCS updates become pull requests with tests.
* Payer-specific edits (NCCI, LCD/NCD, modifier rules) belong in the same rules layer. Toggle them per flow and per client.

## 6. Platform

* Flows let client success teams express each client's policy ("always review behavioral health", "send cardiology over $X to a senior coder") with no engineering work.
* Run a new model version in **shadow mode** first: same flow, compare outcomes, then promote.
* Observability: per-node latency is already in the LangGraph trace. Add queue SLAs, coder throughput, and turnaround under 24 hours as an alert.
* Compliance: PHI stays in the client's tenancy, with BAAs, audit logs of every model and coder decision, and the option of on-prem inference.

## 7. Team (first 6 months)

| Role | Focus |
|---|---|
| ML engineers ×2–3 | encoders, long-document modeling, retrieval for rare codes |
| ML/platform engineer | training pipelines, model registry, shadow deploys, monitoring |
| Clinical coding SME (CPC/CCS) | guideline rules, gold sets, error taxonomy |
| Data engineer | EHR/PM ingestion, de-identification, label pipelines |

Milestones: per-specialty automation-vs-accuracy dashboards (month 1);
pretrained encoder + retrieval (month 2–3); weekly coder-feedback retraining
(month 3); two new specialties onboarded through flows alone (month 4–6).
