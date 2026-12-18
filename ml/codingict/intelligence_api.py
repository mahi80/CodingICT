"""Orchestration endpoints: the tool allow-list, and running one tool with the caller's own permissions."""
from __future__ import annotations

import json

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .intelligence import tools
from .intelligence.schemas import SideEffect, ToolError
from .intelligence.trace import Trace

router = APIRouter(prefix="/intelligence", tags=["intelligence"])

_STATUS = {"not_permitted": 403, "invalid_input": 422, "precondition_failed": 409, "timeout": 504, "upstream": 502,
           "internal": 500}


def _permissions(email: str | None) -> set[str]:
    from .api import BACKEND_TOKEN, users
    from .users import ROLES, permissions_for
    if not BACKEND_TOKEN:  # local development has no sign-in; it may run every read and draft tool
        return set().union(*(permissions_for(r) for r in ROLES))
    u = users().get(email or "") if email else None
    return permissions_for((u or {}).get("role"))


def _market() -> str:
    from . import market
    from .api import ws
    m = market.get(ws().root)["market"]
    return m if m in ("US", "IN") else "US"


def save(trace: Trace) -> None:
    from .api import ws
    with open(ws().root / "traces.jsonl", "a", encoding="utf-8") as f:
        f.write(trace.to_json() + "\n")


@router.get("/tools")
def allow_list() -> list[dict]:
    return tools.describe()


@router.post("/tools/{name}")
def call(name: str, payload: dict, market: str | None = None, x_user_email: str | None = Header(default=None)) -> dict:
    spec = tools.REGISTRY.get(name)
    if spec is not None and spec.side_effect == SideEffect.COMMIT:
        raise HTTPException(403, "commit tools run only inside an approved workflow, not directly")
    trace = Trace(f"tool:{name}", (x_user_email or "local-user").lower())
    m = (market or _market()).upper()
    try:
        out = tools.run(name, payload, permissions=_permissions(x_user_email), market=m, trace=trace)
    except ToolError as e:
        save(trace)
        raise HTTPException(_STATUS.get(e.kind, 500), {"kind": e.kind, "message": str(e), "trace": trace.id})
    save(trace)
    return {"output": out.model_dump(), "trace": trace.to_dict()}


@router.get("/dashboard")
def dashboard() -> dict:
    """The intelligence dashboard: automation, quality, documentation, claims, model, sources and alerts, each with
    its source. Read-only."""
    from . import dashboard as dash
    from .api import ws
    return dash.compute(ws())


@router.get("/traces")
def recent(limit: int = 50) -> list[dict]:
    from .api import ws
    p = ws().root / "traces.jsonl"
    if not p.exists():
        return []
    lines = p.read_text(encoding="utf-8").splitlines()[-max(1, min(limit, 500)):]
    return [json.loads(x) for x in reversed(lines)]


def _context(email: str | None, encounter_id: str | None = None, case_id: str | None = None, request: str = ""):
    """Who is asking and about what, from verified sources only (plan §4.2)."""
    from . import memberships
    from .api import BACKEND_TOKEN, users, ws
    from .case_registry import registry
    from .intelligence.context import resolve
    from .policies_api import _registry as rules
    actor = (email or "local-user").lower()
    role = ((users().get(actor) or {}).get("role")) if BACKEND_TOKEN and email else None
    org = None
    if memberships.source() == "membership" and email:
        from .tenants_api import directory
        org = directory().tenant_of(email)
    try:
        reg = registry()
    except Exception:  # noqa: BLE001 - reported as unresolved by resolve()
        reg = None
    try:
        rr = rules()
    except Exception:  # noqa: BLE001
        rr = None
    return resolve(ws(), actor=actor, permissions=_permissions(email), role=role, market=_market(), organisation=org,
                   encounter_id=encounter_id, case_id=case_id, request=request, registry=reg, rules=rr)


class UnderstandBody(BaseModel):
    request: str = Field(min_length=1, max_length=4000)
    encounter_id: str | None = Field(default=None, max_length=80)
    case_id: str | None = Field(default=None, max_length=80)
    document_text: str | None = Field(default=None, max_length=200_000)


@router.post("/understand")
def understand(body: UnderstandBody, x_user_email: str | None = Header(default=None)) -> dict:
    """What is being asked (intent, §4.1) and about what (context, §4.2), and what happens next. Changes nothing."""
    from .api import ws
    from .intelligence.intent import Authority, Task
    from .intelligence.intent import understand as read_intent
    ctx = _context(x_user_email, body.encounter_id, body.case_id, body.request)
    doc = body.document_text
    if doc is None and ctx.encounter_id:
        doc = (ws().view(ctx.encounter_id) or {}).get("text") or ""
    intent = read_intent(body.request, document_text=doc or "", market=ctx.market, payer=ctx.payer,
                         date_of_service=ctx.date_of_service)
    if intent.authority is Authority.COMMIT:
        nxt = {"action": "route_to_person", "why": "submitting, approving or paying is a person's decision"}
    elif not intent.supported:
        nxt = {"action": "route_to_person", "why": intent.unsupported_reason}
    elif intent.task in (Task.CLINICAL_CODING, Task.CODING_REVIEW) and ctx.encounter_id:
        nxt = {"action": "second_look", "endpoint": f"/intelligence/check/{ctx.encounter_id}"}
    elif intent.task in (Task.CLINICAL_CODING,):
        nxt = {"action": "code_note", "endpoint": "/encounters"}
    else:
        nxt = {"action": "use_tool", "tools": [t["name"] for t in tools.describe()
                                                 if ctx.market in t.get("markets", [ctx.market])]}
    return {"intent": intent.model_dump(mode="json"), "context": ctx.model_dump(mode="json"), "next": nxt}


@router.post("/check/{encounter_id}")
def check(encounter_id: str, date_of_service: str | None = None, planner: str | None = None,
          x_user_email: str | None = Header(default=None)) -> dict:
    """A read-only second look at a coded encounter: a typed plan of tools, the findings and the decision state."""
    from .api import ws
    from .case_registry import registry
    from .intelligence.orchestrator import check_encounter
    view = ws().view(encounter_id)
    if not view:
        raise HTTPException(404, "no such encounter")
    try:
        case_id = registry().case_of("encounter", encounter_id)
    except Exception:
        case_id = None
    ctx = _context(x_user_email, encounter_id, case_id)
    dos = date_of_service or ctx.date_of_service  # the encounter's own record when the caller gives none
    out = check_encounter(view, actor=(x_user_email or "local-user").lower(), permissions=_permissions(x_user_email),
                          market=_market(), date_of_service=dos, case_id=case_id,
                          planner="rules" if planner == "rules" else None)  # a caller can force the fixed plan;
                          # only the server setting CODINGICT_PLANNER=llm turns on the (paid) LLM planner
    trace = out.pop("trace")
    save(trace)
    return {**out, "case_id": case_id, "trace": trace.to_dict(),
            "date_of_service": dos, "date_of_service_source": "request" if date_of_service else (
                "encounter record" if dos else None),
            "context": {k: v for k, v in ctx.model_dump(mode="json").items()
                        if k in ("payer", "case_id", "prior_decisions", "policies", "unresolved", "organisation")}}
