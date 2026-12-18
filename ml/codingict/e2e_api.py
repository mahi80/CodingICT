"""POST /e2e/run, GET /e2e/{eid}, GET /policies : note (+ bill) to claim and estimate in one call."""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from . import e2e

router = APIRouter(tags=["end-to-end"])


class E2ERun(BaseModel):
    text: str = Field(min_length=10, max_length=200_000)
    flow_id: str = "autonomous-coding"
    payer: str | None = Field(default=None, max_length=80)
    date_of_service: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    bill_text: str | None = Field(default=None, max_length=200_000)
    policy_id: str | None = Field(default=None, max_length=64)
    policy_ref: str | None = Field(default=None, max_length=120)
    policy: dict | None = None
    policy_no: str | None = Field(default=None, max_length=80)
    room_days: int | None = Field(default=None, ge=0, le=365)
    market: str = Field(default="IN", pattern=r"^(IN|US)$")


def _call(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.get("/policies")
def policies() -> list[dict]:
    return e2e.list_policies()


@router.post("/e2e/run")
def run(req: E2ERun, x_user_email: str | None = Header(default=None)) -> dict:
    from .api import ws
    return _call(e2e.run, ws(), req.text, req.flow_id, x_user_email, req.payer, req.date_of_service,
                 req.bill_text, req.policy, req.policy_id, req.policy_no, req.room_days,
                 req.policy_ref, req.market)


@router.get("/e2e/{eid}")
def status(eid: str) -> dict:
    from .api import ws
    return _call(e2e.resume, ws(), eid)
