"""Customer configuration over HTTP (M15): provider master, payer master and coding conventions.

Changing anything is for tenant admins (`admin:tenant`). A record takes effect only after someone other than its
author has reviewed it and approved it, and the author, reviewer and approver are the signed-in people who made each
call (see `policies_api._actor`). Anyone who can read may see what is in force and replay an encounter against the
record versions it was decided under.
"""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from . import customer_config
from .policies.registry import (
    NoEffectiveRule,
    RegistryError,
    RuleApprovalError,
    RuleImmutableError,
)

router = APIRouter(prefix="/customer-config", tags=["customer-config"])
PUBLIC = ("record_id", "id", "version", "kind", "market", "title", "effective_from", "effective_to", "content")


def _ws():
    from .api import ws
    return ws()


def _reg() -> customer_config.ConfigRegistry:
    return customer_config.registry(_ws().root)


def _gate(x_user_email: str | None) -> None:
    from .api import _admin_gate
    _admin_gate(x_user_email)


def _who(x_user_email: str | None, acting_as: str | None = None) -> str:
    from .policies_api import _actor
    return _actor(x_user_email, acting_as)


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (KeyError, NoEffectiveRule) as e:
        raise HTTPException(404, str(e).strip("'\"")) from e
    except (RuleImmutableError, RuleApprovalError) as e:
        raise HTTPException(409, str(e)) from e
    except (RegistryError, ValueError) as e:
        raise HTTPException(422, str(e)) from e


class Record(BaseModel):
    kind: str = Field(max_length=20)
    market: str | None = Field(default=None, max_length=10)
    id: str | None = Field(default=None, max_length=80)
    title: str | None = Field(default=None, max_length=200)
    source: str = Field(min_length=3, max_length=300)
    effective_from: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    effective_to: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    content: dict


class Draft(BaseModel):
    record: Record
    acting_as: str | None = Field(default=None, max_length=200)


class Changes(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    source: str | None = Field(default=None, min_length=3, max_length=300)
    effective_from: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    effective_to: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    content: dict | None = None
    acting_as: str | None = Field(default=None, max_length=200)

    def fields(self) -> dict:
        return {k: v for k, v in self.model_dump(exclude={"acting_as"}).items() if v is not None}


class Step(BaseModel):
    acting_as: str | None = Field(default=None, max_length=200)


class Retire(BaseModel):
    reason: str = Field(min_length=3, max_length=500)
    effective_to: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    acting_as: str | None = Field(default=None, max_length=200)


def _market(given: str | None) -> str:
    """The record's market: the workspace's own when it has chosen one, else it must be said."""
    markets = customer_config.markets_of(_ws().root)
    if given:
        m = given.strip().upper()
        if m not in markets:
            raise HTTPException(422, f"this workspace works in {' and '.join(markets)}; a record cannot be for {m}")
        return m
    if len(markets) == 1:
        return markets[0]
    raise HTTPException(422, "say which market the record is for (US or IN): this workspace has not chosen one")


# ------------------------------------------------------------------------------------------------ reads

@router.get("")
def overview(x_user_email: str | None = Header(default=None)) -> dict:
    """Everything an admin needs for the setup screen: every record with its status, and what is in force today."""
    _gate(x_user_email)
    from .edits import PAYERS
    root = _ws().root
    records = _call(_reg().all)
    today = customer_config.export(root)
    return {"markets": list(customer_config.markets_of(root)), "kinds": list(customer_config.KINDS),
            "convention_types": list(customer_config.CONVENTION_TYPES), "edit_packs": sorted(PAYERS),
            "in_force": {k: today[k] for k in ("as_of", "fingerprint", "counts")},
            "waiting": {s: sum(1 for r in records if r["status"] == s) for s in ("draft", "review", "approved")},
            "records": records}


@router.get("/records")
def records(kind: str | None = None, status: str | None = None, market: str | None = None,
            x_user_email: str | None = Header(default=None)) -> list[dict]:
    _gate(x_user_email)
    rows = _call(_reg().all, market, status)
    return [r for r in rows if kind is None or r["kind"] == kind]


@router.get("/records/{ref}")
def record(ref: str, x_user_email: str | None = Header(default=None)) -> dict:
    _gate(x_user_email)
    return _call(_reg().get, ref)


@router.get("/effective")
def effective(as_of: str | None = None, kind: str | None = None) -> dict:
    """What is in force on a date (today when omitted). For pickers and for anyone checking a rule."""
    root = _ws().root
    rows = _call(customer_config.effective, root, as_of, kind)
    return {"snapshot": _call(customer_config.snapshot, root, as_of), "records": [_public(r) for r in rows]}


def _public(r: dict) -> dict:
    """A record as any reader may see it: no tax id, and none of the review trail."""
    out = {k: r.get(k) for k in PUBLIC}
    out["content"] = {k: v for k, v in (r.get("content") or {}).items() if k != "tax_id"}
    return out


@router.get("/export")
def export(as_of: str | None = None, x_user_email: str | None = Header(default=None)) -> dict:
    """The configuration in force on a date with who wrote, reviewed and approved each record."""
    _gate(x_user_email)
    return _call(customer_config.export, _ws().root, as_of)


@router.get("/diff")
def diff(a: str, b: str, x_user_email: str | None = Header(default=None)) -> dict:
    _gate(x_user_email)
    reg = _reg()
    ra, rb = _call(reg.get, a), _call(reg.get, b)
    if ra["id"] != rb["id"]:
        raise HTTPException(422, "compare two versions of the same record")
    return {"a": ra["record_id"], "b": rb["record_id"], "changes": customer_config.diff(ra, rb)}


@router.get("/replay/{eid}")
def replay(eid: str) -> dict:
    """What the configuration said about an encounter, from the record versions it was decided under, beside what
    today's configuration for the same date of service would say. No note text is returned."""
    w = _ws()
    view = w.view(eid)
    if view is None:
        raise HTTPException(404, f"unknown encounter {eid}")
    recorded = view.get("customer_config") or None
    codes = [c["code"] for c in (view.get("result") or {}).get("codes") or [] if isinstance(c, dict) and c.get("code")]
    text = view.get("text") or ""
    dos = next(((e.get("payload") or {}).get("date_of_service") for e in w.audit(eid)
                if e["event_type"] == "EncounterReceived"), None)
    try:
        then = customer_config.replay(w.root, recorded, codes, text)
    except RegistryError as e:
        then = {"error": str(e)}
    now_snap = customer_config.snapshot(w.root, dos)
    now = customer_config.replay(w.root, now_snap, codes, text)
    return {"encounter_id": eid, "date_of_service": dos, "codes": codes, "recorded": recorded, "then": then,
            "today": {"snapshot": now_snap, **now},
            "same": "error" not in then and then["records"] == now["records"]}


# ------------------------------------------------------------------------------------------------ lifecycle

@router.post("/drafts")
def create_draft(body: Draft, x_user_email: str | None = Header(default=None)) -> dict:
    _gate(x_user_email)
    rec = body.record.model_dump(exclude_none=True)
    rec["market"] = _market(body.record.market)
    return _call(_reg().create_draft, rec, _who(x_user_email, body.acting_as), rule_id=body.record.id)


@router.put("/drafts/{ref}")
def update_draft(ref: str, body: Changes, x_user_email: str | None = Header(default=None)) -> dict:
    _gate(x_user_email)
    return _call(_reg().update_draft, ref, author=_who(x_user_email, body.acting_as), **body.fields())


@router.post("/{ref}/submit-review")
def submit_review(ref: str, body: Step | None = None, x_user_email: str | None = Header(default=None)) -> dict:
    """The caller becomes the reviewer; the author cannot review their own record."""
    _gate(x_user_email)
    return _call(_reg().submit_review, ref, _who(x_user_email, body.acting_as if body else None))


@router.post("/{ref}/approve")
def approve(ref: str, body: Step | None = None, x_user_email: str | None = Header(default=None)) -> dict:
    """The caller becomes the approver; the author cannot approve their own record."""
    _gate(x_user_email)
    return _call(_reg().approve, ref, _who(x_user_email, body.acting_as if body else None))


@router.post("/{ref}/publish")
def publish(ref: str, x_user_email: str | None = Header(default=None)) -> dict:
    _gate(x_user_email)
    return _call(_reg().publish, ref)


@router.post("/{ref}/revise")
def revise(ref: str, body: Changes, x_user_email: str | None = Header(default=None)) -> dict:
    """A new draft version of a published record. The published version stays in force until the new one is
    published, and stays readable afterwards."""
    _gate(x_user_email)
    return _call(_reg().revise, ref, body.fields(), author=_who(x_user_email, body.acting_as))


@router.post("/{ref}/retire")
def retire(ref: str, body: Retire, x_user_email: str | None = Header(default=None)) -> dict:
    _gate(x_user_email)
    return _call(_reg().retire, ref, _who(x_user_email, body.acting_as), body.reason, effective_to=body.effective_to)
