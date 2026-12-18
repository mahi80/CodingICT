"""Canonical case endpoints: one id that ties an episode's encounter, documents and claims together."""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .case_registry import CaseRegistryError, registry

router = APIRouter(prefix="/case", tags=["case"])


def _call(fn, *a, **k):
    try:
        return fn(*a, **k)
    except LookupError as e:
        raise HTTPException(404, f"not found: {e}")
    except (CaseRegistryError, ValueError) as e:
        raise HTTPException(400, str(e))


@router.get("")
def listing() -> list[dict]:
    return registry().list()


@router.get("/lookup")
def lookup(source: str, source_id: str) -> dict:
    cid = registry().case_of(source, source_id)
    if not cid:
        raise HTTPException(404, "no case for that record")
    return registry().get(cid)


@router.post("/backfill")
def backfill_existing(x_user_email: str | None = Header(default=None)) -> dict:
    """Give this tenant's existing encounters and US and India claims their case (safe to repeat). Encounters go
    first, so a claim billed from an encounter joins that encounter's case."""
    from .api import ws
    from .case_registry import backfill, backfill_encounters
    from .rcm_api import store
    from .tpa_api import claims
    actor = (x_user_email or "case-backfill").lower()
    enc = backfill_encounters(ws(), actor)
    full = [claims().get(c["id"]) for c in claims().list()]  # the listing is a summary without the encounter
    return {**backfill(registry(), store().list(), full, actor), **enc}


@router.get("/{case_id}")
def one(case_id: str) -> dict:
    return _call(registry().get, case_id)


class Link(BaseModel):
    source: str = Field(max_length=30)
    source_id: str = Field(max_length=120)


@router.post("/{case_id}/link")
def link(case_id: str, body: Link, x_user_email: str | None = Header(default=None)) -> dict:
    return _call(registry().link, case_id, body.source, body.source_id, (x_user_email or "local").lower())
