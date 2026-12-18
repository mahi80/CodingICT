"""Documentation query loop (CDI): send a question to the provider, take the answer back, code the note again.

Rejecting an encounter in the review queue already sends a query (status `query_sent`). This module closes the loop:
the provider's reply is attached as a dated addendum below the original note and the combined text is coded again as a
NEW encounter linked to the first one. The original note is never changed, so what the coder saw first stays on record.
Each step is written to the audit trail (ProviderQueryAnswered on the original, AddendumAttached on the follow-up).
"""
from __future__ import annotations

import time

MIN_CHARS, MAX_CHARS = 5, 4000
HEADER = "PROVIDER ADDENDUM (reply to documentation query"


class QueryError(ValueError):
    pass


def _events(ws, eid: str, kind: str) -> list[dict]:
    return [e for e in ws.audit(eid) if e["event_type"] == kind]


def thread(ws, eid: str) -> dict:
    """Where this encounter stands in a query: none, open (sent, no reply yet), answered, or a follow-up of another."""
    view = ws.view(eid)
    if view is None:
        raise KeyError(eid)
    sent = _events(ws, eid, "ProviderQueryRequested")
    done = _events(ws, eid, "ProviderQueryAnswered")
    parent = _events(ws, eid, "AddendumAttached")
    out: dict = {"encounter_id": eid, "state": "none", "question": None, "answered_at": None, "follow_up": None,
                 "follow_up_of": parent[0]["payload"].get("parent") if parent else None}
    if sent:
        out["question"] = (sent[-1]["payload"] or {}).get("note")
        out["state"] = "open"
    if done:
        out.update(state="answered", answered_at=done[-1]["occurred_at"], follow_up=done[-1]["payload"].get("follow_up"),
                   answered_by=done[-1].get("actor"))
    if view.get("status") != "query_sent" and out["state"] == "open":
        out["state"] = "none"   # the query was superseded, for example approved after a re-review
    return out


def answer(ws, eid: str, reply: str, actor: str | None = None) -> dict:
    reply = (reply or "").strip()
    if not MIN_CHARS <= len(reply) <= MAX_CHARS:
        raise QueryError(f"The reply should be {MIN_CHARS} to {MAX_CHARS} characters.")
    view = ws.view(eid)
    if view is None:
        raise KeyError(eid)
    if view.get("status") != "query_sent":
        raise QueryError(f"{eid} has no open provider query (status: {view.get('status')}).")
    if _events(ws, eid, "ProviderQueryAnswered"):
        raise QueryError(f"{eid} already has a reply; open the follow-up encounter instead.")
    first = ws.audit(eid)[0]["payload"] if ws.audit(eid) else {}
    stamp = time.strftime("%Y-%m-%d")
    text = f"{view['text'].rstrip()}\n\n{HEADER}, {stamp}):\n{reply}\n"
    payer = first.get("payer")
    out = ws.submit(text, view["flow_id"], None, actor, None if payer in (None, "none") else payer, first.get("date_of_service"))
    new = out["encounter_id"]
    from .case_registry import attach_encounter
    attach_encounter(ws, new, actor, payer, first.get("date_of_service"), follow_up_of=eid)  # same case as the original
    ws._event(new, "AddendumAttached", {"parent": eid, "reply_chars": len(reply)}, actor)
    ws._event(eid, "ProviderQueryAnswered", {"follow_up": new, "reply_chars": len(reply)}, actor)
    return {"answered": eid, "follow_up": new, "follow_up_status": out.get("status"), "result": out}
