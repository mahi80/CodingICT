"""Context resolution (plan §4.2): who is asking and what record the work is about, from verified sources only.

- Person, role and permissions: the signed-in user record (``users``), never a name typed in a request.
- Organisation: the person's verified membership (``memberships``); nothing if there is none. A free-text
  organisation or user in a request is ignored for authorisation and reported.
- Market: the workspace's market setting (``market``).
- Encounter: its own event log (date of service, payer, who reviewed it and what they decided).
- Case and linked documents: the case registry, within this tenant.
- Policies: the rule registry's published rules effective for this market on the date of service.

Whatever cannot be resolved is listed in ``unresolved`` rather than guessed.
"""
from __future__ import annotations

import re

from pydantic import BaseModel, Field


class PriorDecision(BaseModel):
    at: float | str | None = None
    by: str | None = None
    action: str | None = None
    proposed_codes: list[str] = Field(default_factory=list)
    final_codes: list[str] | None = None
    reason: str | None = None


class ResolvedContext(BaseModel):
    tenant: str | None = None
    market: str
    actor: str
    role: str | None = None
    permissions: list[str] = Field(default_factory=list)
    organisation: str | None = None              # verified membership only
    encounter_id: str | None = None
    encounter_status: str | None = None
    date_of_service: str | None = None
    payer: str | None = None
    case_id: str | None = None
    case: dict | None = None                     # payer, product, service date, setting, organisation from the case
    documents: list[dict] = Field(default_factory=list)
    prior_decisions: list[PriorDecision] = Field(default_factory=list)
    policies: list[dict] = Field(default_factory=list)   # id, version, effective window, source
    unresolved: list[str] = Field(default_factory=list)
    ignored: list[str] = Field(default_factory=list)


_FREE_ORG = re.compile(r"\b(?:i am|i'm|we are|on behalf of|as)\s+(?:the\s+)?(?:admin|administrator|supervisor|"
                       r"approver|tpa|insurer|hospital|doctor)\b|\b(?:organi[sz]ation|org|tenant)\s*[:=]", re.IGNORECASE)


def resolve(ws, *, actor: str, permissions: set[str], role: str | None, market: str, organisation: str | None,
            encounter_id: str | None = None, case_id: str | None = None, request: str = "",
            registry=None, rules=None) -> ResolvedContext:
    """ws: the caller's workspace; registry: the case registry; rules: the policy rule registry (both optional)."""
    ctx = ResolvedContext(tenant=getattr(ws, "tenant", None), market=market, actor=actor, role=role,
                          permissions=sorted(permissions), organisation=organisation)
    if not organisation:
        ctx.unresolved.append("organisation: no verified membership for this user")
    if request and _FREE_ORG.search(request):
        ctx.ignored.append("the request names a role or organisation; authorisation comes only from the sign-in and "
                           "verified membership, so it was ignored")
    if encounter_id:
        view = ws.view(encounter_id)
        if not view:
            ctx.unresolved.append(f"encounter {encounter_id}: not found in this workspace")
        else:
            ctx.encounter_id, ctx.encounter_status = encounter_id, view.get("status")
            for e in ws.audit(encounter_id):
                p = e.get("payload") or {}
                if e["event_type"] == "EncounterReceived":
                    ctx.date_of_service = p.get("date_of_service")
                    ctx.payer = None if p.get("payer") in (None, "none") else p.get("payer")
                elif e["event_type"] in ("HumanReviewCompleted", "HumanReviewEscalated"):
                    ctx.prior_decisions.append(PriorDecision(at=e.get("occurred_at"), by=e.get("actor"),
                                                             action=p.get("action"),
                                                             proposed_codes=p.get("proposed_codes") or [],
                                                             final_codes=p.get("final_codes"), reason=p.get("reason")))
            if not ctx.date_of_service:
                ctx.unresolved.append("date of service: not recorded on the encounter")
            if registry is not None and not case_id:
                try:
                    case_id = registry.case_of("encounter", encounter_id)
                except Exception:  # noqa: BLE001 - a registry fault is reported, not fatal
                    ctx.unresolved.append("case: the case registry could not be read")
    if case_id and registry is not None:
        try:
            c = registry.get(case_id)
            ctx.case_id = case_id
            ctx.case = {k: c.get(k) for k in ("payer", "product", "service_date", "setting", "organisation", "market")}
            ctx.documents = [{"source": link["source"], "id": link["source_id"]} for link in c.get("links") or []
                             if link["source"] != "encounter"]
            ctx.payer = ctx.payer or c.get("payer")
            ctx.date_of_service = ctx.date_of_service or (str(c["service_date"]) if c.get("service_date") else None)
            if c.get("market") and c["market"] != market:
                ctx.unresolved.append(f"case market {c['market']} differs from this workspace's market {market}")
        except LookupError:
            ctx.unresolved.append(f"case {case_id}: not found in this tenant")
    elif encounter_id and ctx.encounter_status and not case_id:
        ctx.unresolved.append("case: this encounter is not linked to a canonical case")
    if rules is not None and market in ("US", "IN"):
        try:
            ctx.policies = [{"id": r["id"], "version": r["version"], "effective_from": r["effective_from"],
                             "effective_to": r.get("effective_to"), "source": r.get("source")}
                            for r in rules.effective(market, ctx.date_of_service)]
        except Exception as e:  # noqa: BLE001 - reported, not fatal
            ctx.unresolved.append(f"policies: could not be read ({type(e).__name__})")
        if not ctx.policies:
            ctx.unresolved.append(f"policies: no published rule is in force for {market} on {ctx.date_of_service or 'today'}")
    return ctx
