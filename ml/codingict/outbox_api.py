"""Outbox endpoints.

POST /encounters/{eid}/send     queue a finalized claim for the billing endpoint (BILLING_WEBHOOK_URL)
GET  /outbox                    messages and their state
POST /outbox/run                send what is due now (admin)
POST /outbox/{mid}/requeue      send a dead message again (admin)
Signing uses OUTBOX_SIGNING_SECRET; without it nothing is sent.
"""
from __future__ import annotations

import os
from functools import lru_cache

from fastapi import APIRouter, Header, HTTPException

from .outbox import NotApproved, Outbox, run_once

router = APIRouter(tags=["outbox"])


@lru_cache(maxsize=4)
def _box(root: str) -> Outbox:
    from pathlib import Path
    return Outbox(Path(root) / "outbox.sqlite")


def box() -> Outbox:
    from .api import ws
    return _box(str(ws().root))


def approval_of(claim: dict) -> str:
    return "human" if claim.get("source") == "coder" else "rules_and_router" if claim.get("source") == "autonomous" else ""


@router.post("/encounters/{eid}/send")
def send(eid: str, x_user_email: str | None = Header(default=None)) -> dict:
    from .api import ws
    v = ws().view(eid)
    if v is None:
        raise HTTPException(404, "unknown encounter")
    claim = v.get("claim")
    if not claim:
        raise HTTPException(409, "This encounter has no finalized claim yet.")
    target = os.environ.get("BILLING_WEBHOOK_URL", "")
    if not target:
        raise HTTPException(409, "No billing endpoint is configured (BILLING_WEBHOOK_URL).")
    try:
        msg = box().enqueue(claim, target, approval_of(claim))
    except NotApproved as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    if not msg["duplicate"]:
        ws()._event(eid, "ClaimQueuedForBilling", {"message_id": msg["id"], "idempotency_key": msg["key"],
                                                   "approval": msg["approval"]}, x_user_email)
    return msg


@router.get("/outbox")
def listing(state: str | None = None, limit: int = 100) -> dict:
    b = box()
    return {"counts": b.counts(), "messages": b.list(state, min(max(limit, 1), 500)),
            "signing_configured": bool(os.environ.get("OUTBOX_SIGNING_SECRET"))}


@router.post("/outbox/run")
def run(x_user_email: str | None = Header(default=None)) -> dict:
    from .api import _admin_gate
    _admin_gate(x_user_email)
    return run_once(box(), os.environ.get("OUTBOX_SIGNING_SECRET", ""))


@router.post("/outbox/{mid}/requeue")
def requeue(mid: str, x_user_email: str | None = Header(default=None)) -> dict:
    from .api import _admin_gate
    _admin_gate(x_user_email)
    try:
        return box().requeue(mid)
    except ValueError as e:
        raise HTTPException(409, str(e))
