"""Orchestration endpoints: the tool allow-list, and running one tool with the caller's own permissions."""
from __future__ import annotations

import json

from fastapi import APIRouter, Header, HTTPException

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


@router.get("/traces")
def recent(limit: int = 50) -> list[dict]:
    from .api import ws
    p = ws().root / "traces.jsonl"
    if not p.exists():
        return []
    lines = p.read_text(encoding="utf-8").splitlines()[-max(1, min(limit, 500)):]
    return [json.loads(x) for x in reversed(lines)]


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
    out = check_encounter(view, actor=(x_user_email or "local-user").lower(), permissions=_permissions(x_user_email),
                          market=_market(), date_of_service=date_of_service, case_id=case_id,
                          planner="rules" if planner == "rules" else None)  # a caller can force the fixed plan;
                          # only the server setting CODINGICT_PLANNER=llm turns on the (paid) LLM planner
    trace = out.pop("trace")
    save(trace)
    return {**out, "case_id": case_id, "trace": trace.to_dict()}
