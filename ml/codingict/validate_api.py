"""GET /encounters/{eid}/evidence-check : does every billed code cite an affirmed span about this patient."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from .validate.evidence_check import score_spans

router = APIRouter(tags=["validation"])


@router.get("/encounters/{eid}/evidence-check")
def evidence_check(eid: str) -> dict:
    from .api import ws
    v = ws().view(eid)
    if v is None:
        raise HTTPException(404, "unknown encounter")
    codes = (v.get("result") or {}).get("codes") or []
    return {"encounter_id": eid, **score_spans(v.get("text") or "", codes)}
