"""One call from a clinical note (and optionally a hospital bill) to a coded claim and a policy estimate.

Steps, each reported with its own status so a person sees where it stopped and why:
  1 coding      the chosen flow runs (models, rules, gates, pre-bill edits). A claim the system trusts is finalised on its own.
  2 eligibility the real payer / NHCX check is a seam that is not configured here, so it reports "not_configured", never a guess.
  3 bill        the bill text is read into lines (skipped when no bill is given).
  4 estimate    the policy is applied to the bill lines (skipped without a bill or policy).
A claim that needs a coder stops at step 1 with stage "needs_coder". When the coder finalises it, calling resume() finishes the
remaining steps from the context stored with the encounter, so nobody retypes anything.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import bill as _bill

POLICY_DIR = Path(__file__).resolve().parents[2] / "data" / "policies"
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def list_policies() -> list[dict]:
    out = []
    for p in sorted(POLICY_DIR.glob("*.json")) if POLICY_DIR.exists() else []:
        d = json.loads(p.read_text())
        out.append({"id": p.stem, "source": d.get("source"), "version": d.get("version"), "synthetic": "SYNTHETIC" in d.get("_note", "")})
    return out


def load_policy(pid: str) -> dict:
    if not _ID.match(pid or ""):
        raise ValueError("policy_id must be lowercase letters, digits, - or _")
    p = POLICY_DIR / f"{pid}.json"
    if not p.exists():
        raise LookupError(f"no policy '{pid}'")
    return json.loads(p.read_text())


def _step(name: str, status: str, detail: str = "", **extra) -> dict:
    return {"step": name, "status": status, "detail": detail, **extra}


def _ctx_path(ws, eid: str) -> Path:
    d = ws.root / "e2e"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{eid}.json"


def _finish(ws, eid: str, ctx: dict, steps: list[dict]) -> dict:
    claim = (ws.view(eid) or {}).get("claim") or {}
    codes = claim.get("icd10") or []
    steps.append(_step("coding", "done", f"finalised with {len(codes)} diagnosis code(s)",
                       codes=[c.get("code") if isinstance(c, dict) else c for c in codes], em=claim.get("em")))
    steps.append(_step("eligibility", "not_configured",
                       **{"detail": _bill.check_eligibility(ctx.get("policy_no") or "", ctx.get("payer") or "")["needs"][0]}))
    est = None
    estimate_status = None
    if ctx.get("bill_text"):
        parsed = _bill.parse_bill(ctx["bill_text"])
        steps.append(_step("bill", "done" if parsed["checks"]["ok"] else "check", f"{len(parsed.get('items', []))} line(s) read", warnings=parsed["checks"]["findings"]))
        policy = ctx.get("policy")
        rule_ref = ctx.get("policy_ref") or ctx.get("rule_id")
        if (policy or rule_ref) and parsed.get("items"):
            from .policies import estimate_bill
            if policy is not None:
                est = estimate_bill(parsed, policy, market=ctx.get("market") or "IN",
                                    as_of=ctx.get("date_of_service"), payer=ctx.get("payer"),
                                    policy_ref=rule_ref, room_days=ctx.get("room_days"))
            else:
                from .policies import get_registry
                est = estimate_bill(parsed, registry=get_registry(ws.root), market=ctx.get("market") or "IN",
                                    as_of=ctx.get("date_of_service"), payer=ctx.get("payer"),
                                    policy_ref=rule_ref, room_days=ctx.get("room_days"))
            if est.get("conflict"):
                estimate_status = "conflict"
                steps.append(_step("estimate", "conflict", "applicable policies conflict; routed to a person",
                                   requires_human=True, queue=est.get("human_queue"),
                                   conflicts=est.get("conflicts")))
            elif not est.get("eligibility", {}).get("eligible", True):
                estimate_status = "ineligible"
                steps.append(_step("estimate", "ineligible", "policy restrictions apply; estimate only",
                                   warnings=[c.get("detail") for c in est.get("eligibility", {}).get("checks", [])
                                             if c.get("status") == "fail"]))
            else:
                estimate_status = "done"
                steps.append(_step("estimate", "done", "estimate only, from the policy values supplied"))
        elif parsed.get("items") and not rule_ref and not policy:
            try:
                from .policies import estimate_bill, get_registry
                est = estimate_bill(parsed, registry=get_registry(ws.root), market=ctx.get("market") or "IN",
                                    as_of=ctx.get("date_of_service"), payer=ctx.get("payer"),
                                    room_days=ctx.get("room_days"))
                if est.get("conflict"):
                    estimate_status = "conflict"
                    steps.append(_step("estimate", "conflict", "applicable policies conflict; routed to a person",
                                       requires_human=True, queue=est.get("human_queue"),
                                       conflicts=est.get("conflicts")))
                elif not est.get("eligibility", {}).get("eligible", True):
                    estimate_status = "ineligible"
                    steps.append(_step("estimate", "ineligible", "policy restrictions apply; estimate only"))
                else:
                    estimate_status = "done"
                    steps.append(_step("estimate", "done", "estimate only, from the published policy rules"))
            except Exception as e:
                from .policies import NoEffectiveRule
                if not isinstance(e, NoEffectiveRule):
                    raise
                est = None
                steps.append(_step("estimate", "skipped", "no policy given"))
        else:
            steps.append(_step("estimate", "skipped", "no policy given" if not (policy or rule_ref) else "no bill lines were read"))
    else:
        steps.append(_step("bill", "skipped", "no bill given"))
    steps.append(_queue_for_billing(ws, eid, claim))
    out = {"encounter_id": eid, "stage": "needs_policy_review" if estimate_status == "conflict" else "complete",
           "steps": steps, "estimate": est,
           "claim_links": {"fhir": f"/encounters/{eid}/claim/fhir", "x12": f"/encounters/{eid}/claim/x12"}}
    if estimate_status == "conflict":
        out.update({"requires_human": True, "human_queue": est.get("human_queue") if est else "policy_conflict"})
    return out


def _queue_for_billing(ws, eid: str, claim: dict) -> dict:
    """Put the finalized claim in the outbox when a billing endpoint is configured; the outbox worker sends it."""
    import os
    target = os.environ.get("BILLING_WEBHOOK_URL", "")
    if not target:
        return _step("billing", "not_configured", "no billing endpoint (BILLING_WEBHOOK_URL) is set")
    from .outbox_api import approval_of, box
    try:
        msg = box().enqueue(claim, target, approval_of(claim))
    except ValueError as e:
        return _step("billing", "blocked", str(e))
    if not msg["duplicate"]:
        ws._event(eid, "ClaimQueuedForBilling", {"message_id": msg["id"], "idempotency_key": msg["key"], "approval": msg["approval"]})
        from .case_registry import link_to_encounter_case
        link_to_encounter_case("outbox", msg["id"], eid, "e2e")
    return _step("billing", "queued", f"message {msg['id']} is {msg['state']}", message_id=msg["id"])


def run(ws, note: str, flow_id: str | None, actor: str | None, payer: str | None, dos: str | None,
        bill_text: str | None = None, policy: dict | None = None, policy_id: str | None = None,
        policy_no: str | None = None, room_days: int | None = None, policy_ref: str | None = None,
        market: str = "IN") -> dict:
    if policy is None and policy_id:
        policy = load_policy(policy_id)
    sub = ws.submit(note, flow_id, None, actor, payer, dos)
    eid = sub["encounter_id"]
    from .case_registry import attach_encounter
    attach_encounter(ws, eid, actor, payer, dos)
    ctx = {"bill_text": bill_text, "policy": policy, "policy_no": policy_no, "payer": payer, "room_days": room_days,
           "date_of_service": dos, "policy_ref": policy_ref, "market": market}
    _ctx_path(ws, eid).write_text(json.dumps(ctx))
    status = (ws.view(eid) or {}).get("status")
    steps: list[dict] = []
    if status == "finalized":
        return _finish(ws, eid, ctx, steps)
    pend = (ws.view(eid) or {}).get("pending") or {}
    why = pend.get("reason") or pend.get("why") or "the router or a gate sent it to a coder"
    steps.append(_step("coding", "needs_coder", str(why)))
    return {"encounter_id": eid, "stage": "needs_coder", "status": status, "steps": steps, "estimate": None, "claim_links": None}


def resume(ws, eid: str) -> dict:
    p = _ctx_path(ws, eid)
    if not p.exists():
        raise LookupError("this encounter was not started from an end-to-end run")
    status = (ws.view(eid) or {}).get("status")
    if status != "finalized":
        return {"encounter_id": eid, "stage": "needs_coder", "status": status,
                "steps": [_step("coding", "needs_coder", f"status is {status}")], "estimate": None, "claim_links": None}
    return _finish(ws, eid, json.loads(p.read_text()), [])
