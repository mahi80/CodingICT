"""US claims API under /rcm: build an 837P from a coded encounter, submit, read 999/277CA/835, work denials."""
from __future__ import annotations

import logging
from functools import lru_cache

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .once import built_once
from .rcm.claims import RcmError, UsClaims

router = APIRouter(prefix="/rcm", tags=["rcm"])
logger = logging.getLogger(__name__)


@built_once
@lru_cache(maxsize=4)
def _store(root: str) -> UsClaims:
    from pathlib import Path
    return UsClaims(Path(root) / "us_claims.sqlite")


def store() -> UsClaims:
    from .api import ws
    return _store(str(ws().root))


def _who(x: str | None) -> str:
    return (x or "local-user").lower()


def _call(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except RcmError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


SYNTHETIC = {
    "billing_provider": {"name": "Demo Family Practice (fictional)", "npi": "1234567893", "tax_id": "123456789",
                         "address": {"line": "100 Example Ave", "city": "Springfield", "state": "IL", "zip": "62701"}},
    "subscriber": {"first": "Alex", "last": "Demo", "member_id": "SBX000111", "dob": "1970-05-14", "sex": "F",
                   "address": {"line": "12 Sample St", "city": "Springfield", "state": "IL", "zip": "62704"}},
    "payer": {"name": "Sandbox Health Plan (fictional)", "payer_id": "SBX01"},
    "place_of_service": "11", "claim_filing_code": "CI", "em_charge": 150.0,
}


@router.get("/synthetic-details")
def synthetic_details() -> dict:
    """Invented provider, patient and payer for demos. The NPI passes the check digit but belongs to no one."""
    return SYNTHETIC


class NewClaim(BaseModel):
    encounter_id: str | None = Field(default=None, max_length=64)
    billing_provider: dict
    subscriber: dict
    payer: dict
    service_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    place_of_service: str = Field(default="11", max_length=2)
    claim_filing_code: str = Field(default="CI", max_length=2)
    diagnoses: list[str] | None = Field(default=None, max_length=12)
    lines: list[dict] | None = Field(default=None, max_length=50)
    em_charge: float | None = Field(default=None, gt=0, lt=1e7)
    filing_limit_days: int | None = Field(default=None, ge=30, le=1095)
    sandbox_scenario: str | None = Field(default=None, max_length=30)


def _audit(eid: str | None, claim: dict | None) -> dict | None:
    if not claim:
        return None
    import hashlib
    import json
    from .api import ws
    v = ws().view(eid) or {}
    text = (v.get("input") or {}).get("text") or v.get("text") or ""
    return {"encounter_id": eid, "chart_sha256": hashlib.sha256(str(text).encode()).hexdigest() if text else None,
            "model": claim.get("model") or v.get("model"), "codes": [d["code"] for d in claim.get("icd10", [])],
            "em": (claim.get("em") or {}).get("code"), "source": claim.get("source"),
            "reviewer": claim.get("reviewer") or claim.get("by"), "flow": v.get("flow_id") or v.get("flow"),
            "rules": [r.get("rule") if isinstance(r, dict) else r for r in (claim.get("rules_applied") or [])][:50],
            "codeset": json.dumps(claim.get("codeset") or "as configured")}


@router.post("/claims")
def create(body: NewClaim, x_user_email: str | None = Header(default=None)) -> dict:
    enc = None
    if body.encounter_id:
        from .api import _final_claim
        enc = _final_claim(body.encounter_id)
    data = body.model_dump(exclude_none=True)
    if not enc and not data.get("diagnoses"):
        raise HTTPException(422, "give an encounter_id of a finalized encounter, or the diagnoses")
    c = _call(store().create, _who(x_user_email), data, enc, _audit(body.encounter_id, enc))
    from .case_registry import attach_quietly
    bp = c.get("billing_provider") or {}
    c["case_id"] = attach_quietly(
        "us_claim", c["id"], _who(x_user_email), via=("encounter", c.get("encounter_id")), market="US",
        payer=(c.get("payer") or {}).get("name") or "unknown", product=(c.get("payer") or {}).get("payer_id") or "unknown",
        service_date=c["service_date"], setting="outpatient",
        organisation={"id": "npi-" + str(bp.get("npi") or "unknown"), "kind": "other", "name": (bp.get("name") or None)},
        metadata={"organisation_verified": False})
    return _shown(store(), c, x_user_email, "POST /rcm/claims")


@router.get("/claims")
def listing() -> list[dict]:
    return store().list()


def _prebill(s: UsClaims, c: dict) -> dict:
    """The pre-bill report for a claim that has not been sent: the claim against its coded encounter, against the
    workspace's other claims, and against the note's own words (rcm/prebill.py). The check is a help and never
    stands in the way of a claim: if it cannot be run, the report says so and the claim is shown or sent as before."""
    from .rcm import prebill
    try:
        return _prebill_of(s, c)
    except Exception as e:  # noqa: BLE001 - see above; the failure is said in the report and in the log
        logger.error("the pre-bill check failed for claim %s: %s", c.get("id"), type(e).__name__)
        return prebill.unavailable(c)


def _prebill_of(s: UsClaims, c: dict) -> dict:
    from . import customer_config
    from .api import ws
    from .rcm import prebill
    w = ws()
    v = w.view(c["encounter_id"]) if c.get("encounter_id") else None
    v = v if isinstance(v, dict) else {}
    note = (v.get("input") or {}).get("text") or v.get("text")
    final = v.get("claim") or None
    # The day the encounter was coded for: its codes, the payer's edits and the customer's settings were applied as
    # of that day. It is kept with the claim edits of the finished encounter.
    coded_for = ((final or {}).get("edits") or {}).get("date_of_service") or v.get("date_of_service")
    day = str(c.get("service_date"))[:10]
    differ = bool(coded_for) and str(coded_for)[:10] != day and (
        (customer_config.snapshot(w.root, day) or {}).get("fingerprint")
        != (customer_config.snapshot(w.root, str(coded_for)[:10]) or {}).get("fingerprint"))
    return prebill.check(c, final=final, note=note or None, encounter_date=coded_for, settings_differ=differ,
                         others=s.others_on(c), others_complete=s.all_looked_through())


def _note_shown(c: dict, report: dict, who: str | None, via: str) -> None:
    """A report that quotes the note has shown this person words of the encounter's note. That is a read of the
    encounter, and it goes into the read-access log as one, under the encounter. (The read of the claim itself is
    recorded by the request gate, under the claim.) `via` is the request, as "METHOD /path"."""
    if not any((f.get("refs") or {}).get("note") for f in report["look"]):
        return
    from . import access_log
    from .api import ws
    method, path = via.split(" ", 1)
    try:
        access_log.record(ws().root, method, path, who, 200, ("encounter", str(c["encounter_id"])))
    except Exception as e:  # noqa: BLE001 - never fail the request; say so loudly instead (as api.py does)
        logger.error("access log write failed for the note shown with claim %s: %s", c.get("id"), type(e).__name__)


def _shown(s: UsClaims, c: dict, who: str | None, via: str) -> dict:
    """A claim as the claims page gets it: with the pre-bill report while sending is still ahead."""
    from .rcm.prebill import SENDABLE
    if c.get("state") in SENDABLE:
        c["prebill"] = _prebill(s, c)
        _note_shown(c, c["prebill"], who, via)
    return c


@router.get("/claims/{cid}")
def one(cid: str, x_user_email: str | None = Header(default=None)) -> dict:
    s = store()
    return _shown(s, _call(s.get, cid), x_user_email, f"GET /rcm/claims/{cid}")


@router.get("/claims/{cid}/prebill")
def prebill_check(cid: str, x_user_email: str | None = Header(default=None)) -> dict:
    """What to fix and what to look at before this claim is sent. For a claim that has not been sent."""
    from .rcm.prebill import SENDABLE
    s = store()
    c = _call(s.get, cid)
    if c["state"] not in SENDABLE:
        raise HTTPException(409, f"this claim is {c['state']}: the check is for a claim that has not been sent")
    report = _prebill(s, c)
    _note_shown(c, report, x_user_email, f"GET /rcm/claims/{cid}/prebill")
    return report


@router.patch("/claims/{cid}")
def edit(cid: str, body: dict, x_user_email: str | None = Header(default=None)) -> dict:
    s = store()
    return _shown(s, _call(s.update, cid, _who(x_user_email), body), x_user_email, f"PATCH /rcm/claims/{cid}")


class Submit(BaseModel):
    sandbox_scenario: str | None = Field(default=None, max_length=30)


@router.post("/claims/{cid}/submit")
def submit(cid: str, body: Submit, x_user_email: str | None = Header(default=None)) -> dict:
    from .rcm import adapters, sandbox
    s = store()
    if body.sandbox_scenario:
        if body.sandbox_scenario not in sandbox.SCENARIOS:
            raise HTTPException(422, f"scenario must be one of {', '.join(sandbox.SCENARIOS)}")
        _call(s.set_sandbox_scenario, cid, body.sandbox_scenario)
    from .rcm.prebill import SENDABLE
    c = _call(s.get, cid)
    report = _prebill(s, c) if c["state"] in SENDABLE else None
    # The findings a person sent the claim with. None when there was no report to look at: not the same as none open.
    seen = [f["id"] for f in report["look"]] if report and not report.get("failed") else None
    out = _call(s.submit, cid, _who(x_user_email), prebill_open=seen)
    out["dispatch"] = s.dispatch(adapters.configured(s), ehr=adapters.ehr())
    # A claim that came straight back rejected is to be sent again: it is shown with the check, like any other.
    return {**_shown(s, s.get(cid), x_user_email, f"POST /rcm/claims/{cid}/submit"), "dispatch": out["dispatch"]}


@router.get("/sandbox/scenarios")
def scenarios() -> dict:
    from .rcm import sandbox
    return sandbox.SCENARIOS


@router.get("/files/{fid}")
def file(fid: str) -> dict:
    return {"id": fid, "text": _call(store().file_text, fid)}


class Inbound(BaseModel):
    text: str = Field(min_length=106, max_length=5_000_000)


@router.post("/inbound")
def inbound(body: Inbound, x_user_email: str | None = Header(default=None)) -> dict:
    """Paste or post a 999, 277CA or 835 received from the clearinghouse."""
    return _call(store().receive, body.text, _who(x_user_email))


class Corrected(BaseModel):
    changes: dict = Field(default_factory=dict)
    reason: str = Field(max_length=1000)


@router.post("/claims/{cid}/corrected")
def corrected(cid: str, body: Corrected, x_user_email: str | None = Header(default=None)) -> dict:
    c = _call(store().corrected_claim, cid, _who(x_user_email), body.changes, body.reason)
    from .case_registry import registry
    try:  # the corrected claim belongs to the same case as the claim it replaces
        case = registry().case_of("us_claim", cid)
        if case and c.get("id") and c["id"] != cid:
            registry().link(case, "us_claim", c["id"], _who(x_user_email))
        c["case_id"] = case
    except Exception:
        c["case_id"] = None
    return _shown(store(), c, x_user_email, f"POST /rcm/claims/{cid}/corrected")


def _evidence(c: dict) -> list[dict]:
    if not c.get("encounter_id"):
        return []
    try:
        from .api import ws
        v = ws().view(c["encounter_id"]) or {}
    except Exception:
        return []
    out = []
    for d in ((v.get("claim") or {}).get("icd10") or []):
        for e in (d.get("evidence") or [])[:2]:
            out.append({"code": d["code"], "text": e.get("text") if isinstance(e, dict) else str(e)})
    return out[:12]


@router.get("/claims/{cid}/appeal-packet")
def appeal_packet(cid: str) -> dict:
    s = store()
    c = _call(s.get, cid)
    return _call(s.appeal_packet, cid, _evidence(c))


class Appeal(BaseModel):
    text: str = Field(min_length=20, max_length=50_000)


@router.post("/claims/{cid}/appeal")
def appeal(cid: str, body: Appeal, x_user_email: str | None = Header(default=None)) -> dict:
    return _call(store().appeal, cid, _who(x_user_email), body.text)


class Close(BaseModel):
    outcome: str = Field(pattern="^(closed|written_off)$")
    note: str = Field(max_length=2000)


@router.post("/claims/{cid}/close")
def close(cid: str, body: Close, x_user_email: str | None = Header(default=None)) -> dict:
    """`closed` closes the claim. `written_off` only records a request: a different signed-in person approves it."""
    return _call(store().close, cid, _who(x_user_email), body.outcome, body.note)


class Reason(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


@router.post("/claims/{cid}/write-off/approve")
def approve_write_off(cid: str, x_user_email: str | None = Header(default=None)) -> dict:
    """The approver is the signed-in person making this call; the person who asked cannot approve."""
    return _call(store().approve_write_off, cid, _who(x_user_email))


@router.post("/claims/{cid}/write-off/reject")
def reject_write_off(cid: str, body: Reason, x_user_email: str | None = Header(default=None)) -> dict:
    return _call(store().reject_write_off, cid, _who(x_user_email), body.reason)


@router.get("/outbox")
def outbox(status: str | None = None) -> list[dict]:
    return store().outbox(status)


@router.post("/outbox/dispatch")
def dispatch() -> dict:
    from .rcm import adapters
    s = store()
    return s.dispatch(adapters.configured(s), ehr=adapters.ehr())


class Resolve(BaseModel):
    outcome: str = Field(pattern="^(sent|requeue|cancelled)$")
    note: str = Field(max_length=1000)


@router.post("/outbox/{mid}/resolve")
def resolve(mid: str, body: Resolve, x_user_email: str | None = Header(default=None)) -> dict:
    return _call(store().resolve_send, mid, _who(x_user_email), body.outcome, body.note)


class Eligibility(BaseModel):
    billing_provider: dict
    subscriber: dict
    payer: dict
    on: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    scenario: str = Field(default="active", max_length=20)
    claim_id: str | None = Field(default=None, max_length=40)


@router.post("/eligibility")
def eligibility(body: Eligibility, x_user_email: str | None = Header(default=None)) -> dict:
    return _call(store().check_eligibility, _who(x_user_email), body.billing_provider, body.subscriber, body.payer,
                 body.on, body.scenario, body.claim_id)


@router.post("/claims/{cid}/eligibility")
def claim_eligibility(cid: str, body: Submit, x_user_email: str | None = Header(default=None)) -> dict:
    s = store()
    c = _call(s.get, cid)
    _call(s.check_eligibility, _who(x_user_email), c["billing_provider"], c["subscriber"], c["payer"], c["service_date"],
          body.sandbox_scenario or "active", cid)
    return _shown(s, s.get(cid), x_user_email, f"POST /rcm/claims/{cid}/eligibility")


@router.get("/silent")
def silent(days: int = 30) -> list[dict]:
    return store().silent(days)


@router.post("/claims/{cid}/status")
def status(cid: str, body: Submit, x_user_email: str | None = Header(default=None)) -> dict:
    return _call(store().status_inquiry, cid, _who(x_user_email), body.sandbox_scenario or "pending")


@router.get("/inquiry-scenarios")
def inquiry_scenarios() -> dict:
    from .rcm import inquiry
    return {"eligibility": inquiry.ELIGIBILITY_SCENARIOS, "status": inquiry.STATUS_SCENARIOS}


@router.post("/claims/{cid}/ehr")
def writeback(cid: str, x_user_email: str | None = Header(default=None)) -> dict:
    from .rcm import adapters
    s = store()
    _call(s.writeback, cid, _who(x_user_email))
    d = s.dispatch(None, ehr=adapters.ehr())
    return {**_shown(s, s.get(cid), x_user_email, f"POST /rcm/claims/{cid}/ehr"), "dispatch": d,
            "ehr_configured": adapters.ehr() is not None}


@router.get("/metrics")
def metrics() -> dict:
    return store().metrics()


@router.get("/carc")
def carc_table() -> dict:
    from .rcm import carc
    return {"codes": {k: {"category": v[0], "text": v[1]} for k, v in carc.CARC.items()}, "actions": carc.ACTION}
