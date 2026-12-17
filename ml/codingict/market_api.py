"""GET /market for everyone signed in; POST /market to change it needs tenant-admin rights."""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from . import market

router = APIRouter(tags=["market"])


class Choice(BaseModel):
    market: str


@router.get("/market")
def current() -> dict:
    from .api import ws
    return market.get(ws().root)


@router.post("/market")
def choose(body: Choice, x_user_email: str | None = Header(default=None)) -> dict:
    from .api import _permission_gate, ws
    _permission_gate(x_user_email, "admin:tenant")
    try:
        return market.set_market(ws().root, body.market, (x_user_email or "local-user").lower())
    except ValueError as e:
        raise HTTPException(422, str(e))
