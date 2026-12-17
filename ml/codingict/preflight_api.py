"""GET /preflight : run the pre-meeting check."""
from __future__ import annotations

from fastapi import APIRouter

from . import preflight

router = APIRouter(tags=["preflight"])


@router.get("/preflight")
def check() -> dict:
    from .api import ws
    return preflight.run(ws())
