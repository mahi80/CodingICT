# Intelligence architecture

How models, rules, retrieval and people share decisions in CodingICT, and what is built. Code:
`ml/codingict/intelligence/`. Status as of 18 December 2026.

## Principle

Models propose. Deterministic rules check. A person decides whenever the evidence does not settle it. An LLM can
stop a claim but never approve, pay or submit one, and it is never the only check on its own answer.

## Layers

| Layer | Job | Built | Code |
|---|---|---|---|
| Intent | Task, authority asked for (read, draft, commit), document type, care setting, encounter type, requested output, and whether this product can do it (§4.1) | Built, deterministic. The task and authority come only from the person's request; a document never chooses the task or raises authority. A task the product cannot do (procedure coding from an operative report, inpatient, the other market's work) is routed to a person, never converted. Any commit goes to a person | `intelligence/intent.py` |
| Context | Person, role, permissions, verified organisation, market, encounter (date of service, payer, earlier reviews), case and linked documents, policies in force on the date (§4.2) | Built, from records only. A role or organisation named in the request is ignored and reported; anything not found is listed as unresolved. The second look now uses the encounter's recorded date of service when none is given | `intelligence/context.py`, `intelligence_api.py` |
| Planner | Turn a request into a typed plan of tool calls | Built for one task, checking a coded encounter. The rule-based plan is the floor; with `CODINGICT_PLANNER=llm` an LLM orders it and adds optional steps (see below). No executable code. The coding flow itself is still a fixed graph | `intelligence/orchestrator.py`, `intelligence/planner.py`, `flow.py` |
| Tool registry | The only actions the system may take, each with a typed contract | Built | `intelligence/tools.py` |
| Executor | Run a tool: check permission, market and input, enforce timeout and retries, validate output, trace | Built | `intelligence/tools.py` |
| Verifier | Check proposals independently of the component that made them | Built for LLM objections | `intelligence/verifier.py` |
| Decision | Name where the work stands | Built for the encounter check (`POST /intelligence/check/{id}`); the flow still reports auto, review or query | `intelligence/orchestrator.py` |
| Trace | Every call, input, output, error, time and the deciding rule | Built for tool calls | `intelligence/trace.py` |

## Tools

Each tool wraps an existing function. A tool's contract states typed input and output, the permission a caller
needs, its side effect (read, draft or commit), markets, timeout, retries and audit event. Only read tools retry. A
commit tool needs an idempotency key and approval from a person other than the requester; none exist yet, and the API
refuses to run one directly.

| Tool | Side effect | Market | Wraps |
|---|---|---|---|
| `code_validity` | read | US | ICD-10-CM edition for the date of service |
| `evidence_check` | read | US, IN | Negated, historical, family and uncertain evidence check |
| `coding_guideline_rules` | read | US | Deterministic guideline rules |
| `claim_edit_validator` | read | US | 837P structural and content edits |
| `appeal_draft_generator` | draft | US | Reconsideration letter for a denied claim |
| `llm_objection_verifier` | read | US | The verifier below |
| `documentation_gap_detector` | read | US | Specificity, laterality, conflicting and uncertain diagnoses, with neutral query drafts (`intelligence/documentation.py`) |

Endpoints: `GET /intelligence/tools` (the allow-list with schemas), `POST /intelligence/tools/{name}` (run a read or
draft tool with your own role's permissions), `GET /intelligence/traces` (recent traces, per tenant).

## Verifying the LLM second opinion

On 18 December the live LLM reviewer (Llama 3.3 70B through OpenRouter) objected to correct codes in two showcase
cases: it called Z79.4 "not allowed" with type 2 diabetes when the note lists insulin glargine, wanted E11.22 where
the note says "other diabetic kidney complication" (E11.29), and wanted I10 for "probable high blood pressure". Each
objection now goes to explicit rules:

| Rule | Objection | Outcome | Source |
|---|---|---|---|
| V1 | Add a code that is not valid on the date of service | Rejected | ICD-10-CM edition by date |
| V2 | Add a diagnosis the note states only as probable, possible, suspected, rule out, ... | Rejected | Official Guidelines IV.H (outpatient) |
| V3 | Z79.4 unsupported, with insulin in current medications and type 2 coded | Rejected; confirmed when only type 1 is coded | Official Guidelines I.C.4.a.3 |
| V4 | Replace a proposed code with a sibling, when the note states the proposed code's description word for word | Rejected | Code what is documented |
| V5 | Add a code whose required condition (heart failure for I50; heart failure and hypertension for I11/I13; hypertension for I10/I12; CKD for N18, ...) the note never mentions | Rejected | Codes describe documented conditions |
| V6 | Call a proposed code unsupported when the note states its description word for word (whole title without "unspecified", or the distinctive part of a combination code) | Rejected; partial matches stay with a coder | Code what is documented |
| | An item that is not exactly one code (free text, two codes, or "instead", "consider", "not" ...) | Unresolved | Seen live: the model sometimes answers in sentences |
| | Anything else, and every E/M disagreement | Unresolved: a person decides | |

The verifier's result is recorded on every claim the LLM disagreed with, and each rejected or confirmed objection is
listed in the review reasons with its rule.

**Decision authority is unchanged by default.** Any LLM objection still sends the claim to a coder. Setting
`CODINGICT_LLM_OBJECTIONS=verified` lets a claim continue when every objection was rejected by a rule; the rejected
objections then appear in the claim's watch list. A note that tries to instruct the system, a verifier fault, or any
unresolved objection always goes to a person. Turning the setting on changes who decides, so it is the client's call,
made with QA audit data in hand.

## Checking an encounter end to end

`POST /intelligence/check/{encounter_id}?date_of_service=YYYY-MM-DD` runs a read-only second look:

1. Plan: for each code, `code_validity` (US) and `evidence_check`; if the LLM disagreed, `llm_objection_verifier`.
2. Execute each step through the executor (permissions, market, timeouts, trace).
3. Decide, in this order: a code invalid on the date or cited text negated, family or historical gives
   `REJECTED_BY_VALIDATION`; an open provider query gives `NEEDS_DOCUMENTATION`; uncertain-only evidence gives
   `NEEDS_CLINICAL_CLARIFICATION`; no supporting text gives `INSUFFICIENT_EVIDENCE`; an unsettled LLM objection, an
   unloaded code set or a check that could not run gives `NEEDS_HUMAN_APPROVAL`; otherwise a finalized encounter is
   `READY_FOR_AUTHORIZED_WORKFLOW` and a pending one `APPROVED_FOR_CODER_REVIEW`. A check that could not run never
   counts as a pass.
4. The trace, with the decision and the tools it rested on, is stored per tenant (`GET /intelligence/traces`) and
   carries the encounter's case id.

It changes nothing on the encounter.

## Understanding a request

`POST /intelligence/understand` with `{request, encounter_id?, case_id?, document_text?}` returns the intent, the
resolved context and the next step:

| Next step | When |
|---|---|
| `route_to_person` | The request asks to submit, approve or pay; or the task is not supported here (with the reason) |
| `second_look` | Coding or a code review on a known encounter |
| `code_note` | Coding a new note |
| `use_tool` | Other supported tasks: the allow-listed tools for this market |

It changes nothing. Tests: `test_intent_context.py`.

## The LLM planner (plan §4.3)

Off by default. The server setting `CODINGICT_PLANNER=llm` turns it on; a caller can only force the fixed plan
(`?planner=rules`), never turn the LLM on, because each plan is a paid call.

| The LLM may | Enforced by code |
|---|---|
| Pick tools from an allow-list of five (`code_validity`, `evidence_check`, `documentation_gap_detector`, `llm_objection_verifier`, `coding_guideline_retrieval`) and which of the encounter's codes each is for | The answer must fit a typed schema (`ProposedPlan`); anything else falls back to the fixed plan |
| Order the checks | Every tool input is built by code from the encounter; the LLM writes no payload |
| Add optional guideline retrieval for a code | Codes not on the encounter are dropped and recorded |
| | Every required step of the fixed plan the LLM left out is added back and recorded |
| | It never sees the note: only codes, titles, market, status and a count of the second opinion's objections |

The response and the trace carry `planner`: `mode` (`llm` or `rules`), the model, the LLM's stated intent, each
adjustment, and the fallback reason when the fixed plan ran instead. Because the required checks are the same,
the decision cannot be weakened by the planner; it can only gain optional evidence (`Guidance: n passage(s)`).

## What comes next

1. Use the LLM planner for open requests beyond checking an encounter, with the same typed plan and floor.
2. Feed the decision state from the flow itself rather than a separate check. (The review screen's Second look panel already shows it.)
3. Retrieval tools (coding guidance, payer policy) once Milestone 3 gives them evaluated, cited sources.
4. Measure the verifier: how often each rule fires, and how often QA auditors agree with its rejections.
