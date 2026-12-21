"""Cashless claim endpoints under /tpa. Approvals, denials and settlements need review rights (see api._permission_for)."""
from __future__ import annotations

from functools import lru_cache

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .once import built_once
from .tpa import ClaimError, Claims

def _alert_loop(every: float) -> None:
    import time as _t
    from .tpa.alerts import Sent, run
    while True:
        _t.sleep(every)
        for root in _desk_roots():
            try:
                run(_claims(str(root)), Sent(root / "alerts.sqlite"))
                from .tpa.letters import email_sender
                sender = email_sender()
                _claims(str(root)).dispatch({"email": sender} if sender else {})
            except Exception:  # never kill the worker; the next run retries
                pass


def _desk_roots() -> list:
    """Every workspace that holds a desk: the shared one and, in multi-tenant mode, each tenant's own folder, so one
    tenant's deadlines and letters are handled in that tenant's store and never in another's."""
    from . import tenant as tenancy
    from .api import ARTIFACTS, _shared_ws
    from .db import database_url
    roots = [_shared_ws().root]
    if tenancy.enabled() and (ARTIFACTS / "tenants").is_dir():
        # On PostgreSQL a tenant's desk is in the database, so there is no file to look for: every tenant is visited.
        roots += sorted(p for p in (ARTIFACTS / "tenants").iterdir()
                        if p.is_dir() and (database_url() or (p / "tpa.sqlite").exists()))
    return roots


def _start_alerts() -> None:
    import os
    import threading
    every = float(os.environ.get("ALERT_EVERY_SECONDS", "0") or 0)
    if every > 0:
        threading.Thread(target=_alert_loop, args=(every,), name="tpa-alerts", daemon=True).start()


router = APIRouter(prefix="/tpa", tags=["tpa"], on_startup=[_start_alerts])


@built_once
@lru_cache(maxsize=4)
def _claims(root: str) -> Claims:
    from pathlib import Path
    return Claims(Path(root) / "tpa.sqlite")


def claims() -> Claims:
    from .api import ws
    return _claims(str(ws().root))


def _call(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ClaimError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


def _who(x: str | None) -> str:
    return (x or "local-user").lower()


def _hospital(hospital: str) -> str:
    """Pre-auth, enhancement and the final bill come FROM the hospital, so they are recorded as the hospital's acts.
    The TPA user who keys them in is never the hospital, which keeps approval and settlement with a different party.
    This typed-name form is the desk's keyed-in route; it is never an identity (see _hospital_actor)."""
    return f"hospital:{hospital.strip().lower()}"


def _orgs():
    from . import tenant as tenancy
    from .api import ws
    from .orgs import OrganisationStore
    return OrganisationStore(ws().root / "orgs.sqlite", tenant=tenancy.current.get() or "default")


def _hospital_actor(hospital_name: str, email: str | None, token: str | None, org_id: str | None = None) -> tuple[str, dict | None]:
    """Who is acting for the hospital. A hospital service account (x-hospital-token) or a signed-in member of a
    verified hospital organisation acts as itself (orgs.authenticate_hospital). Otherwise the TPA desk is keying in a
    hospital's request, recorded as hospital:<name> and marked unverified, unless CODINGICT_HOSPITAL_IDENTITY=verified,
    which refuses unverified hospital acts. A claim already tied to a verified hospital accepts only its members."""
    import os
    from .orgs import OrganisationError
    try:
        if token:
            ctx = _orgs().authenticate_hospital(service_token=token, org_id=org_id)
            return ctx["actor"], ctx
        if email:
            try:
                ctx = _orgs().authenticate_hospital(email=email, org_id=org_id)
                return ctx["actor"], ctx
            except PermissionError:
                if org_id:
                    raise
    except (PermissionError, OrganisationError) as e:
        raise HTTPException(403, f"hospital identity: {e}")
    if org_id or os.environ.get("CODINGICT_HOSPITAL_IDENTITY", "").lower() == "verified":
        raise HTTPException(403, "this needs a verified hospital account (a member of the hospital, or its service account)")
    return _hospital(hospital_name), None


def _not_hospital_staff(c: dict, email: str | None) -> None:
    """The hospital's own people never approve, deny or settle that hospital's claims."""
    org = (c.get("hospital_org") or {}).get("id")
    if not org or not email:
        return
    try:
        _orgs().actor_for_organisation(org, "user", email)
    except Exception:
        return
    raise HTTPException(403, "a member of the claiming hospital cannot decide this claim")


def _claim_hospital_actor(c: dict, email: str | None, token: str | None) -> str:
    org = (c.get("hospital_org") or {}).get("id")
    if org:
        return _hospital_actor(c["hospital"], email, token, org)[0]
    actor, ctx = _hospital_actor(c["hospital"], email, token)
    return actor


class Preauth(BaseModel):
    patient: str = Field(min_length=1, max_length=120)
    hospital: str = Field(min_length=1, max_length=160)
    policy_id: str = Field(max_length=64)
    diagnosis: str = Field(min_length=2, max_length=400)
    estimate: float = Field(gt=0, lt=1e9)
    planned_days: int | None = Field(default=None, ge=0, le=365)
    encounter_id: str | None = Field(default=None, max_length=64)
    policy_start: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    admission_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    declared: list[str] = Field(default_factory=list, max_length=20)
    member_id: str | None = Field(default=None, max_length=40)
    hospital_email: str | None = Field(default=None, max_length=200)
    patient_email: str | None = Field(default=None, max_length=200)


class Amount(BaseModel):
    amount: float = Field(ge=0, lt=1e9)
    note: str = Field(default="", max_length=1000)


class Enhance(BaseModel):
    estimate: float = Field(gt=0, lt=1e9)
    reason: str = Field(max_length=1000)
    documents: list[str] = Field(default_factory=list, max_length=20)


class Text(BaseModel):
    text: str = Field(max_length=2000)
    clause: str = Field(default="", max_length=300)


class Discharge(BaseModel):
    bill_text: str = Field(min_length=10, max_length=200_000)
    room_days: int | None = Field(default=None, ge=0, le=365)


@router.get("/claims")
def listing(state: str | None = None) -> list[dict]:
    return claims().list(state)


class Doc(BaseModel):
    doc: str = Field(max_length=40)
    name: str = Field(min_length=1, max_length=200)


@router.post("/claims/{cid}/documents")
def add_document(cid: str, body: Doc, x_user_email: str | None = Header(default=None),
                 x_hospital_token: str | None = Header(default=None)) -> dict:
    c = _call(claims().get, cid)
    return _call(claims().add_document, cid, _claim_hospital_actor(c, x_user_email, x_hospital_token), body.doc, body.name)


@router.post("/claims/{cid}/request-documents")
def request_documents(cid: str, x_user_email: str | None = Header(default=None)) -> dict:
    return _call(claims().request_documents, cid, _who(x_user_email))


@router.get("/reminders")
def reminders() -> list[dict]:
    return claims().reminders_due()


@router.get("/document-types")
def document_types() -> dict:
    from .tpa import documents
    return {"types": documents.DOCS, "required": documents.REQUIRED}


class Reimbursement(BaseModel):
    patient: str = Field(min_length=1, max_length=120)
    hospital: str = Field(min_length=1, max_length=160)
    policy_id: str = Field(max_length=64)
    diagnosis: str = Field(min_length=2, max_length=400)
    bill_text: str = Field(min_length=10, max_length=200_000)
    room_days: int | None = Field(default=None, ge=0, le=365)
    policy_start: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    admission_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    declared: list[str] = Field(default_factory=list, max_length=20)
    member_id: str | None = Field(default=None, max_length=40)
    hospital_email: str | None = Field(default=None, max_length=200)
    patient_email: str | None = Field(default=None, max_length=200)
    accident: bool = False


@router.post("/reimbursements")
def reimbursement(body: Reimbursement, x_user_email: str | None = Header(default=None)) -> dict:
    """Filed by the patient after paying the hospital; recorded as the patient's act."""
    from .e2e import load_policy
    policy = _call(load_policy, body.policy_id)
    c = _call(claims().reimburse, f"patient:{body.patient.strip().lower()}", body.patient, body.hospital, policy,
                 body.policy_id, body.diagnosis, body.bill_text, body.room_days, body.policy_start, body.admission_date,
                 [d[:80] for d in body.declared], body.accident, body.member_id)
    if body.hospital_email or body.patient_email:
        c = _call(claims().set_contacts, c["id"], _who(x_user_email), body.hospital_email, body.patient_email)
    import datetime as dt
    from .case_registry import attach_quietly, hospital_ref
    c["case_id"] = attach_quietly(
        "tpa_claim", c["id"], _who(x_user_email), market="IN",
        payer=str(policy.get("source") or "unknown")[:120], product=body.policy_id, setting="inpatient",
        service_date=body.admission_date or dt.date.today().isoformat(),
        organisation=hospital_ref(body.hospital),  # the name on the patient's bill, never a verified identity
        patient_ref=body.member_id or None, metadata={"organisation_verified": False, "route": "reimbursement"})
    return c


class Refer(BaseModel):
    reasons: list[str] = Field(min_length=1, max_length=20)
    note: str = Field(default="", max_length=2000)


@router.post("/claims/{cid}/refer")
def refer(cid: str, body: Refer, x_user_email: str | None = Header(default=None)) -> dict:
    return _call(claims().refer, cid, _who(x_user_email), body.reasons, body.note)


class Investigate(BaseModel):
    finding: str | None = Field(default=None, max_length=2000)
    assign_to: str | None = Field(default=None, max_length=200)


@router.post("/claims/{cid}/investigation")
def investigation(cid: str, body: Investigate, x_user_email: str | None = Header(default=None)) -> dict:
    to = _who(x_user_email) if (body.assign_to or "").strip().lower() == "me" else body.assign_to
    return _call(claims().investigate, cid, _who(x_user_email), body.finding, to)


class Close(BaseModel):
    outcome: str = Field(pattern="^(cleared|confirmed|inconclusive)$")
    note: str = Field(max_length=2000)


@router.post("/claims/{cid}/close-investigation")
def close_investigation(cid: str, body: Close, x_user_email: str | None = Header(default=None)) -> dict:
    return _call(claims().close_investigation, cid, _who(x_user_email), body.outcome, body.note)


@router.get("/investigations")
def investigations() -> list[dict]:
    return claims().investigations()


@router.get("/outbox")
def outbox(status: str | None = None) -> list[dict]:
    return [{k: v for k, v in m.items() if k != "payload"} | {"to": m["payload"].get("to"), "subject": m["payload"].get("subject")}
            for m in claims().outbox(status)]


@router.post("/outbox/dispatch")
def outbox_dispatch() -> dict:
    from .tpa.letters import email_sender
    sender = email_sender()
    return claims().dispatch({"email": sender} if sender else {})


class Resolve(BaseModel):
    outcome: str = Field(pattern="^(sent|requeue|cancelled)$")
    note: str = Field(max_length=1000)


@router.post("/outbox/{mid}/resolve")
def outbox_resolve(mid: str, body: Resolve, x_user_email: str | None = Header(default=None)) -> dict:
    return _call(claims().resolve_message, mid, _who(x_user_email), body.outcome, body.note)


@router.get("/metrics")
def desk_metrics() -> dict:
    from .tpa.metrics import compute
    return compute(claims())


@router.get("/timeliness")
def timeliness() -> dict:
    return claims().timeliness()


@router.get("/claims/{cid}")
def one(cid: str) -> dict:
    return _call(claims().get, cid)


@router.get("/claims/{cid}/nhcx")
def nhcx_bundle(cid: str, use: str | None = None) -> dict:
    """The claim as an NHCX ClaimBundle (FHIR R4) with a structural check. Not sent anywhere: NHCX is not connected."""
    from .nhcx import check, claim_bundle
    c = _call(claims().get, cid)
    try:
        b = claim_bundle(c, use)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    problems = check(b)
    return {"bundle": b, "problems": problems, "ready": not [x for x in problems if not x.startswith("warning:")],
            "sent": False, "note": "NHCX is not connected: this bundle is built and checked here only. Before sending, the "
                                   "official NHCX/NRCeS validator must pass and the hospital or TPA must be a registered participant."}


@router.post("/claims")
def preauth(body: Preauth, x_user_email: str | None = Header(default=None),
            x_hospital_token: str | None = Header(default=None)) -> dict:
    from .e2e import load_policy
    policy = _call(load_policy, body.policy_id)
    actor, org = _hospital_actor(body.hospital, x_user_email, x_hospital_token)
    c = _call(claims().request, actor, body.patient, body.hospital, policy, body.policy_id, body.diagnosis,
                 body.estimate, body.planned_days, body.encounter_id, body.policy_start, body.admission_date,
                 [d[:80] for d in body.declared], member_id=body.member_id)
    if body.hospital_email or body.patient_email:
        c = _call(claims().set_contacts, c["id"], _who(x_user_email), body.hospital_email, body.patient_email)
    if org:
        c = _call(claims().set_hospital_org, c["id"], actor,
                  {"id": org["organisation_id"], "name": org.get("organisation_name")})
    import datetime as dt
    from .case_registry import attach_quietly, hospital_ref
    c["case_id"] = attach_quietly(
        "tpa_claim", c["id"], _who(x_user_email), via=("encounter", body.encounter_id), market="IN",
        payer=str(policy.get("source") or "unknown")[:120], product=body.policy_id, setting="inpatient",
        service_date=body.admission_date or dt.date.today().isoformat(),
        organisation=({"id": org["organisation_id"], "kind": "hospital", "name": org.get("organisation_name")}
                      if org else hospital_ref(body.hospital)),
        patient_ref=body.member_id or None, metadata={"organisation_verified": bool(org)})
    return c


# The desk's approval ladder: what each level may approve or settle on its own (None = no limit). A processor up to
# one lakh, a team lead up to five, a doctor above that. An admin who also works the desk (small teams) stands at
# the team lead's level: nobody decides as a doctor without holding the physician's role.
DEFAULT_LIMITS = {"coder": 100000.0, "auditor": 0.0, "supervisor": 500000.0, "physician": None, "tenant_admin": None,
                  "platform_admin": 500000.0}
DESK_LEVEL = {"coder": 1, "supervisor": 2, "physician": 3, "platform_admin": 2}
LEVEL_ROLE = {1: "coder", 2: "supervisor", 3: "physician"}


def settings() -> dict:
    """Desk settings from the environment: approval limits by role (null = no limit) and the TDS rate on payments."""
    import json
    import os
    limits = dict(DEFAULT_LIMITS)
    try:
        own = json.loads(os.environ.get("CODINGICT_TPA_LIMITS") or "{}")
    except ValueError:
        own = {}
    limits.update(own if isinstance(own, dict) else {})
    if "platform_admin" not in (own if isinstance(own, dict) else {}):
        limits["platform_admin"] = limits.get("supervisor")     # an admin on the desk stands where the team lead stands
    tds = float(os.environ.get("CODINGICT_TDS_PCT", "10"))
    from .tpa.claims import LEVELS
    return {"limits": limits, "tds_pct": tds,
            "ladder": [{"level": n, "name": LEVELS[n], "role": LEVEL_ROLE[n], "limit": limits.get(LEVEL_ROLE[n])}
                       for n in sorted(LEVELS)],
            "note": "Limits and the TDS rate are your organisation's settings (CODINGICT_TPA_LIMITS, CODINGICT_TDS_PCT); "
                    "confirm the TDS rate with your finance team."}


def _role(email: str | None) -> str | None:
    from .api import BACKEND_TOKEN, users
    if not BACKEND_TOKEN or not email:
        return None
    u = users().get(email.lower())
    return u["role"] if u else None


def _limit(email: str | None) -> float | None:
    role = _role(email)
    return None if role is None else settings()["limits"].get(role)


def _level(email: str | None) -> int | None:
    """The caller's level on the desk's approval ladder. None with no sign-in, where no role is checked anywhere;
    0 for a role that decides nothing on the desk."""
    role = _role(email)
    return None if role is None else DESK_LEVEL.get(role, 0)


def _needs(amount: float) -> str:
    """Who can approve or settle this amount on their own: the lowest level whose limit covers it."""
    for step in settings()["ladder"]:
        if step["limit"] is None or amount <= step["limit"] + 0.005:
            return step["name"]
    return settings()["ladder"][-1]["name"]


@router.get("/alerts")
def alerts_preview() -> dict:
    from .tpa.alerts import collect, smtp_settings
    return {"configured": smtp_settings() is not None, "alerts": collect(claims())}


@router.post("/alerts/send")
def alerts_send(x_user_email: str | None = Header(default=None)) -> dict:
    from .api import ws
    from .tpa.alerts import Sent, run
    return run(claims(), Sent(ws().root / "alerts.sqlite"))


@router.get("/settings")
def desk_settings(x_user_email: str | None = Header(default=None)) -> dict:
    from .tpa.claims import OPEN
    waiting = {n: 0 for n in (1, 2, 3)}
    for c in claims().list():
        if c.get("state") in OPEN:
            waiting[int(c.get("level") or 1)] += 1
    return {**settings(), "your_role": _role(x_user_email), "your_limit": _limit(x_user_email),
            "your_level": _level(x_user_email), "waiting_by_level": waiting}


@router.post("/claims/{cid}/approve")
def approve(cid: str, body: Amount, x_user_email: str | None = Header(default=None)) -> dict:
    _not_hospital_staff(_call(claims().get, cid), x_user_email)
    return _call(claims().approve, cid, _who(x_user_email), body.amount, body.note, _limit(x_user_email),
                 _level(x_user_email), _needs(body.amount))


@router.post("/claims/{cid}/enhance")
def enhance(cid: str, body: Enhance, x_user_email: str | None = Header(default=None),
            x_hospital_token: str | None = Header(default=None)) -> dict:
    c = _call(claims().get, cid)
    return _call(claims().enhance, cid, _claim_hospital_actor(c, x_user_email, x_hospital_token), body.estimate, body.reason, body.documents)


@router.post("/claims/{cid}/query")
def query(cid: str, body: Text, x_user_email: str | None = Header(default=None)) -> dict:
    return _call(claims().query, cid, _who(x_user_email), body.text)


@router.post("/claims/{cid}/deny")
def deny(cid: str, body: Text, x_user_email: str | None = Header(default=None)) -> dict:
    _not_hospital_staff(_call(claims().get, cid), x_user_email)
    return _call(claims().deny, cid, _who(x_user_email), body.text, body.clause, _level(x_user_email))


@router.post("/claims/{cid}/discharge")
def discharge(cid: str, body: Discharge, x_user_email: str | None = Header(default=None),
              x_hospital_token: str | None = Header(default=None)) -> dict:
    c = _call(claims().get, cid)
    return _call(claims().discharge, cid, _claim_hospital_actor(c, x_user_email, x_hospital_token), body.bill_text, body.room_days)


@router.post("/claims/{cid}/settle")
def settle(cid: str, body: Amount, x_user_email: str | None = Header(default=None)) -> dict:
    _not_hospital_staff(_call(claims().get, cid), x_user_email)
    return _call(claims().settle, cid, _who(x_user_email), body.amount, body.note, _limit(x_user_email),
                 _level(x_user_email), _needs(body.amount))


class Why(BaseModel):
    note: str = Field(min_length=3, max_length=1000)


@router.post("/claims/{cid}/pass-up")
def pass_up(cid: str, body: Why, x_user_email: str | None = Header(default=None)) -> dict:
    """One level up the desk's approval ladder (processor, team lead, doctor), with the reason."""
    _not_hospital_staff(_call(claims().get, cid), x_user_email)
    out = _call(claims().pass_up, cid, _who(x_user_email), body.note, _level(x_user_email))
    from . import ladder_ops
    from .tpa.claims import LEVELS
    ladder_ops.send(f"desk.{cid}", f"Claim {cid} is waiting for a {LEVELS[out['level']]}",
                    f"Passed up by {_who(x_user_email)}: {body.note.strip()[:300]}")
    return out


@router.post("/claims/{cid}/send-back")
def send_back(cid: str, body: Why, x_user_email: str | None = Header(default=None)) -> dict:
    """One level down, with a note for the person it goes back to."""
    _not_hospital_staff(_call(claims().get, cid), x_user_email)
    return _call(claims().send_back, cid, _who(x_user_email), body.note, _level(x_user_email))


class Assign(BaseModel):
    to: str | None = Field(default=None, max_length=200)


@router.post("/claims/{cid}/assign")
def assign(cid: str, body: Assign, x_user_email: str | None = Header(default=None)) -> dict:
    to = _who(x_user_email) if (body.to or "").strip().lower() == "me" else body.to
    return _call(claims().assign, cid, _who(x_user_email), to)


class Pay(BaseModel):
    utr: str = Field(max_length=30)
    paid_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    tds_pct: float | None = Field(default=None, ge=0, le=30)
    note: str = Field(default="", max_length=1000)


@router.post("/claims/{cid}/pay")
def pay(cid: str, body: Pay, x_user_email: str | None = Header(default=None)) -> dict:
    tds = settings()["tds_pct"] if body.tds_pct is None else body.tds_pct
    return _call(claims().pay, cid, _who(x_user_email), body.utr, body.paid_on, tds, body.note)


class Instruct(BaseModel):
    tds_pct: float | None = Field(default=None, ge=0, le=30)
    note: str = Field(default="", max_length=1000)


@router.post("/claims/{cid}/instruct-payment")
def instruct_payment(cid: str, body: Instruct, x_user_email: str | None = Header(default=None)) -> dict:
    _not_hospital_staff(_call(claims().get, cid), x_user_email)
    tds = settings()["tds_pct"] if body.tds_pct is None else body.tds_pct
    return _call(claims().instruct_payment, cid, _who(x_user_email), tds, body.note)


class Confirm(BaseModel):
    utr: str = Field(max_length=30)
    paid_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    amount: float | None = Field(default=None, ge=0, lt=1e9)


@router.post("/claims/{cid}/confirm-payment")
def confirm_payment(cid: str, body: Confirm, x_user_email: str | None = Header(default=None)) -> dict:
    return _call(claims().confirm_payment, cid, _who(x_user_email), body.utr, body.paid_on, body.amount)


@router.post("/claims/{cid}/fail-payment")
def fail_payment(cid: str, body: Text, x_user_email: str | None = Header(default=None)) -> dict:
    return _call(claims().fail_payment, cid, _who(x_user_email), body.text)


@router.get("/claims/{cid}/denial-letter")
def denial_letter(cid: str) -> dict:
    return _call(claims().denial_letter, cid)


@router.post("/claims/{cid}/appeal")
def appeal(cid: str, body: Text, x_user_email: str | None = Header(default=None),
           x_hospital_token: str | None = Header(default=None)) -> dict:
    """Raised by the hospital or patient; recorded as the hospital's act."""
    c = _call(claims().get, cid)
    actor = (f"patient:{c['patient'].strip().lower()}" if c.get("route") == "reimbursement"
             else _claim_hospital_actor(c, x_user_email, x_hospital_token))
    return _call(claims().appeal, cid, actor, body.text)


class Decision(BaseModel):
    outcome: str = Field(pattern="^(upheld|overturned)$")
    note: str = Field(max_length=2000)


@router.post("/claims/{cid}/appeal-decision")
def appeal_decision(cid: str, body: Decision, x_user_email: str | None = Header(default=None)) -> dict:
    return _call(claims().decide_appeal, cid, _who(x_user_email), body.outcome, body.note)


@router.post("/claims/{cid}/grievance")
def grievance(cid: str, body: Text, x_user_email: str | None = Header(default=None)) -> dict:
    return _call(claims().grievance, cid, _who(x_user_email), body.text, body.clause or "insurer grievance cell")


class Contacts(BaseModel):
    hospital_email: str | None = Field(default=None, max_length=200)
    patient_email: str | None = Field(default=None, max_length=200)


@router.post("/claims/{cid}/contacts")
def contacts(cid: str, body: Contacts, x_user_email: str | None = Header(default=None)) -> dict:
    return _call(claims().set_contacts, cid, _who(x_user_email), body.hospital_email, body.patient_email)


class Letter(BaseModel):
    kind: str = Field(pattern="^(denial|settlement|payment_advice|missing_documents)$")
    to: str | None = Field(default=None, max_length=200)


@router.post("/claims/{cid}/send-letter")
def send_letter(cid: str, body: Letter, x_user_email: str | None = Header(default=None)) -> dict:
    from .tpa.letters import send
    return _call(send, claims(), cid, body.kind, _who(x_user_email), body.to)


@router.get("/claims/{cid}/letter/{kind}")
def preview_letter(cid: str, kind: str) -> dict:
    from .tpa.letters import compose
    return _call(lambda: compose(claims(), claims().get(cid), kind))


class Statement(BaseModel):
    csv: str = Field(min_length=5, max_length=2_000_000)


@router.post("/reconcile")
def reconcile(body: Statement, x_user_email: str | None = Header(default=None)) -> dict:
    """Bank statement as CSV with columns date, amount and reference (UTR); headers are matched loosely."""
    import csv
    import io
    rdr = csv.DictReader(io.StringIO(body.csv.strip()))
    if not rdr.fieldnames:
        raise HTTPException(422, "the statement has no header row")
    col = {}
    for f in rdr.fieldnames:
        k = f.strip().lower()
        if "date" in k and "date" not in col:
            col["date"] = f
        elif any(w in k for w in ("amount", "debit", "credit", "value")) and "amount" not in col:
            col["amount"] = f
        elif any(w in k for w in ("utr", "ref", "narration", "description", "cheque")) and "ref" not in col:
            col["ref"] = f
    if "amount" not in col:
        raise HTTPException(422, "no amount column found (date, amount and reference/UTR are needed)")
    rows = []
    for r in rdr:
        ref = r.get(col.get("ref", ""), "") or ""
        m = __import__("re").search(r"[A-Z0-9]{10,30}", ref.upper())
        rows.append({"date": _iso(r.get(col.get("date", ""), "")), "amount": r[col["amount"]], "ref": m.group(0) if m else ref.strip()})
    return claims().reconcile(rows, _who(x_user_email))


def _iso(s: str) -> str:
    import datetime as dt
    s = (s or "").strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d-%b-%Y", "%d %b %Y", "%d/%m/%y"):
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return s
