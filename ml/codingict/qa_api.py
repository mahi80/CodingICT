"""QA sample endpoints under /qa. Auditing needs the auditor role (see api._permission_for)."""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

router = APIRouter(prefix="/qa", tags=["qa"])


def _qa():
    from .api import ws
    from .qa import QA
    return QA(ws().root)


class Draw(BaseModel):
    pct: float = Field(default=5.0, gt=0, le=100)
    minimum: int = Field(default=3, ge=0, le=100)


@router.post("/sample")
def sample(body: Draw) -> dict:
    from .api import ws
    return _qa().draw(ws(), body.pct, body.minimum)


@router.get("/items")
def items(week: str | None = None) -> list[dict]:
    return _qa().items(week)


@router.get("/items/{eid}/note")
def note(eid: str) -> dict:
    from .api import ws
    return _qa().note_for_audit(ws(), eid)


class Audit(BaseModel):
    codes: list[str] = Field(min_length=1, max_length=40)
    note: str = Field(default="", max_length=2000)


@router.post("/items/{eid}/audit")
def audit(eid: str, body: Audit, x_user_email: str | None = Header(default=None)) -> dict:
    from .api import BACKEND_TOKEN, users, ws
    if BACKEND_TOKEN:
        u = users().get((x_user_email or "").lower())
        if not u or u.get("role") not in ("auditor", "supervisor", "tenant_admin", "platform_admin"):
            raise HTTPException(403, "only an auditor, team lead or admin can record a QA audit")
    try:
        return _qa().audit(ws(), eid, (x_user_email or "local-user").lower(), body.codes, body.note)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.get("/report")
def report(week: str | None = None) -> dict:
    return _qa().report(week)
