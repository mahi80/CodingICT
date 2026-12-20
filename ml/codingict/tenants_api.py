"""Platform admin endpoints for tenant membership (see memberships.py). Every path is under /platform/, which the
API's role gate already limits to platform admins."""
from __future__ import annotations

from functools import lru_cache

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .memberships import MembershipError, TenantDirectory, source
from .once import built_once

router = APIRouter(prefix="/platform", tags=["platform"])


@built_once
@lru_cache(maxsize=1)
def directory() -> TenantDirectory:
    from .api import ARTIFACTS
    return TenantDirectory(ARTIFACTS / "tenants.sqlite")


def _actor(email: str | None) -> str:
    return (email or "local-admin").strip().lower()


def _call(fn, *a):
    try:
        return fn(*a)
    except LookupError as e:
        raise HTTPException(404, f"not found: {e}")
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except MembershipError as e:
        raise HTTPException(400, str(e))


class TenantIn(BaseModel):
    id: str = Field(max_length=60)
    name: str = Field(max_length=200)


class Evidence(BaseModel):
    evidence: str = Field(default="", max_length=1000)


class Member(BaseModel):
    email: str = Field(max_length=320)


@router.get("/tenants")
def list_tenants():
    return {"source": source(), "tenants": directory().list()}


@router.post("/tenants")
def register(body: TenantIn, x_user_email: str | None = Header(default=None)):
    return _call(directory().register, body.id, body.name, _actor(x_user_email))


@router.post("/tenants/{tenant_id}/verify")
def verify(tenant_id: str, body: Evidence, x_user_email: str | None = Header(default=None)):
    return _call(directory().verify, tenant_id, _actor(x_user_email), body.evidence)


@router.post("/tenants/{tenant_id}/suspend")
def suspend(tenant_id: str, body: Evidence, x_user_email: str | None = Header(default=None)):
    return _call(directory().suspend, tenant_id, _actor(x_user_email), body.evidence)


@router.post("/tenants/{tenant_id}/members")
def assign(tenant_id: str, body: Member, x_user_email: str | None = Header(default=None)):
    return _call(directory().assign, body.email, tenant_id, _actor(x_user_email))


@router.post("/members/remove")
def remove(body: Member, x_user_email: str | None = Header(default=None)):
    return _call(directory().remove, body.email, _actor(x_user_email))


@router.get("/tenants/events")
def events():
    return directory().events()


@router.get("/tenants/migration-plan")
def migration_plan():
    """Who would land where under the old email-domain rule, for registering tenants deliberately."""
    from .api import users
    return TenantDirectory.plan_from_domains([u["email"] for u in users().all()])
