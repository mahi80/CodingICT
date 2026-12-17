"""GET /codeset/check?code=&date_of_service= : is this code valid in the ICD-10-CM edition in force on that date."""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, HTTPException

from . import codeset

router = APIRouter()


@router.get("/codeset/check")
def check(code: str, date_of_service: str) -> dict:
    try:
        dt.date.fromisoformat(date_of_service[:10])
    except ValueError:
        raise HTTPException(422, "date_of_service must be YYYY-MM-DD")
    return codeset.check(code.strip().upper(), date_of_service)


@router.get("/codeset/editions")
def editions() -> dict:
    return {"loaded": [f"FY{y}" for y in codeset.available()]}
