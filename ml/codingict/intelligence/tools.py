"""Allow-listed tools and the executor that runs them.

Every tool wraps an existing function (no rewrites) and declares its contract (schemas.ToolSpec): typed input and
output, the permission a caller needs, whether it reads, drafts or commits, markets, timeout, retries and the audit
event. The executor refuses unknown tools, missing permissions, the wrong market and bad input before anything runs,
retries only read-only tools, and records every call in the trace. A commit tool additionally needs an idempotency
key and the approval of a person other than the requester; there are no commit tools yet.
"""
from __future__ import annotations

import concurrent.futures as cf
import contextvars
import time
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from .schemas import SideEffect, ToolError, ToolSpec
from .trace import Trace

REGISTRY: dict[str, ToolSpec] = {}
_POOL = cf.ThreadPoolExecutor(max_workers=4, thread_name_prefix="tool")


def register(spec: ToolSpec) -> ToolSpec:
    if spec.name in REGISTRY:
        raise ValueError(f"tool {spec.name} is already registered")
    if spec.side_effect != SideEffect.READ and spec.retries:
        raise ValueError("only read-only tools may retry")
    REGISTRY[spec.name] = spec
    return spec


def describe() -> list[dict]:
    """The allow-list as a planner or a person sees it."""
    return [{"name": s.name, "description": s.description, "side_effect": s.side_effect.value,
             "permission": s.permission, "markets": list(s.markets), "input": s.input_model.model_json_schema(),
             "output": s.output_model.model_json_schema(), "timeout_s": s.timeout_s, "retries": s.retries,
             "audit_event": s.audit_event} for s in REGISTRY.values()]


def run(name: str, payload: dict, *, permissions: set[str], market: str, trace: Trace,
        idempotency_key: str | None = None, approved_by: str | None = None) -> Any:
    spec = REGISTRY.get(name)
    if spec is None:
        trace.step(name, "unknown", payload, error={"kind": "not_permitted", "message": "not an allowed tool"})
        raise ToolError("not_permitted", f"{name} is not an allowed tool")
    if spec.permission not in permissions:
        err = {"kind": "not_permitted", "message": f"needs {spec.permission}"}
        trace.step(name, spec.side_effect.value, payload, error=err)
        raise ToolError("not_permitted", err["message"])
    if market not in spec.markets:
        err = {"kind": "precondition_failed", "message": f"{name} is not for market {market}"}
        trace.step(name, spec.side_effect.value, payload, error=err)
        raise ToolError("precondition_failed", err["message"])
    if spec.side_effect == SideEffect.COMMIT:
        if not idempotency_key:
            raise ToolError("precondition_failed", "a commit needs an idempotency key")
        if not approved_by or approved_by == trace.actor:
            raise ToolError("not_permitted", "a commit needs approval from a person other than the requester")
    try:
        args = spec.input_model.model_validate(payload)
    except ValidationError as e:
        err = {"kind": "invalid_input", "message": str(e.errors()[:3])[:500]}
        trace.step(name, spec.side_effect.value, payload, error=err)
        raise ToolError("invalid_input", err["message"])
    attempts = 1 + (spec.retries if spec.side_effect == SideEffect.READ else 0)
    for attempt in range(1, attempts + 1):
        t0 = time.perf_counter()
        fut = _POOL.submit(contextvars.copy_context().run, spec.fn, args)  # keep the request's tenant
        try:
            raw = fut.result(timeout=spec.timeout_s)
            out = spec.output_model.model_validate(raw)
        except cf.TimeoutError:
            err = {"kind": "timeout", "message": f"no answer in {spec.timeout_s}s"}
        except ToolError as e:
            err = {"kind": e.kind, "message": str(e)[:500]}
        except ValidationError as e:
            err = {"kind": "internal", "message": "tool output did not match its schema: " + str(e.errors()[:2])[:300]}
        except Exception as e:  # an upstream failure inside a wrapped function
            err = {"kind": "upstream", "message": f"{type(e).__name__}: {str(e)[:300]}"}
        else:
            trace.step(name, spec.side_effect.value, args.model_dump(), out=out.model_dump(),
                       ms=(time.perf_counter() - t0) * 1000, attempt=attempt)
            return out
        trace.step(name, spec.side_effect.value, args.model_dump(), error=err,
                   ms=(time.perf_counter() - t0) * 1000, attempt=attempt)
        if err["kind"] in ("invalid_input", "not_permitted", "precondition_failed"):
            break
    raise ToolError(err["kind"], err["message"])


# --- tools ---------------------------------------------------------------------------------------------------------

class CodeOnDate(BaseModel):
    code: str = Field(pattern=r"^[A-Z][0-9][0-9A-Z](\.[0-9A-Z]{1,4})?$")
    date_of_service: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


class CodeValidity(BaseModel):
    code: str
    edition: str
    loaded: bool
    valid: bool | None
    billable: bool | None
    title: str | None = None
    note: str = ""


def _code_validity(a: CodeOnDate) -> dict:
    from ..codeset import check
    r = check(a.code, a.date_of_service)
    return {k: r.get(k) for k in ("code", "edition", "loaded", "valid", "billable", "title")} | {"note": r.get("note") or ""}


register(ToolSpec(name="code_validity", description="Is this ICD-10-CM code valid and billable on the date of service "
                  "(FY edition by date)? Unknown when that edition is not loaded.", input_model=CodeOnDate,
                  output_model=CodeValidity, markets=("US",), timeout_s=5, retries=1, fn=_code_validity,
                  audit_event="tool.code_validity"))


class EvidenceIn(BaseModel):
    text: str = Field(max_length=200_000)
    code: str = Field(max_length=10)
    spans: list[dict] = Field(default_factory=list, max_length=50)


class EvidenceOut(BaseModel):
    code: str
    verdict: str
    status: str
    reasons: list[str]


def _evidence(a: EvidenceIn) -> dict:
    from ..validate.evidence_check import check_code
    r = check_code(a.text, a.code, a.spans)
    return {"code": r["code"], "verdict": r["verdict"], "status": r["status"], "reasons": r.get("reasons") or []}


register(ToolSpec(name="evidence_check", description="Does the cited note text support the code, or is it negated, "
                  "historical, about a family member or uncertain?", input_model=EvidenceIn, output_model=EvidenceOut,
                  timeout_s=5, retries=1, fn=_evidence, audit_event="tool.evidence_check"))


class ConceptsIn(BaseModel):
    concepts: list[str] = Field(max_length=200)
    bmi: float | None = None
    abnormal_findings: bool = False


class RulesOut(BaseModel):
    codes: list[str]
    flags: list[str]
    audit: list[dict]


def _guidelines(a: ConceptsIn) -> dict:
    from ..rules import apply_guidelines
    r = apply_guidelines(a.concepts, bmi=a.bmi, abnormal_findings=a.abnormal_findings)
    return {"codes": list(r.codes), "flags": list(r.flags), "audit": list(r.audit)}


register(ToolSpec(name="coding_guideline_rules", description="Apply the deterministic ICD-10-CM guideline rules "
                  "(combination codes, exclusions, required companions) to extracted concepts.", input_model=ConceptsIn,
                  output_model=RulesOut, markets=("US",), timeout_s=5, retries=1, fn=_guidelines,
                  audit_event="tool.coding_guideline_rules"))


class ClaimIn(BaseModel):
    claim: dict


class ClaimIssues(BaseModel):
    issues: list[str]
    ok: bool


def _claim_edits(a: ClaimIn) -> dict:
    from ..rcm.x12 import validate
    issues = validate(a.claim)
    return {"issues": issues, "ok": not issues}


register(ToolSpec(name="claim_edit_validator", description="Structural and content edits on a US professional claim "
                  "before an 837P is built (NPI check digits, required fields, dates, amounts).", input_model=ClaimIn,
                  output_model=ClaimIssues, markets=("US",), timeout_s=5, retries=1, fn=_claim_edits,
                  audit_event="tool.claim_edit_validator"))


class AppealIn(BaseModel):
    claim_id: str = Field(max_length=80)
    evidence: list[dict] = Field(default_factory=list, max_length=20)


class AppealDraft(BaseModel):
    text: str
    claim_id: str
    draft: bool = True


def _appeal(a: AppealIn) -> dict:
    from ..rcm.claims import RcmError
    from ..rcm_api import store
    try:
        p = store().appeal_packet(a.claim_id, a.evidence)
    except RcmError as e:
        raise ToolError("precondition_failed", str(e))
    except KeyError:
        raise ToolError("invalid_input", f"no claim {a.claim_id}")
    return {"text": p.get("text") or p.get("letter") or "", "claim_id": a.claim_id, "draft": True}


register(ToolSpec(name="appeal_draft_generator", description="Draft a reconsideration letter for a denied or partly "
                  "paid US claim from its remittance and chart evidence. A draft only: a person sends it.",
                  input_model=AppealIn, output_model=AppealDraft, permission="encounters:write",
                  side_effect=SideEffect.DRAFT, markets=("US",), timeout_s=10, fn=_appeal,
                  audit_event="tool.appeal_draft_generator"))


class ObjectionsIn(BaseModel):
    note: str = Field(max_length=200_000)
    proposed: list[str] = Field(max_length=100)
    unsupported_codes: list[str] = Field(default_factory=list, max_length=50)
    missing_codes: list[str] = Field(default_factory=list, max_length=50)
    em_agree: bool = True
    suggested_em: str | None = None
    date_of_service: str | None = None


class ObjectionsOut(BaseModel):
    objections: list[dict]
    all_rejected: bool
    standing: list[str]


def _objections(a: ObjectionsIn) -> dict:
    from .verifier import verify
    return verify(a.note, a.proposed, a.model_dump(), a.date_of_service)


register(ToolSpec(name="llm_objection_verifier", description="Check an LLM second opinion's objections against "
                  "explicit, cited coding rules: each is confirmed, rejected with the reason, or left to a person.",
                  input_model=ObjectionsIn, output_model=ObjectionsOut, markets=("US",), timeout_s=5, retries=1,
                  fn=_objections, audit_event="tool.llm_objection_verifier"))


class RetrievalIn(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    k: int = Field(default=5, ge=1, le=20)
    tenant: str | None = Field(default=None, max_length=60)
    payer: str | None = Field(default=None, max_length=120)
    market: str | None = Field(default=None, pattern=r"^[A-Za-z]{2}$")
    product: str | None = Field(default=None, max_length=120)
    service_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    effective_from: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    effective_to: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    include_stale: bool = False


class RetrievalHit(BaseModel):
    chunk_id: str
    doc_id: str | None = None
    source: str | None = None
    cube: str
    owner: str | None = None
    authority_rank: int | None = None
    version: str | None = None
    effective_from: str | None = None
    effective_to: str | None = None
    edition: str | None = None
    tenant: str | None = None
    payer: str | None = None
    market: str | None = None
    product: str | None = None
    clause: str | None = None
    page: int | str | None = None
    text: str
    score: float
    bm25: float = 0.0
    vector: float = 0.0
    rrf: float = 0.0
    stale: bool = False
    stale_reason: str | None = None
    conflict: bool = False
    conflicting_chunk_ids: list[str] = Field(default_factory=list)
    conflict_reason: str | None = None
    citation: dict
    injection_signals: list[str] = Field(default_factory=list)
    treated_as_data: bool = True
    trusted_instructions: bool = False


class RetrievalOut(BaseModel):
    query: str
    count: int
    results: list[RetrievalHit]


def _retrieval_tool(cube: str, a: RetrievalIn) -> dict:
    from .. import tenant as tenancy
    from ..retrieval.service import get_service
    ctx_tenant = tenancy.current.get()
    if ctx_tenant and a.tenant and a.tenant != ctx_tenant:
        return {"query": a.query, "count": 0, "results": []}
    tenant = a.tenant if a.tenant is not None else ctx_tenant
    query = {
        "task": a.query,
        "k": a.k,
        "tenant": tenant,
        "payer": a.payer,
        "market": a.market,
        "product": a.product,
        "service_date": a.service_date,
        "effective_from": a.effective_from,
        "effective_to": a.effective_to,
        "include_stale": a.include_stale,
    }
    results = get_service().search(query, cube=cube)
    return {"query": a.query, "count": len(results), "results": results}


register(ToolSpec(name="coding_guideline_retrieval",
                  description="Read-only retrieval of licensed coding guidance and guideline citations; returns "
                              "source-linked chunks with stale/conflict flags and injection warnings.",
                  input_model=RetrievalIn, output_model=RetrievalOut, markets=("US", "IN"), timeout_s=20,
                  retries=1, fn=lambda a: _retrieval_tool("coding_guidance", a),
                  audit_event="tool.coding_guideline_retrieval"))

register(ToolSpec(name="payer_policy_retrieval",
                  description="Read-only retrieval of licensed payer policy clauses filtered by payer, market, "
                              "product, effective dates and tenant; returns source-linked citations and flags.",
                  input_model=RetrievalIn, output_model=RetrievalOut, markets=("US", "IN"), timeout_s=20,
                  retries=1, fn=lambda a: _retrieval_tool("payer_policy", a),
                  audit_event="tool.payer_policy_retrieval"))

class GapsIn(BaseModel):
    note: str = Field(max_length=200_000)
    codes: list[dict] = Field(max_length=100)


class GapsOut(BaseModel):
    gaps: list[dict]
    blocking: int


def _gaps(a: GapsIn) -> dict:
    from .documentation import find_gaps
    g = find_gaps(a.note, a.codes)
    return {"gaps": g, "blocking": sum(1 for x in g if x["severity"] == "query")}


register(ToolSpec(name="documentation_gap_detector", description="What the note does not say that the claim needs "
                  "(specificity, laterality, conflicting or uncertain diagnoses), each with a neutral provider-query "
                  "draft. Never edits the note.", input_model=GapsIn, output_model=GapsOut, markets=("US",),
                  timeout_s=5, retries=1, fn=_gaps, audit_event="tool.documentation_gap_detector"))
