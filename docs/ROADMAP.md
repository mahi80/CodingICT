# Roadmap

Milestones from the comprehensive implementation plan, with where each one stands on 18 Dec 2026. "Exit met" means the
plan's own exit condition is met, not just that code exists. All measurements so far are on synthetic data.

| # | Milestone | Built | Exit condition | Exit met | What unblocks it |
|---|---|---|---|---|---|
| 0 | Re-baseline | CI green on SQLite and PostgreSQL; status audit | Reproducible baseline | **Yes** | n/a |
| 1 | Security and canonical case | Startup guard, tenant isolation on every case query, membership directory, market separation, case registry | Isolation tests pass | **Yes** (tests); membership mode off on live | Owner turns on `TENANT_SOURCE=membership` when tenants exist |
| 2 | Intelligence orchestrator | Tool registry with permissions and approval, traces, verifier V1–V6, decision engine, second look on the review screen, LLM planner with the fixed plan as floor (off by default) | Deterministic tools traced and verified | **Yes** | Owner turns on `CODINGICT_PLANNER=llm` (paid per call) |
| 3 | MultiCubeRAG v2 | Retrieval tools, evaluation harness (other bot) | Retrieval evaluation on a labelled set | Partly; see `RAG_EVALUATION.md` | A labelled set from real guidelines |
| 4 | Clinical coding intelligence | Evidence check, documentation gaps and query drafts, verified LLM objections | Measured against adjudicated charts | **No** | De-identified, coder-adjudicated charts |
| 5 | Payer intelligence | Policy engine and admin registry (other bot) | Policies sourced and approved | Partly | Real payer policies entered with maker-checker |
| 6 | US RCM | 837P, 999/277CA/835, replay-safe intake, denials, appeals | Lifecycle verified in a **supported** sandbox | **No**; see `US_SANDBOX_VALIDATION.md` | Clearinghouse test account (**costs money**) |
| 7 | India TPA | Cashless and reimbursement, clocks, maker-checker, payments, reconciliation | Representative workflows validated with a partner | **No**; see `INDIA_TPA_VALIDATION.md` | TPA or hospital partner; NHCX onboarding |
| 8 | Revenue and denial intelligence | CARC explanations, work items, appeal packets | Evaluated on historical cases with outcomes | **No** | De-identified remittance history |
| 9 | Governed learning | Coder feedback store, GRPO with a regression gate, shadow autonomy, candidate-vs-live shadow on coder-verified cases, promotion approved by a second admin, release ledger with fingerprints, rollback that checks files | Reproducible release and rollback | **Built; not yet exercised on live** (no second model trained there) | Run one release and one rollback drill on live and record it |
| 10 | Production readiness | Runbook, release checklist, security doc | Documented readiness review | **No** | Milestones 6–9 and an owner sign-off |

## Next, in order

1. ~~Milestone 2 follow-up: LLM planner~~ built 18 Dec 2026, off until the owner turns it on.
2. **Milestone 4:** send documentation query drafts through the existing query flow, so a coder can send one from the review screen. No cost.
3. ~~Milestone 9: candidate shadow, approved promotion, rollback~~ built 18 Dec 2026. Next: a release and rollback drill on live once a candidate exists.
4. **Milestone 6:** choose a clearinghouse sandbox. **Needs the owner's decision (paid).**
5. **Milestones 4, 7, 8:** real de-identified data from a partner. **Needs a partner agreement.**

## Owner decisions on hold

| Decision | Why it waits |
|---|---|
| Clearinghouse test account | Paid |
| Stronger reviewer model on OpenRouter | Paid per call |
| `CODINGICT_PLANNER=llm` on live | One extra OpenRouter call per second look |
| `CODINGICT_HOSPITAL_IDENTITY=verified` on live | No hospitals are registered yet; turning it on would block the desk-keyed demo |
| Data partner for validation | Needs an agreement; synthetic data is never validation |
