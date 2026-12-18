# Intelligence architecture

How models, rules, retrieval and people share decisions in CodingICT, and what is built. Code:
`ml/codingict/intelligence/`. Status as of 18 December 2026.

## Principle

Models propose. Deterministic rules check. A person decides whenever the evidence does not settle it. An LLM can
stop a claim but never approve, pay or submit one, and it is never the only check on its own answer.

## Layers

| Layer | Job | Built | Code |
|---|---|---|---|
| Intent and context | Work out the task, market, payer, date of service and case; resolve permissions from the signed-in user, never from text | Partly: market, tenant, role and case come from the request and the case registry | `api.py`, `case_registry.py`, `market.py` |
| Planner | Turn a request into a typed plan of tool calls | Not yet; the coding flow is a fixed graph the flow builder edits | `flow.py` |
| Tool registry | The only actions the system may take, each with a typed contract | Built | `intelligence/tools.py` |
| Executor | Run a tool: check permission, market and input, enforce timeout and retries, validate output, trace | Built | `intelligence/tools.py` |
| Verifier | Check proposals independently of the component that made them | Built for LLM objections | `intelligence/verifier.py` |
| Decision | Name where the work stands | States defined; the flow still reports auto, review or query | `intelligence/schemas.py` |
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
| | Anything else, and every E/M disagreement | Unresolved: a person decides | |

The verifier's result is recorded on every claim the LLM disagreed with, and each rejected or confirmed objection is
listed in the review reasons with its rule.

**Decision authority is unchanged by default.** Any LLM objection still sends the claim to a coder. Setting
`CODINGICT_LLM_OBJECTIONS=verified` lets a claim continue when every objection was rejected by a rule; the rejected
objections then appear in the claim's watch list. A note that tries to instruct the system, a verifier fault, or any
unresolved objection always goes to a person. Turning the setting on changes who decides, so it is the client's call,
made with QA audit data in hand.

## What comes next

1. A planner that produces a typed plan of the registry's tools for a request, with no executable code.
2. Map the flow's outcomes onto the decision states, so a claim says "needs documentation" or "rejected by
   validation" rather than only "review".
3. Retrieval tools (coding guidance, payer policy) once Milestone 3 gives them evaluated, cited sources.
4. Measure the verifier: how often each rule fires, and how often QA auditors agree with its rejections.
