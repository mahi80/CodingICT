# Roadmap

Milestones from the comprehensive implementation plan and the competitive-readiness addendum, with where each one
stands on 18 Dec 2026. "Exit met" means the milestone's own exit condition is met, not just that code exists. All
measurements so far are on synthetic data. Maturity levels (L0–L5) are defined in
[COMPETITIVE_GAP_ANALYSIS.md](COMPETITIVE_GAP_ANALYSIS.md).

## Priority (from the addendum)

These four workstreams come before any further AI features:

1. Clinical validation programme (M11).
2. Intelligence Assurance (M12).
3. Real-world integrations (M13, with M6 and M7).
4. Enterprise security and compliance (M14).

## Plan milestones

| # | Milestone | Built | Exit condition | Exit met | What unblocks it |
|---|---|---|---|---|---|
| 0 | Re-baseline | CI green on SQLite and PostgreSQL; status audit | Reproducible baseline | **Yes** | n/a |
| 1 | Security and canonical case | Startup guard, tenant isolation on every case query, membership directory, market separation, case registry | Isolation tests pass | **Yes** (tests); membership mode off on live | Owner turns on `TENANT_SOURCE=membership` when tenants exist |
| 2 | Intelligence orchestrator | Intent understanding and context resolution from records (§4.1–4.2), tool registry with permissions and approval, traces, verifier V1–V6, decision engine, second look on the review screen, LLM planner with the fixed plan as floor | Deterministic tools traced and verified | **Yes** | n/a (planner on live since 18 Dec 2026) |
| 3 | MultiCubeRAG v2 | Retrieval tools, evaluation harness | Retrieval evaluation on a labelled set | Partly; see `RAG_EVALUATION.md` | A labelled set from real guidelines |
| 4 | Clinical coding intelligence | Evidence check, documentation gaps with query drafts sent from the review screen, verified LLM objections | Measured against adjudicated charts | **No** | M11 |
| 5 | Payer intelligence | Policy engine and admin registry | Policies sourced and approved | Partly | Real payer policies entered with maker-checker |
| 6 | US RCM | 837P, 999/277CA/835, replay-safe intake, denials, appeals; a check of each claim before it is sent (20 Dec; plain rules, synthetic notes) | Lifecycle verified in a **supported** sandbox | **No**; see `US_SANDBOX_VALIDATION.md` | Clearinghouse test account (**costs money**) |
| 7 | India TPA | Cashless and reimbursement, clocks, maker-checker, payments, reconciliation | Representative workflows validated with a partner | **No**; see `INDIA_TPA_VALIDATION.md` | TPA or hospital partner; NHCX onboarding |
| 8 | Revenue and denial intelligence | CARC explanations, work items, appeal packets, A/R ageing; design for denial prediction, underpayment, charge recovery in `REVENUE_INTELLIGENCE_DESIGN.md` | Evaluated on historical cases with outcomes | **No** | De-identified claim and remittance history; payer contracts |
| 9 | Governed learning | Feedback store, GRPO with a regression gate, shadow autonomy, candidate-vs-live shadow, two-person promotion, release ledger, rollback | Reproducible release and rollback | **Built; not yet exercised on live** | One release and rollback drill on live |
| 10 | Production readiness | Runbook, release checklist, security doc | Documented readiness review | **No** | M11–M14 and an owner sign-off |

## Addendum milestones

| # | Milestone | Maturity now | Exit condition | Exit met | What unblocks it | Detail |
|---|---|---|---|---|---|---|
| 11 | Clinical validation programme | L2 (harness) | One independent, adjudicated study on ≥2 specialties, with protocol and intervals | **No** | Data partner, DUA/BAA, independent coders (**owner; may cost money**) | `CLINICAL_VALIDATION_PROGRAM.md` Part A |
| 12 | Intelligence Assurance | L3: separate worker, hash-chained log, re-verification of every auto-coded claim, family and workspace demotion, admin restore with reason, weekly report, drift monitor | Separate worker and store the coding path cannot write; seeded faults caught and automation demoted; weekly report | **Partly**: seeded faults caught and demoted in tests; on PostgreSQL the store can sit behind database roles the application can only read through (tested, off by default, not enabled on live) | The owner enabling the roles on live; the worker as its own service; real traffic | `CLINICAL_VALIDATION_PROGRAM.md` Part B |
| 13 | EHR interoperability | L2 | One EHR sandbox round trip (FHIR or HL7 in, write-back accepted) and one live pilot under a BAA | **No** | Design partner's EHR; sandbox registration (owner) | `EHR_INTEGRATION_STRATEGY.md` |
| 14 | Enterprise security and compliance | L2 (technical controls) | HIPAA risk analysis done and blockers closed; BAAs; SOC 2 Type I issued by an independent auditor; pen test closed | **No** | Owner decisions and budget (hosting with BAA, auditor, tools) | `ENTERPRISE_COMPLIANCE_ROADMAP.md` |
| 15 | Customer configuration | L3: provider and payer masters and two kinds of enforceable convention as versioned records approved by a second person; a hold gate on every flow; snapshot and replay per encounter and US claim | Conventions, provider and payer masters as approved, versioned records; claims replay with their config version | **Yes on synthetic data** (18 Dec 2026); no customer lists loaded | A partner's lists; two admins to publish | `CUSTOMER_ONBOARDING_AND_ROI.md` Part A |
| 16 | Onboarding, support, SLA, pricing, ROI | L0–L1 | Pilot onboarded by checklist; SLA tracked for a month; ROI report accepted by the customer | **No** | Owner decisions on SLA and pricing; a pilot customer | `CUSTOMER_ONBOARDING_AND_ROI.md` Part B |
| 17 | HCC and quality measures | L1 | HCC suggestions with MEAT evidence measured on an adjudicated set; measures match reference test decks | **No** | M11 gold sets; longitudinal data (M13) | `SPECIALTY_CODING_COVERAGE.md` Part B |
| 18 | Specialty and setting coverage | L3 for outpatient office, 7 specialties | Each new specialty or setting validated per M11 before it is offered | **No** | M11 | `SPECIALTY_CODING_COVERAGE.md` Part A |

## Next, in order

Work that costs nothing and needs no partner comes first within the priorities:

1. ~~M12 Intelligence Assurance~~ built 18 Dec 2026, with database roles for its store on PostgreSQL added the
   same day. Remaining: the owner switching the roles on (runbook section 5a) and real traffic.
2. **M14, free items:**
   - dependency and container scanning in CI;
   - a read-access audit log;
   - encrypted, off-platform backups with a scheduled restore drill;
   - alerting;
   - ~~draft policies and a HIPAA risk-analysis template~~ drafted 18 Dec 2026 in `docs/policies/`, awaiting the
     owner's approval.

   Done 18 Dec 2026: dependency scanning and secret scanning in CI, the read-access audit log, encrypted backups,
   alerting, and branch protection requiring all six CI checks.

   Done 19 Dec 2026: PostgreSQL row-level security on the 25 tenant tables (two tables are shared on purpose); a
   backup and restore drill with its database leg, on a development machine; an erased document is not taken in again; no query string or file name in the request log; a bill
   of materials for each service kept by CI; systems' reads of final codes in the read-access log.

   Done 20 Dec 2026, from the review of the day before: a person's upload no longer stops the server while it is
   read; the hash-chained logs keep their chain under several writers; nothing of a request's body is read before
   the caller is known (task list items 96 to 100).

   Also done 18 Dec 2026: the intelligence dashboard (plan Phases 8 and 15, page `/intelligence`). Each figure comes
   from this workspace's records and names its source. Measures with no source yet are shown as such, not as numbers.
3. ~~**M11 preparation**~~ done 18 Dec 2026: [study/PROTOCOL.md](study/PROTOCOL.md), a pre-registration template
   and `validate/study.py`, ready for a partner. No study has run.
4. **M13:** the FHIR R4, HL7 v2 and C-CDA readers were built on 18 Dec 2026 (`interop/`, `POST /interop/read` and
   `/interop/code`), tested on synthetic samples. Next: run them on the public HL7 example sets, then a FHIR client
   with SMART Backend Services against a public EHR sandbox (registration by the owner).
   Added 19 Dec 2026, on synthetic messages and files, with no customer system connected: a key for each sending
   system; documents (`POST /inbound/documents`) and scans and files (`POST /inbound/files`) over HTTPS; a relay the
   hospital runs for HL7 v2 over MLLP, with an HL7 acknowledgement; and the sending system reading back what became
   of its messages (`GET /inbound/messages`). See `INTEGRATION_GUIDE.md`. The exit condition is unchanged.
5. ~~**M15**~~ built 18 Dec 2026: provider and payer masters and conventions on the policy-registry lifecycle,
   with a Customer setup screen. Remaining: instructions shown to coders, prior-authorisation rules, claims filled
   from the master, masters on the India desk.

Waiting on the owner: a data partner (M11, M4, M7, M8), a clearinghouse account (M6), hosting with a BAA and auditors
(M14), SLA and pricing decisions (M16).

Competitive superiority will be claimed only from comparable, independently measured results:

- coding accuracy;
- automation rate;
- denial performance;
- turnaround;
- total operating cost.

See [COMPETITIVE_GAP_ANALYSIS.md](COMPETITIVE_GAP_ANALYSIS.md).

## Owner decisions on hold

| Decision | Why it waits |
|---|---|
| Data partner and validation agreements (DUA, BAA) | External; synthetic data is never validation |
| Independent coders for the gold standard | Costs money unless the partner supplies them |
| Clearinghouse test account | Paid |
| Hosting with a BAA and encryption at rest | Paid; required before any PHI |
| SOC 2 auditor, compliance platform, pen test | Paid |
| EHR developer sandbox registration | Owner's account |
| SLA targets and pricing model | Business decision |
| Stronger reviewer model on OpenRouter | Paid per call |
| `CODINGICT_HOSPITAL_IDENTITY=verified` on live | No hospitals registered yet; turning it on would block the desk-keyed demo |
