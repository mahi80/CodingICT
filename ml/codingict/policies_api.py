"""HTTP admin surface for the policy rule registry.

All routes are admin-only (``admin:tenant``): list/inspect rules and effective history, and drive the
draft -> review -> approved -> published -> superseded/retired lifecycle. The same handlers are
mounted under both ``/policy-registry`` and the shorter alias ``/policies/registry``.

The author, reviewer and approver are the signed-in people who made each call. A name sent in the body is refused
when it is not the caller's own, so the review separation the registry enforces cannot be met by one person.
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Header, HTTPException

from .policies import RuleRegistry
from .policies.registry import NoEffectiveRule, RegistryError, RuleApprovalError, RuleImmutableError

router = APIRouter(tags=["policy-registry"])
REGISTRY_PATH: str | None = None


def _registry() -> RuleRegistry:
    if REGISTRY_PATH:
        return RuleRegistry(REGISTRY_PATH)
    env = (os.environ.get("CODINGICT_RULE_REGISTRY") or "").strip()
    if env:
        return RuleRegistry(env)
    from .api import ws
    return RuleRegistry(ws().root / "rule_registry.json")


def _gate(x_user_email: str | None) -> None:
    from .api import _admin_gate
    _admin_gate(x_user_email)


def _actor(x_user_email: str | None, explicit: str | None = None) -> str:
    """Who is acting. With sign-in on it is always the signed-in person: a name in the request body cannot stand in for
    someone else, or one admin could be author, reviewer and approver alone. Without sign-in (local development)
    there is no identity to check, so a name in the body is used."""
    from . import api
    signed_in = (x_user_email or "").strip().lower()
    named = (explicit or "").strip().lower()
    if api.BACKEND_TOKEN:
        if named and named != signed_in:
            raise HTTPException(422, "you can only act as yourself: the author, reviewer and approver are taken from "
                                     "the sign-in, not from the request")
        return signed_in
    return named or signed_in or "local-admin"


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except NoEffectiveRule as e:
        raise HTTPException(404, str(e)) from e
    except (RuleImmutableError, RuleApprovalError) as e:
        raise HTTPException(409, str(e)) from e
    except RegistryError as e:
        raise HTTPException(422, str(e)) from e
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/policy-registry")
@router.get("/policies/registry", include_in_schema=False)
def registry_root(x_user_email: str | None = Header(default=None)) -> dict:
    _gate(x_user_email)
    reg = _registry()
    return _call(lambda: {"status": reg.status(), "rules": reg.published()})


@router.get("/policy-registry/status")
@router.get("/policies/registry/status", include_in_schema=False)
def registry_status(x_user_email: str | None = Header(default=None)) -> dict:
    _gate(x_user_email)
    return _call(_registry().status)


@router.get("/policy-registry/rules")
@router.get("/policies/registry/rules", include_in_schema=False)
def registry_rules(market: str | None = None, status: str | None = None,
                   x_user_email: str | None = Header(default=None)) -> list[dict]:
    _gate(x_user_email)
    reg = _registry()
    return _call(reg.all, market, status)


@router.get("/policy-registry/published")
@router.get("/policies/registry/published", include_in_schema=False)
def registry_published(market: str | None = None,
                       x_user_email: str | None = Header(default=None)) -> list[dict]:
    _gate(x_user_email)
    return _call(_registry().published, market)


@router.get("/policy-registry/effective")
@router.get("/policies/registry/effective", include_in_schema=False)
def registry_effective(market: str = "IN", as_of: str | None = None, rule_id: str | None = None,
                       require: bool = False, x_user_email: str | None = Header(default=None)) -> dict:
    _gate(x_user_email)
    reg = _registry()
    return _call(reg.resolve, market, as_of, rule_id=rule_id, require=require)


@router.get("/policy-registry/rules/{ref}")
@router.get("/policies/registry/rules/{ref}", include_in_schema=False)
def registry_rule(ref: str, x_user_email: str | None = Header(default=None)) -> dict:
    _gate(x_user_email)
    return _call(_registry().get, ref)


@router.post("/policy-registry/drafts")
@router.post("/policies/registry/drafts", include_in_schema=False)
def registry_create_draft(body: dict, x_user_email: str | None = Header(default=None)) -> dict:
    _gate(x_user_email)
    payload = dict(body or {})
    rule = payload.pop("rule", None)
    if not isinstance(rule, dict):
        rule = {k: v for k, v in payload.items() if k not in ("author", "rule_id", "version")}
    author = _actor(x_user_email, payload.get("author"))
    return _call(_registry().create_draft, rule, author, rule_id=payload.get("rule_id"),
                 version=payload.get("version"))


@router.put("/policy-registry/drafts/{ref}")
@router.patch("/policy-registry/drafts/{ref}", include_in_schema=False)
@router.put("/policies/registry/drafts/{ref}", include_in_schema=False)
@router.patch("/policies/registry/drafts/{ref}", include_in_schema=False)
def registry_update_draft(ref: str, body: dict, x_user_email: str | None = Header(default=None)) -> dict:
    _gate(x_user_email)
    changes = dict(body or {})
    author = changes.pop("author", None)
    if isinstance(changes.get("rule"), dict):
        changes = {**changes["rule"], **{k: v for k, v in changes.items() if k != "rule"}}
    return _call(_registry().update_draft, ref, author=_actor(x_user_email, author), **changes)


@router.post("/policy-registry/{ref}/submit-review")
@router.post("/policies/registry/{ref}/submit-review", include_in_schema=False)
def registry_submit_review(ref: str, body: dict | None = None,
                           x_user_email: str | None = Header(default=None)) -> dict:
    _gate(x_user_email)
    reviewer = _actor(x_user_email, (body or {}).get("reviewer"))
    return _call(_registry().submit_review, ref, reviewer)


@router.post("/policy-registry/{ref}/approve")
@router.post("/policies/registry/{ref}/approve", include_in_schema=False)
def registry_approve(ref: str, body: dict | None = None,
                     x_user_email: str | None = Header(default=None)) -> dict:
    _gate(x_user_email)
    approver = _actor(x_user_email, (body or {}).get("approver"))
    return _call(_registry().approve, ref, approver)


@router.post("/policy-registry/{ref}/publish")
@router.post("/policies/registry/{ref}/publish", include_in_schema=False)
def registry_publish(ref: str, x_user_email: str | None = Header(default=None)) -> dict:
    _gate(x_user_email)
    return _call(_registry().publish, ref)


@router.post("/policy-registry/{ref}/revise")
@router.post("/policies/registry/{ref}/revise", include_in_schema=False)
def registry_revise(ref: str, body: dict | None = None,
                    x_user_email: str | None = Header(default=None)) -> dict:
    _gate(x_user_email)
    payload = dict(body or {})
    author = _actor(x_user_email, payload.get("author"))
    return _call(_registry().revise, ref, payload.get("rule"), author=author, version=payload.get("version"))


@router.post("/policy-registry/{ref}/retire")
@router.post("/policies/registry/{ref}/retire", include_in_schema=False)
def registry_retire(ref: str, body: dict | None = None,
                    x_user_email: str | None = Header(default=None)) -> dict:
    _gate(x_user_email)
    payload = dict(body or {})
    actor = _actor(x_user_email, payload.get("actor"))
    return _call(_registry().retire, ref, actor, payload.get("reason", ""), effective_to=payload.get("effective_to"))
