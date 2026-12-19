# Backlog (from Blueprint v2 and the Optum benchmark, 17 Dec 2026)

Status key: **Done** built and tested on synthetic data. **Open** not started. **Partial** some of it exists.
Everything measured so far is synthetic. Nothing here claims real-world accuracy.

## Build items

| # | Item | Ref | Status |
|---|---|---|---|
| 1 | Blueprint scenarios T-001..T-015 each have a test | App. B | **Done** (`test_blueprint_scenarios.py`, `test_blueprint_gaps.py`) |
| 2 | India payable estimate: room cap, proportionate deduction, sub-limits, co-pay, sum insured, every step shown | §26.2 | **Done**, `policy.py`, `POST /intake/policy-calc`, demo `data/demo/policy_1.json` |
| 3 | Policy catalogue UI: author, version and approve policies (rules are JSON today) | §24 `:PolicyRule` | Open |
| 4 | Documentation query (CDI) workflow: draft, send, answer, resume (UI-05) | §4, Optum Integrity One | **Done** (`queries.py`, queue "Queries" tab; reply becomes a linked follow-up encounter) |
| 5 | STP report: coverage, selective risk, false-accept by risk tier | §14, §27 | **Done** (`stp.py`, metrics page panel, `/stp/{model}`); tier rule needs sign-off from coding governance |
| 6 | Drift monitoring and conformal prediction | §9, §12 | Open |
| 7 | Out-of-time and patient-level validation reports on real data | §14 | Open (needs real data) |
| 8 | Neptune loader and benchmark (graph is NetworkX today) | §24 | Open (needs a decision on AWS) |
| 9 | Tokenization vault, Presidio PHI detection, regional data planes | §23, §30 | Open |
| 10 | Layout-aware OCR (Docling / PaddleOCR) benchmarked on Indian and US documents | §23 | Open |
| 11 | NHCX / ABDM FHIR profiles for pre-auth, claim, discharge | §29 | Open (needs the official guide and sandbox) |
| 12 | X12 837I, HL7 v2, SFTP intake with malware scan | §29 | Partial: HL7 v2 (MDM, ORU), FHIR R4 and C-CDA are read, and another system can post them over HTTPS with its own key (item 79), and scans and files too (item 83; the malware scan runs when a scanner is configured). MLLP goes through a relay script (item 80). 837I and SFTP are open |
| 13 | LCD/NCD medical-necessity checks | §26.1 | Open |
| 14 | Modifier logic checked against documentation support | §26.1 | Partial (NCCI modifier indicators only) |
| 15 | Pre-bill claim completeness check (unbilled services, missing fields) | Optum Claims Manager | Partial (`missing` list on FHIR/X12) |
| 16 | Model registry, signed artifacts, shadow/canary, rollback | §16 | Partial (flow versions, shadow flow) |
| 17 | SBOM, dependency scanning, signed images | §15 | Partial: every CI run fails on a known vulnerability (pip-audit, npm audit) and, since 19 Dec, keeps a CycloneDX list of each service's packages for 90 days (`sbom-<commit>`). Open: the lists are of the CI environment, not read out of the deployed image; images are built by the host and not signed |
| 18 | Backup/restore drill with RTO/RPO written down | §16 | Partial. The drill ran with its database leg on 19 Dec 2026 (development machine, synthetic data; the restored copy compared row for row with the source), and the targets are written in `policies/business-continuity.md`. Open: backups are not scheduled and no off-platform store is chosen (owner); no drill on the production host; no restore time measured |
| 19 | Two-domain multi-tenant test in production, cross-tenant red-team set | §15.1 | Partial (T-007 passes locally) |
| 20 | Date-of-service-aware code sets (e.g. L30.81 and L30.89 valid from 2027-04-01) | §12 | Partly done: edition lookup by service date + /codeset/check; only FY2027 is loaded, FY2026 must be fetched |
| 21 | Better retrieval ranking, or pgvector with an embedding model | §8 | Partial (TF-IDF plus graph) |
| 22 | Upload screen for the bill extractor and policy calculator | UI | **Done** (`web/app/billing`) |
| 23 | Benchmark against a baseline before any "better than X" claim | Optum §8 | Open |
| 24 | Real-time eligibility, claim status, prior auth adapters | Optum Real | Open (`ELIGIBILITY_URL` seam) |
| 25 | Terraform and Kubernetes files applied once to a real subscription or cluster | docs/DEPLOY.md | Open (syntax checked only) |
| 26 | JEPA, DPO, GRPO R&D track | §10, §11 | Open, gated by design |
| 27 | Welcome page: looping demo video beside the headline | UI | Done (by the other bot: 75 s walkthrough filmed from the live app, loops, optional browser voice, shown in the film section under the ticker, not beside the headline). Re-filmed 18 Dec 2026 from the current app with the market set to India (98 s, `scripts/walkthrough/README.md`) |
| 28 | End-to-end call: note (+ bill) to claim and policy estimate, stops at a coder only when unsure (`POST /e2e/run`, `GET /e2e/{eid}`, `GET /policies`) | Product | Done (API + tests); no UI yet; eligibility still "not_configured"; policies are synthetic |
| 29 | AutoML zoo: Random Forest, Extra Trees, CatBoost beside logreg + transformer (`automl_zoo.py`) | ML | Experiment only. Random Forest measured: adds nothing (alone 0.18 dev claim match; blend weight 0). CatBoost MultiLogloss (287 labels) ran over 33 min on 1 CPU thread without finishing, so it is not practical here; Extra Trees not measured. Not wired into training |
| 30 | Self-training round (`selftrain.py`): consensus pseudo-labels + hard-case repeat + refit + frozen test + promotion gate | ML | Experiment only, not wired into the live loop. Synthetic round: claim accuracy 85.05% to 87.0%, automation 75.9% to 77.4%, pseudo-label precision 97.8% vs hidden gold, but auto-coded precision 97.87% < 98% so the gate REJECTED it. A stricter router margin (+0.5pt) did not fix it (automation fell to 34.5%). Real-data value unknown; transformer refit and small-LLM fine-tune need a GPU |
| 31 | Review report gaps (17 Dec): MultiCubeRAG as a separate service; graph interface with Neptune adapter; layout OCR; policy authoring lifecycle (draft, approve, effective-date, simulate, publish, rollback); outbox + signed webhooks; patient/site/time-split validation; evidence-correctness metric | Review | Open. Biggest first: real adjudicated data, then retrieval + graph interface |
| 32 | Validation harness, package 1 (`ml/codingict/validate/`): patient/site/time splits with leakage check, evidence correctness per code, risk-coverage per cohort; `GET /encounters/{eid}/evidence-check` | ML | Done (tests A1-A3). On 300 synthetic test notes: 98.1% of billed codes cite an affirmed span; 10 BMI (Z68) codes have no span because a rule derives them from vitals. Real accuracy still needs adjudicated data. Frozen-test runtime guard (A4) still open |
| 33 | Package 5, document intake (`ml/codingict/ingest/`, `POST /ingest/document`): type/size/extension checks, malware hook (clamd), write-once original by SHA-256, layout engine interface, transparent document classifier, canonical records with page provenance, route auto/human | Ingest | Done (tests D1-D4). Scans and images now use a layout engine: orientation fix, per-line boxes and confidence, 'Label: value' fields. Still no tables or word-level boxes; no malware scanner on Render (reported in every result) |
| 34 | Package 6, outbox (`ml/codingict/outbox/`, `POST /encounters/{eid}/send`, `/outbox`): durable queue, HMAC-signed requests with replay window, backoff, crash reclaim, dead letter, requeue | Claims | Done (tests O1-O4). Needs BILLING_WEBHOOK_URL and OUTBOX_SIGNING_SECRET on Render, and a receiver that honours Idempotency-Key |
| 35 | End-to-end run page (`/run`): upload note and bill files, run, check again after review; a completed run queues the claim for billing when configured, and a background worker sends it | UI | Done |
| 36 | Vision-LLM OCR engine (`ingest/llm_ocr.py`): Ollama (stays on your servers) or OpenRouter (off-site, needs explicit ALLOW_OFFSITE=1); engine `both` cross-checks against Tesseract and sends disagreements to a person; LLM-only readings always go to a person | Ingest | Done with a mocked model in tests; not run against a real vision model yet; off on Render by default |

## Needs the owner (not code)

| Item | Why |
|---|---|
| Decide whether GRPO auto-retraining stays on in production (`CODINGICT_AUTOLEARN_EVERY=50` in render.yaml); the review says do not productionise until labels and reward are validated; the promotion gate still applies |
| Try Microsoft sign-in once: on 19 Dec 2026 neither of the two Entra settings on Render held a Google value any more (checked by counting, no value read), but nobody has signed in with Microsoft since | A smoke test had found a Google secret in `AUTH_MICROSOFT_ENTRA_ID_ID` |
| Confirm the Render API deploy and run the live Excludes1 check (E11.9 + E10.9) | Last deploy not confirmed live |
| Reject test encounter `enc-5e93bb40eb` | Leftover synthetic note |
| New OpenRouter key before 24 Dec 2026 | Current key expires |
| First specialty, first design partners (one US BPO, one Indian TPA) | §20.1 |
| AMA CPT licence including AI terms; SNOMED CT affiliate licence | §31 |
| Real, de-identified, coder-adjudicated encounters | Needed for every real accuracy claim |
| Insurer policy schedules and a decision-authority agreement | §26.2 |
| A real `.sas7bdat`, a real `.sas` program, real Indian bills | Only synthetic files tested |
| Cloud choice: Neptune implies AWS; Terraform is written for Azure | Item 8 |
| **Mahi, 17 Dec 2026:** pick India in the Market dropdown (top of the menu) before an India demo | Menu still shows US and India screens |
| **Mahi:** add `SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`, `ALERT_FROM`, `ALERT_TO` on Render (API service) | Email alerts are listed but not sent until then |
| **Mahi:** confirm the TDS rate on hospital payments with finance; set `CODINGICT_TDS_PCT` on Render (default 10) | The app records TDS, it does not decide it |
| **Mahi:** confirm approval limits by role; set `CODINGICT_TPA_LIMITS` on Render (default: coder ₹1,00,000, team lead no limit) | Desk authority is the organisation's decision |
| **Mahi:** confirm the appeal window (default 30 days) with the first TPA/insurer partner | Contract or insurer rule, not a code default |
| **Mahi:** first India customer type (TPA, insurer or hospital) and one design partner | Handoff 11.1; decides integrations and authority model |
| **Mahi:** sandbox access for NHCX/ABDM, a bank or finance system for payment confirmation, and an insurer member lookup | Items 57, 65, 67 need real counterparts |
| **Mahi:** Mediclaim Check: legal view on IRDAI intermediary rules, DPDP consent, India hosting, payment gateway before charging ₹100/month | Item 60 |
| **Mahi:** run Showcase → Check everything before each client demo (LLM second opinion must be green) | Auto-coding needs the second opinion to agree |
| **Mahi:** decide whether a document removed by the retention sweep may be taken in again when the same file arrives later (item 89). Today an erased document is refused whatever the reason it was erased | A resubmission after the retention period is refused until this is decided; one erased at a patient's request should stay refused |

## Blueprint v4.0 and operating-process gaps (17 Dec 2026)

Source: *Autonomous Medical Coding & RCM Platform Blueprint v4.0* (RCM-ARCH-2026-V4) and the operating-process doc
(US and India flows, 21 patient cases). The blueprint's STP, handling-time and ROI figures are its targets, not our results.
Owner column: **A** = this bot (ingest, outbox, e2e, tpa, web run/showcase), **B** = other bot (validate, graphstore,
retrieval, policies, router/training), **O** = owner decision or purchase.

| # | Item | Market | Ref | Priority | Owner |
|---|---|---|---|---|---|
| 37 | Market setting per tenant (US or IN): code set, procedure codes, rule pack, claim format, time limits; UI shows only that market's screens | Both | Process doc | **Done for A** (`market.py`, `GET/POST /market`, admin card, menu follows, preflight line); B: load the rule pack named by `profile.rule_pack` (`in-default`, `us-default`) | A + B |
| 38 | WHO ICD-10 code set and India rule pack; PM-JAY/CGHS package-rate tables | IN | v4 §6.2 | First for IN | B |
| 39 | IRDAI timers: 1 h pre-auth, 3 h discharge, breach alerts and on-time % | IN | Process doc | **Done** (`tpa/clocks.py`, `/tpa/timeliness`, countdown on the cashless screen); alerts by message still open | A |
| 40 | Waiting-period and pre-existing-disease check at pre-auth (call existing policy rules, no edits to `policies/`) | IN | Process doc | **Done** (`tpa/eligibility.py`; approving over it needs a reason) | A |
| 41 | Claim-file checklist, missing-document letters, reminders; reimbursement-claim route | IN | Process doc | **Done**: checklist, letter, reminder list, settlement needs a complete file or a note (`tpa/documents.py`); reimbursement route (`POST /tpa/reimbursements`, no hour clock, assessed from bills); sending letters by email/SMS still open | A |
| 42 | Encounter assembly: merge documents of one visit, split multi-patient scans, patient-ID match, duplicate warning | Both | Process doc | **Done** (`ingest/assemble.py`, `POST /ingest/document?assemble=true`, `/ingest/cases`, Cases page); coding a whole case as one encounter still open | A |
| 43 | Work assignment and ageing, specialty queues; desk approval limit and must-sign list enforced | Both | Process doc | **Done for TPA** (assign/take, waiting hours, approval and settlement limits by role via `CODINGICT_TPA_LIMITS`); coding-queue assignment open | A |
| 44 | Lanes named green/yellow/red in UI; charge cap on auto-coding; 2-5% of auto-coded claims to QA weekly with agreement score | Both | v4 §4 | **QA sampling done** (`qa.py`, QA audit page: weekly blind sample of auto-coded and coder-finished claims, agreement with a Wilson lower bound, weakest families, results written to qa_audits.jsonl for router calibration; router cap done by B); lane names in the UI open | A + B |
| 45 | Calibrated gate: precision per code family from QA audits; LLM second opinion must agree before auto | Both | v4 §4 | High | B |
| 46 | Extraction schema: status confirmed/negated/hypothetical/family history, POA flag, char span, page box | US | v4 §3.2 | High | B (`validate/` evidence check) |
| 47 | Date-of-service code sets: valid_from/valid_to on codes, NCCI and Excludes1 edges; load FY2026; combination codes (E11.22) | US | v4 §3.1, item 20 | High | B (`graphstore/`) |
| 48 | Time-based E/M levels; borderline MDM level goes to yellow lane | US | v4 §3.4 | Medium | B |
| 49 | Clearinghouse sandbox adapter: send 837P, read 999/277CA; claim status for claims silent over 30 days | US | v4 §5 | **Done with a labelled simulator** (`rcm/`: complete 837P 005010X222A1 + structural validator with NPI check digit, outbox in the claims DB, adapter interface, 999/277CA reader); real clearinghouse adapter and 276/277 status for silent claims open (need an account) | A |
| 50 | 835 reader, CARC/RARC grouping (contractual / coding / medical necessity), denial queue, corrected claim (freq. 7), appeal packet from evidence spans | US | v4 §5 | **Done** (835 reader, CARC grouped into work with next steps, denial work list, frequency-7 corrected claim with REF*F8, appeal packet with chart evidence, close/write-off with a second approver, timely filing watch, US claims screen); RARC remarks open | A |
| 51 | Denials and QA results labelled by a person, then fed to learning | Both | Process doc | Medium | B |
| 52 | Audit bundle per sent claim: chart hash, model version, code-set snapshot, rule trace, coder, signed | Both | v4 §6.1 | **Done for US claims** (chart hash, codes, model, flow, rules, reviewer, file hash, bundle hash); signing with a key and India claims open | A |
| 53 | EHR write-back adapter (FHIR first) behind the outbox | US | v4 Tier 3 | **Done** (`rcm/fhir.py` transaction Bundle: Patient, Organization, Coverage, Claim with items and charges; queued in the claims DB; sent by `EHR_FHIR_URL`/`EHR_FHIR_TOKEN` when set, timeout = unknown); EHR-specific profiles open | A |
| 54 | Layout OCR tables and word-level boxes; Hindi and handwriting via vision engine | Both | v4 Tier 1 | **Hindi done** (eng+hin OCR, script detection, Hindi identity labels, Hindi pages go to a person); handwriting is detected and sent to a person, not read reliably; tables and word boxes open | A |
| 55 | Notifications (coder, team lead, hospital, patient); downtime fallback route | Both | Process doc | **Email alerts done** (`tpa/alerts.py`: due-soon/missed limits and document reminders, sent once, SMTP_* settings); SMS, hospital/patient messages and downtime fallback open | A |
| 56 | KPIs on Measure: clean-claim rate, DNFB days, coder handling time, external audit accuracy | Both | v4 §8 | **India desk done** (`/tpa/metrics`: pre-auth decision time, bill-to-settlement, IRDAI on-time, query/enhancement/denial rates, appeal overturns, payment failures, reconciled share); US KPIs wait for 835 | A |
| 57 | NHCX FHIR profiles and ABHA ID with consent artefacts | IN | v4 §6.2, item 11 | Medium | B |
| 58 | Payment to hospital, TDS, payment advice, reconciliation; investigation and grievance tracking | IN | Process doc | **Done**: payment, reconciliation, grievance; investigation queue (refer with reasons, findings, closed by someone other than the referrer as cleared/confirmed/inconclusive, settlement waits; suggested when 2+ risk indicators) | A |
| 59 | Code-set update calendar: test run and sign-off before 1 Oct (ICD-10-CM), 1 Jan (CPT), each NCCI quarter | Both | v4 §1 | High | B |

| 60 | Mediclaim Check: public policy-wording explainer for Indian buyers (`advisor/`), shares the policy engine | IN | Owner idea | **Done v1** (term finding with page and sentence, red flags, six admissions, tests); Hindi, policy compare, hosting, consent and payments open | A |

## Handoff review (CodingICT_Implementation_Handoff, 17 Dec 2026)

Gaps the handoff names that the backlog did not already cover. Owner: A = this bot, B = other bot, O = owner.

| # | Item | Handoff ref | Priority | Owner |
|---|---|---|---|---|
| 61 | docs/BASELINE_AUDIT.md: commit SHA, test/typecheck/build results, env vars, which modules use Postgres vs SQLite vs files, live smoke test | WP-00 | P0 | B |
| 62 | Canonical case model: one case ID across intake (Cases), coding encounter, e2e run, TPA claim, claim export and outbox; typed schemas with market, country, payer, product, service date, setting, tenant, organisation | WP-01, 5.1 | P0 | **Done** (schemas B; case registry and links A: US and India claims, corrected claims, Cases files, outbox messages; see CASE_IDENTITY_MIGRATION.md) |
| 63 | Organisation identity: hospitals, TPAs, insurers as verified organisations with memberships; replace the free-text `hospital:<name>` actor with an authenticated hospital user or service account | WP-02, 5.3 | P0 | **Done** (identity B; India desk wiring A: verified hospital users and service accounts act as themselves, hospital staff cannot decide their own claims, `CODINGICT_HOSPITAL_IDENTITY=verified` refuses desk-keyed hospital acts) |
| 64 | Transaction consistency: TPA claim state and outbox in one store (or a recoverable link); timeouts become "unknown, reconcile" | 5.4 | **Done for TPA** (outbox table in the claims database, written in the same transaction as the state change; idempotency keys; retries with backoff; timeout = unknown until a person resolves it). Since 18 Dec 2026 the store is in PostgreSQL when it is configured, every step is one transaction from its first read to its last write (two people cannot both approve, settle or pay), and a message is taken before it is sent (`test_tpa_claims_store.py`); coding-side outbox still a separate store | A |
| 65 | Payment instruction and payment confirmation as separate events; failed and returned payments; no double payment on retry | WP-05.6 | **Done** (instruct, confirm by UTR or bank statement, fail and re-instruct, one open instruction at a time, duplicate confirmation ignored); live bank/finance connector open | A |
| 66 | Denial letter with clause and evidence, appeal and grievance with deadlines, communication history | WP-05.7 | **Done** (letter with reason, clause, findings and review deadline; appeal decided by someone other than the denier; upheld or reopened; grievances logged); sending letters to the hospital/patient open | A |
| 67 | Policy coverage check at pre-auth: policy active on admission date, member matches, sum insured left | 9.2 #1-2 | **Done** (status, cover period, member, sum insured; missing values reported as not checked; failure needs a reason to approve); live insurer member lookup open | A |
| 68 | Enhancement keeps original and revised approvals separately with the delta and its documents | WP-05.3 | **Done** (approval history: asked, approved, previous, change, reason, documents, by; an enhancement cannot lower the approval) | A |
| 69 | Rule registry: effective dates, source, licence, author/reviewer/approver, status; no silent fallback to another market | 5.2 | P0 | B |
| 70 | Document corrections: before/after value and reviewer for every OCR fix; versioned extractions; retention and deletion | 5.5 | High | **Done** (`ingest/extractions.py`: every upload's reading stored as version 1; corrections make the next version with field, before, after, reason and reviewer, refused if the value changed meanwhile; `/ingest/corrections` lists them; erase one document with a reason (content and original removed, tombstone kept); retention sweep by `CODINGICT_EXTRACTION_RETENTION_DAYS`) |
| 71 | Security and privacy pack: threat model, data-flow inventory, PHI-safe logging check, retention/deletion, backup restore drill | WP-09 | P0 | B |
| 72 | Docs the handoff asks for: TARGET_ARCHITECTURE, API_CONTRACTS, OPERATIONS_RUNBOOK, SECURITY_AND_DATA_PROTECTION, VALIDATION_REPORT, RELEASE_READINESS | 12.4 | High | B (docs) |
| 78 | OCRia-nano (LlamaIndex) as a scan reader via LiteParse; default `ocria_check` cross-checks with Tesseract so cursive or poor readings go to a person | Both | Owner request | **Done in code**; weights pulled at image build (licence: free under the maker's revenue/funding threshold, commercial licence above); benchmark on real Indian bills and doctors' notes still needed | A |
| 73 | Europe: country-ready fields only; no country workflow until a launch country and partner are chosen | 4.3, WP-11 | P2 | O decides |
| 77 | US eligibility (270/271) and claim status (276/277) with a labelled sandbox; claims silent 30+ days listed | US | WP-06.6/8 | **Done** (`rcm/inquiry.py`); live payer connection open | A |
| 74 | Send denial letters, payment advice and missing-document letters to the hospital or patient (email first) | IN | Follow-up | **Done** (`tpa/letters.py`: denial, settlement with deductions, payment advice, missing documents; hospital/patient emails on the claim; each send logged); needs SMTP on Render; SMS open | A |
| 75 | Live bank/finance connector for payment instructions and confirmations | IN | WP-05.6 | Medium | A (needs owner's bank/finance partner) |
| 76 | Live insurer/TPA member and policy lookup at pre-auth | IN | WP-05.1 | Medium | A (needs partner API) |
| 79 | Other systems send documents: a key per sending system and one door, `POST /inbound/documents` (HL7 v2, FHIR R4, C-CDA over HTTPS); Connections page with the true state of each link; a person sends a finished claim to the billing system | Both | Owner request | **Done** (`integrations.py`, `inbound_api.py`, `/admin/connections`, `docs/INTEGRATION_GUIDE.md`); tested on synthetic messages, no customer system connected | A |
| 80 | HL7 v2 over MLLP (a listener or a small relay) for hospital networks without an interface engine | Both | Follow-up to 79 | **Done 19 Dec** as a relay the hospital runs (`scripts/integration/mllp_relay.py`, standard library: MLLP in, HTTPS out with the hospital's key, HL7 ACK back; `test_mllp_relay.py` runs sender, relay and the real door). Tested on synthetic messages only, with no hospital system. Open: TLS on the MLLP side, enhanced-mode acknowledgements, batches; the server itself does not listen for MLLP | A |
| 92 | The two sample senders followed a redirect: Python repeats a redirected POST as a GET at the new address with the key and without the document, and the script then reported the document as received | Both | Found 19 Dec | **Done 19 Dec** (`send_document.py`, `send_file.py` and the relay do not follow a redirect and report it; `test_integration_scripts.py`, `test_mllp_relay.py`) | A |
| 93 | A document received and not coded (inpatient, emergency, no note text) is listed on the Connections page with the reason, and nowhere else: it is in no coder's queue and its text is not kept | Both | Found 19 Dec | Open. The reply and the MLLP acknowledgement say so in words | O decides where such a document should go |
| 94 | The two films ended on "Many tools promise to code charts with no one involved. Before you trust one, ask three things", which pointed at other products, and one line said a sending system's key "can do one thing", which stopped being exact with item 81 | Both | Found 19 Dec | **Done 19 Dec:** the ending now describes this product (three design choices) and closes on a dated still saying where it stands (prototype, synthetic data only, not clinically validated, no hospital system connected); five lines spoken again, no new take (`scripts/walkthrough/README.md`). The screens in the films are as they were on 18 Dec | A |
| 95 | Review of 19 Dec's changes (PRs 59 to 66), two things found in the read-back of item 81: a system reading back a claim's codes was not in the read-access log, and the reason a message failed (which can name an error of this server) was given to the sending system | Both | Found 19 Dec | **Done 19 Dec:** the first time a key is given an encounter's final codes it is written to the read-access log as `system:<name>`; a failed message's reason is a fixed sentence for the sender (`test_inbound_door.py`, `test_access_log.py`); the read-back is flow F13 in `privacy.py` | A |
| 96 | A person's upload (`POST /ingest/document`) is read on the server's event loop: while a scan is being read (OCR can take a minute), the single API worker answers nothing else. The files door of item 83 already reads on a worker thread | Both | Found 19 Dec (older code) | Open. Small: run the reading on a worker thread, as the files door does | A |
| 97 | The web framework keeps every request body in memory, up to 16 MB, before any page or route code answers, whenever the gate (`proxy.ts`) runs. So a caller with no sign-in and no key can make the web service hold that much for each request it keeps open. Measured on the built app on 19 Dec: ten open requests of 16 MB to `/api/ingest/document` with no sign-in added 159 MB; ten of 12 MB to `/inbound/files` with no key added 129 MB; none was answered before its body ended. The limit was 10 MB before item 88 raised it | Both | Found 19 Dec | Open. Take `/api` and `/inbound` out of the gate's matcher (their route handlers check the session or the key themselves, before reading), lower the limit for pages, and check a key with the API before a file is read | O decides (it changes the gate) |
| 98 | The hash-chained logs (`assurance/store.py`) take a lock that is new for every write and read the whole file to find the last entry. Safe today only because one thread of one process writes each log; slow once a log is large | Both | Found 19 Dec (older code) | Open. One lock for each file; read the last entry from the end of the file | A |
| 81 | A program signing in to read results and queues back (service accounts with scopes); today results come back in the reply and as signed claims | Both | Follow-up to 79 | **Part done 19 Dec:** the key that sent a message reads back how it stands now, and the final codes once the claim is final (`GET /inbound/messages`, `test_inbound_door.py`, `scripts/integration/read_results.py`); its own messages only. Open: service accounts with scopes for reading queues or anything else; no push when a claim becomes final | A |
| 82 | Send finished claims by themselves once a billing address is set, off by default | Both | Follow-up to 79 | Small | O decides (it is an external submission) |
| 83 | A sending system posting scans and files (PDF, images), not only documents as messages | Both | Follow-up to 79 | **Done 19 Dec** (`POST /inbound/files` with the system's own key: the checks, the reading and the filing of an upload on the Cases page; filed once, in the key's workspace, with the system's name; no text in the reply or the record; `test_inbound_files.py`, `scripts/integration/send_file.py`). A file is filed, not coded. Tested on synthetic files; no customer system connected | A |
| 84 | Coding screens follow the market: under India they still say ICD-10-CM and show an E/M level; the WHO ICD-10 set is a starter subset | IN | Found 18 Dec | Medium | A (needs the WHO files from the owner) |
| 85 | A database backup the application's own login can take: under forced row-level security `pg_dump` refuses that login, and a managed database may give no other | Both | Found 18 Dec | **Done 19 Dec** (`codingict/backup.py`: every tenant read in one snapshot and checked against the database's own row counts; one-transaction restore that checks itself; `state_backup.sh` uses it for a bound login and keeps `pg_dump` otherwise; `test_backup.py`). Tables over about 230 MB are not counted exactly: use `pg_dump` with an unbound role there | A |
| 86 | In PostgreSQL the flow checkpoints (the saved state of a paused note, its text included), the case registry (`canonical_cases`, `case_events`, `case_links`), the document readings (`extractions`, `extraction_events`) and `users` are not under row-level security: the application's own queries keep tenants apart there, the database does not. On the hosted database that is 10 of 27 tables | Both | Found 19 Dec | **Done 19 Dec:** the case registry and the document readings are under the tenant policy on the `tenant` column they already had (`test_tenant_column_rls.py`); the three checkpoint tables got a `tenant_id` and the policy, and the saver's connections name the workspace's tenant (`test_checkpoint_rls.py`). `users`, the organisation and membership registers and `checkpoint_migrations` stay shared on purpose; the Preflight report's "Tenant isolation" line names any other table found outside the policy. Confirmed on the hosted database after the deploy: 25 of 27 tables under the policy, the other two shared on purpose | A |
| 87 | The hosted database runs PostgreSQL 18.7; CI tested on 16 only until 19 Dec | Both | Found 19 Dec | **Done 19 Dec** for the tests (`ml-postgres-18` runs the whole suite on `postgres:18`). Open: that job is not among the checks a merge requires; adding it is a repository setting, so the owner's | O |
| 88 | The web service passed on only the first 10 MB of an upload (a Next.js default), so a file of 10 to 12 MB reached the API with its end missing: a scan was refused as damaged, a text file was read short | Both | Found 19 Dec | **Done 19 Dec** (`web/lib/body.ts`, `web/lib/limits.ts`, `web/next.config.ts`; `scripts/smoke_uploads.py` in the `web-smoke` job) | A |
| 89 | An erased document came back when the same file was uploaded again: the original was stored again, its reading still said "erased", and the retention sweep never removed the copy | Both | Found 19 Dec | **Done 19 Dec** (`ingest_api.refuse_erased`: refused with 409 before anything is stored or read; `test_extractions.py`). Whether a document removed by the retention sweep may come back is the owner's decision; today it may not | A, then O |
| 90 | A Word file (a zip archive) of 12 MB could declare gigabytes, all read into memory on opening | Both | Found 19 Dec | **Done 19 Dec** (`intake.sniff` refuses one that unpacks to more than 48 MB or whose text is larger than 12 MB; `test_inbound_files.py`) | A |
| 91 | The name of an uploaded file was sent in the address and written whole to the API's request log | Both | Found 19 Dec | **Done 19 Dec** (the request log drops query strings, `logsafe.drop_query`; uploads send the name in `X-File-Name`; `test_logsafe.py`, `test_assemble.py`). Logs from before hold the old addresses | A |

### Owner decisions added by v4

| Item | Why |
|---|---|
| Licensed DRG grouper (3M/Solventum, Optum or TruCode) | Inpatient DRG must not be hand-built |
| Clearinghouse account with a sandbox (for example Stedi, Waystar, Availity) | Needed for items 49-50 |
| US-only deployment region and BAA with the LLM provider for US clients | Data residency, v4 §6.1 |
| Offshore access policy (locked-down remote desktop, watermark, no copy/print) agreed with the client | v4 §6.1 |
| Which market the first client is in | Decides whether 39-41 or 49-50 come first |

### Suggested next batch for the other bot (B)

1. Item 47: date-keyed code sets and edges in `graphstore/`, FY2026 loaded, combination codes.
2. Item 46: the extraction schema with assertion status and POA, checked in `validate/evidence_check.py`.
3. Item 45 + router part of 44: per-family calibration and the charge cap.
4. Item 38: WHO ICD-10 code set and India rule pack in `policies/`, keyed by tenant market from item 37.

This bot (A) takes 37 (tenant field and UI), 39, 40, 42, then 49-50.
