"""GET /showcase (the current showcase) and POST /showcase/reset (run the synthetic showcase cases again)."""
from __future__ import annotations

from fastapi import APIRouter, Header

from . import demo

router = APIRouter(tags=["showcase"])


@router.get("/showcase")
def showcase() -> dict:
    from .api import ws
    return demo.load(ws()) or {"cases": [], "created": None}


@router.post("/showcase/reset")
def reset(x_user_email: str | None = Header(default=None)) -> dict:
    from .api import _admin_gate, ws
    _admin_gate(x_user_email)
    return demo.seed(ws())
