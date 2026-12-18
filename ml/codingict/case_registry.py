"""The canonical case, stored: one case id that ties a patient episode's documents, encounter and claims together.

`case_schema.py` defines the typed case and its links; nothing stored them, so an encounter, its Cases file, its India
claim and its US claim each kept their own id. This registry keeps, per tenant (in the tenant's own folder):

- the case itself (market, country, payer, product, service date, setting, organisation, patient reference);
- links: every record (source, source_id) belongs to at most one case, and a case may hold several of one kind
  (two documents, a claim and its corrected claim);
- an append-only event log.

Every row carries the tenant and every query filters on it. Locally each tenant has its own file. With
DATABASE_URL all tenants share one schema: there the database keeps one client's cases from another's as well
(row-level security on the tenant column, with the registry's tenant named on every connection it uses), so a query
that forgot its filter would still see only its own tenant.

The organisation on a case is a reference, not an identity: a hospital typed on a pre-authorisation is recorded with
`metadata.organisation_verified = false` until it is linked to a verified organisation. Linking never grants access to anything.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import time
import uuid
from pathlib import Path

from .case_schema import CASE_SURFACES, CanonicalCase, OrganisationRef
from .db import DB


class CaseRegistryError(ValueError):
    pass


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:70]
    return s or "unknown"


class CaseRegistry:
    def __init__(self, path: Path, tenant: str, db_url: str | None = None, db_schema: str | None = None):
        self.tenant = tenant
        self.db = DB(path, db_url, db_schema, tenant=tenant)      # every connection names this registry's tenant
        self.db.setup_once("case_registry", self._tables)

    def _tables(self) -> None:
        pg = self.db.kind == "postgres"
        self.db.execute("create table if not exists canonical_cases (case_id text primary key, tenant text not null,"
                        " body text not null, created_by text not null, created_at double precision not null)")
        self.db.execute("create table if not exists case_links (tenant text not null, source text not null,"
                        " source_id text not null, case_id text not null, linked_by text not null,"
                        " linked_at double precision not null, primary key (tenant, source, source_id))")
        self.db.execute(("create table if not exists case_events (id bigserial primary key," if pg else
                         "create table if not exists case_events (id integer primary key autoincrement,") +
                        " tenant text not null, case_id text not null, at double precision not null, actor text not null,"
                        " kind text not null, body text)")
        self.db.enable_rls(["canonical_cases", "case_links", "case_events"], column="tenant")

    def _event(self, case_id: str, actor: str, kind: str, **body) -> None:
        self.db.execute("insert into case_events (tenant, case_id, at, actor, kind, body) values (?, ?, ?, ?, ?, ?)",
                        (self.tenant, case_id, time.time(), actor, kind, json.dumps(body, default=str)))

    def create(self, actor: str, *, market: str, payer: str, product: str, service_date: str | dt.date,
               setting: str, organisation: dict, patient_ref: str | None = None, metadata: dict | None = None,
               case_id: str | None = None) -> dict:
        case = CanonicalCase(case_id=case_id or f"case-{uuid.uuid4().hex[:12]}", tenant=self.tenant, market=market,
                             payer=payer or "unknown", product=product or "unknown", service_date=service_date,
                             setting=setting, organisation=OrganisationRef(**organisation), patient_ref=patient_ref,
                             metadata=metadata or {})
        taken = CaseRegistryError(f"case {case.case_id} already exists")
        if self.db.execute("select 1 from canonical_cases where case_id = ?", (case.case_id,)).fetchone():
            raise taken
        try:
            self.db.execute("insert into canonical_cases (case_id, tenant, body, created_by, created_at) values (?, ?, ?, ?, ?)",
                            (case.case_id, self.tenant, case.model_dump_json(), actor, time.time()))
        except Exception as e:
            # Ids are global. On PostgreSQL another tenant's case is out of this registry's sight, so the check above
            # cannot find it; the table's key still refuses the id, and the caller is told the same thing.
            if type(e).__name__ in ("UniqueViolation", "IntegrityError"):
                raise taken from None
            raise
        self._event(case.case_id, actor, "created", market=case.market, payer=case.payer)
        return self.get(case.case_id)

    def link(self, case_id: str, source: str, source_id: str, actor: str) -> dict:
        if source not in CASE_SURFACES:
            raise CaseRegistryError(f"unknown source {source!r}; use one of {CASE_SURFACES}")
        sid = str(source_id or "").strip()[:120]
        if not sid:
            raise CaseRegistryError("source_id is required")
        if not self.db.execute("select 1 from canonical_cases where case_id = ? and tenant = ?",
                               (case_id, self.tenant)).fetchone():
            raise LookupError(case_id)
        old = self.case_of(source, sid)
        if old == case_id:
            return self.get(case_id)
        if old:
            raise CaseRegistryError(f"{source} {sid} already belongs to {old}")
        self.db.execute("insert into case_links (tenant, source, source_id, case_id, linked_by, linked_at)"
                        " values (?, ?, ?, ?, ?, ?)", (self.tenant, source, sid, case_id, actor, time.time()))
        self._event(case_id, actor, "linked", source=source, source_id=sid)
        return self.get(case_id)

    def case_of(self, source: str, source_id: str | None) -> str | None:
        if not source_id:
            return None
        r = self.db.execute("select case_id from case_links where tenant = ? and source = ? and source_id = ?",
                            (self.tenant, source, str(source_id))).fetchone()
        return r[0] if r else None

    def get(self, case_id: str) -> dict:
        r = self.db.execute("select body, created_by, created_at from canonical_cases where case_id = ? and tenant = ?",
                            (case_id, self.tenant)).fetchone()
        if not r:
            raise LookupError(case_id)
        out = {**json.loads(r[0]), "created_by": r[1], "created_at": r[2]}
        links = self.db.execute("select source, source_id, linked_by, linked_at from case_links where tenant = ?"
                                " and case_id = ? order by linked_at", (self.tenant, case_id)).fetchall()
        out["links"] = [{"source": a, "source_id": b, "linked_by": c, "linked_at": d} for a, b, c, d in links]
        ev = self.db.execute("select at, actor, kind, body from case_events where tenant = ? and case_id = ? order by id",
                             (self.tenant, case_id)).fetchall()
        out["events"] = [{"at": a, "actor": b, "kind": c, **json.loads(d or "{}")} for a, b, c, d in ev]
        return out

    def list(self, limit: int = 200) -> list[dict]:
        rows = self.db.execute("select case_id from canonical_cases where tenant = ? order by created_at desc limit ?",
                               (self.tenant, int(limit))).fetchall()
        return [self.get(r[0]) for r in rows]

    def attach(self, actor: str, source: str, source_id: str, *, via: tuple[str, str | None] | None = None,
               **new_case) -> dict:
        """Link a record to its case: the case of `via` (e.g. the encounter a claim was billed from) when that has
        one, else a new case built from `new_case`. Re-attaching the same record is a no-op."""
        found = self.case_of(source, source_id)
        if found:
            return self.get(found)
        case_id = self.case_of(*via) if via and via[1] else None
        if not case_id:
            case_id = self.create(actor, **new_case)["case_id"]
            if via and via[1]:
                self.link(case_id, via[0], via[1], actor)
        return self.link(case_id, source, source_id, actor)


def hospital_ref(name: str | None) -> dict:
    """An unverified organisation reference from a typed hospital name (never used for access)."""
    return {"id": _slug(name or "unknown-hospital"), "kind": "hospital", "name": (name or "")[:200] or None}


def registry():
    """This request's tenant registry, in the tenant's own folder."""
    from . import tenant as tenancy
    from .api import ws
    return CaseRegistry(ws().root / "case_registry.sqlite", tenancy.current.get() or "default")


def attach_quietly(source: str, source_id: str, actor: str, **kw) -> str | None:
    """Link a new record to its case without ever blocking the record itself; returns the case id, or None."""
    try:
        return registry().attach(actor, source, source_id, **kw)["case_id"]
    except Exception as e:  # recorded on the record's response; the claim is still made
        import logging
        logging.getLogger(__name__).warning("case link failed for %s %s: %s", source, source_id, type(e).__name__)
        return None


def backfill(reg: CaseRegistry, us_claims: list[dict], tpa_claims: list[dict], actor: str = "case-backfill") -> dict:
    """Give claims made before the registry existed their case, through their encounter where they have one.
    Pass full claim records (the India desk's listing is a summary without the encounter).
    Safe to run again: records that already belong to a case are left alone."""
    import datetime as dt
    done = {"us_claim": 0, "tpa_claim": 0}
    for c in us_claims:
        if reg.case_of("us_claim", c["id"]):
            continue
        bp, payer = c.get("billing_provider") or {}, c.get("payer") or {}
        bp = bp if isinstance(bp, dict) else {"name": str(bp)}
        payer = payer if isinstance(payer, dict) else {"name": str(payer)}
        reg.attach(actor, "us_claim", c["id"], via=("encounter", c.get("encounter_id")), market="US",
                   payer=payer.get("name") or "unknown", product=payer.get("payer_id") or "unknown",
                   service_date=c.get("service_date") or dt.date.today().isoformat(), setting="outpatient",
                   organisation={"id": "npi-" + str(bp.get("npi") or "unknown"), "kind": "other", "name": bp.get("name")},
                   metadata={"organisation_verified": False, "backfilled": True})
        done["us_claim"] += 1
    for c in tpa_claims:
        if reg.case_of("tpa_claim", c["id"]):
            continue
        reg.attach(actor, "tpa_claim", c["id"], via=("encounter", c.get("encounter_id")), market="IN",
                   payer=str(c.get("policy_source") or "unknown")[:120], product=str(c.get("policy_id") or "unknown"),
                   service_date=(c.get("admission_date") or dt.date.fromtimestamp(c.get("created") or 0).isoformat()),
                   setting="inpatient", organisation=hospital_ref(c.get("hospital")),
                   metadata={"organisation_verified": False, "backfilled": True})
        done["tpa_claim"] += 1
    return done


def link_to_encounter_case(source: str, source_id: str, encounter_id: str | None, actor: str) -> str | None:
    """Add a record (an outbox message, a claim export) to the case its encounter already belongs to. Creates no case:
    a hand-off is part of an episode, not the start of one. Never raises."""
    try:
        reg = registry()
        case_id = reg.case_of("encounter", encounter_id) if encounter_id else None
        if case_id:
            reg.link(case_id, source, source_id, actor)
        return case_id
    except Exception:
        return None


def attach_encounter(ws, encounter_id: str, actor: str | None, payer: str | None, date_of_service: str | None,
                     follow_up_of: str | None = None) -> str | None:
    """Give a coded encounter its canonical case (plan §13), or put a follow-up encounter (a provider's addendum) into
    the case of the encounter it follows. The organisation is the workspace that coded it, marked unverified until
    memberships are verified; payer and product stay "unknown" until a claim or the case says otherwise. With no
    market chosen the encounter is left unlinked, because a case belongs to one market. Never raises."""
    try:
        import datetime as dt

        from . import market
        m = market.get(ws.root)["market"]
        if m not in ("US", "IN"):
            return None
        tenant = getattr(ws, "tenant", None) or "default"
        reg = CaseRegistry(ws.root / "case_registry.sqlite", tenant)
        return reg.attach((actor or "system").lower(), "encounter", encounter_id,
                          via=("encounter", follow_up_of) if follow_up_of else None,
                          market=m, payer=(payer if payer and payer != "none" else "unknown"), product="unknown",
                          service_date=date_of_service or dt.date.today().isoformat(), setting="outpatient",
                          organisation={"id": _slug(tenant) or "workspace", "kind": "other", "name": None},
                          metadata={"organisation_verified": False, "pending": ["product", "organisation"]})["case_id"]
    except Exception as e:  # noqa: BLE001 - the encounter is coded either way; the link failure is logged
        import logging
        logging.getLogger(__name__).warning("case link failed for encounter %s: %s", encounter_id, type(e).__name__)
        return None


def backfill_encounters(ws, actor: str = "case-backfill", limit: int = 100_000) -> dict:
    """Give encounters coded before this link existed their case, oldest first so a follow-up finds its parent's
    case. Safe to repeat."""
    tenant = getattr(ws, "tenant", None) or "default"
    reg = CaseRegistry(ws.root / "case_registry.sqlite", tenant)
    done = skipped = 0
    for row in sorted(ws.encounters(limit=limit), key=lambda r: r.get("created") or 0):
        eid = row["encounter_id"]
        if reg.case_of("encounter", eid):
            skipped += 1
            continue
        received, parent = {}, None
        for e in ws.audit(eid):
            if e["event_type"] == "EncounterReceived":
                received = e.get("payload") or {}
            elif e["event_type"] == "AddendumAttached":
                parent = (e.get("payload") or {}).get("parent")
        if attach_encounter(ws, eid, actor, received.get("payer"), received.get("date_of_service"), follow_up_of=parent):
            done += 1
    return {"encounter": done, "already_linked": skipped}


def attach_intake(intake_case_id: str, ident: dict, actor: str) -> str | None:
    """Give a Cases-page file its canonical case. Payer and product are not known from documents yet, so they are
    recorded as "unknown" with metadata.pending; the market is the organisation's chosen one. With no market chosen
    the file is left unlinked (a case must belong to one market). Never raises."""
    try:
        from . import market
        from .api import ws
        m = market.get(ws().root)["market"]
        if m not in ("US", "IN"):
            return None
        import datetime as dt
        return registry().attach(actor, "intake", intake_case_id, market=m, payer="unknown", product="unknown",
                                 service_date=ident.get("admission") or dt.date.today().isoformat(), setting="other",
                                 organisation={"id": "unknown-hospital", "kind": "hospital", "name": None},
                                 patient_ref=ident.get("hospital_id") or ident.get("abha") or None,
                                 metadata={"organisation_verified": False, "pending": ["payer", "product", "organisation"]}
                                 )["case_id"]
    except Exception:
        return None
