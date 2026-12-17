from __future__ import annotations

from fastapi import APIRouter

from . import refdata

router = APIRouter(prefix="/reference", tags=["reference"])


@router.get("/status")
def status() -> dict:
    return refdata.status()


@router.get("/icd10cm")
def icd10cm(q: str = "", limit: int = 20) -> dict:
    return {"items": refdata.search(q, max(1, min(limit, 50)))}
