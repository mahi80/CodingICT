"""Model release endpoints (Milestone 9): status and ledger, shadow comparison, nominate, approve, reject, roll back.
Every change is admin-only, and approval needs a second person."""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from . import releases

router = APIRouter(prefix="/releases", tags=["releases"])


class Note(BaseModel):
    note: str = Field(default="", max_length=1000)


class Rollback(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)
    to: str | None = Field(default=None, max_length=120)


def _who(x_user_email: str | None) -> str:
    from .api import _admin_gate
    _admin_gate(x_user_email)
    return (x_user_email or "local-user").lower()


def _run(fn, *a):
    try:
        return fn(*a)
    except releases.ReleaseError as e:
        raise HTTPException(409, str(e)) from e
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e


@router.get("")
def status() -> dict:
    from .api import ws
    return releases.status(ws())


@router.post("/{model}/shadow")
def run_shadow(model: str, limit: int = 200, x_user_email: str | None = Header(default=None)) -> dict:
    from .api import ws
    _who(x_user_email)
    return _run(releases.shadow, ws(), model, limit)


@router.post("/{model}/nominate")
def nominate(model: str, body: Note, x_user_email: str | None = Header(default=None)) -> dict:
    from .api import ws
    return _run(releases.nominate, ws(), model, _who(x_user_email), body.note or "nominated by an admin")


@router.post("/{model}/approve")
def approve(model: str, body: Note, x_user_email: str | None = Header(default=None)) -> dict:
    from .api import ws
    return _run(releases.approve, ws(), model, _who(x_user_email), body.note)


@router.post("/{model}/reject")
def reject(model: str, body: Note, x_user_email: str | None = Header(default=None)) -> dict:
    from .api import ws
    return _run(releases.reject, ws(), model, _who(x_user_email), body.note or "rejected")


@router.post("/rollback")
def rollback(body: Rollback, x_user_email: str | None = Header(default=None)) -> dict:
    from .api import ws
    return _run(releases.rollback, ws(), _who(x_user_email), body.reason, body.to)
