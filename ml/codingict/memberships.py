"""Tenant membership: which client organisation each signed-in person belongs to, decided by people, not by email.

With MULTI_TENANT on, the tenant used to come from the email domain, so everyone at gmail.com would share one tenant
and anyone with a company address joined that company's tenant unasked. With TENANT_SOURCE=membership the tenant comes
from this directory instead:

- a platform admin registers a tenant (a client organisation); it starts unverified;
- a *different* platform admin verifies it (maker-checker), recording the evidence;
- a platform admin assigns a person (exact email) to a verified tenant;
- a person with no active assignment to a verified tenant gets no tenant, and the API refuses them.

The directory is platform-level (one store beside users.sqlite), every change is an event, nothing is deleted.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from .db import DB

_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,59}$")  # the same shape tenant.root_for accepts
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class MembershipError(ValueError):
    pass


def source() -> str:
    """'membership' (verified assignments) or 'domain' (the older email-domain rule, the default for now)."""
    return "membership" if os.environ.get("TENANT_SOURCE", "").lower() == "membership" else "domain"


def _email(value: str) -> str:
    e = (value or "").strip().lower()
    if not _EMAIL.match(e) or len(e) > 320:
        raise MembershipError("a full email address is required")
    return e


class TenantDirectory:
    def __init__(self, path: Path, db_url: str | None = None, db_schema: str | None = None):
        self.db = DB(path, db_url, db_schema, tenant="platform")  # platform-level, never one client's rows
        c = self.db
        c.execute("create table if not exists tenants (id text primary key, name text not null, status text not null,"
                  " created_by text not null, created_at double precision not null, verified_by text, verified_at double precision,"
                  " evidence text)")
        c.execute("create table if not exists tenant_members (email text primary key, tenant text not null,"
                  " active integer not null, assigned_by text not null, assigned_at double precision not null)")
        c.execute("create table if not exists tenant_events (id integer primary key autoincrement, at double precision not null,"
                  " actor text not null, kind text not null, tenant text, email text, body text)"
                  if self.db.kind != "postgres" else
                  "create table if not exists tenant_events (id bigserial primary key, at double precision not null,"
                  " actor text not null, kind text not null, tenant text, email text, body text)")

    def _event(self, c, actor: str, kind: str, tenant: str | None = None, email: str | None = None, **body) -> None:
        c.execute("insert into tenant_events (at, actor, kind, tenant, email, body) values (?, ?, ?, ?, ?, ?)",
                  (time.time(), actor, kind, tenant, email, json.dumps(body)))

    def _tenant(self, c, tenant_id: str) -> dict | None:
        r = c.execute("select id, name, status, created_by, created_at, verified_by, verified_at, evidence from tenants"
                      " where id = ?", (tenant_id,)).fetchone()
        return None if r is None else dict(zip(("id", "name", "status", "created_by", "created_at", "verified_by",
                                                "verified_at", "evidence"), r))

    def register(self, tenant_id: str, name: str, actor: str) -> dict:
        if not _ID.match(tenant_id or ""):
            raise MembershipError("tenant id: lower-case letters, digits and hyphens, up to 60")
        if not (name or "").strip():
            raise MembershipError("a name is required")
        c = self.db
        if self._tenant(c, tenant_id):
            raise MembershipError(f"tenant {tenant_id} already exists")
        c.execute("insert into tenants (id, name, status, created_by, created_at) values (?, ?, 'unverified', ?, ?)",
                  (tenant_id, name.strip()[:200], actor, time.time()))
        self._event(c, actor, "registered", tenant_id, name=name.strip()[:200])
        return self._tenant(c, tenant_id)

    def verify(self, tenant_id: str, actor: str, evidence: str) -> dict:
        if not (evidence or "").strip():
            raise MembershipError("say how the organisation was verified (contract, call, document)")
        c = self.db
        t = self._tenant(c, tenant_id)
        if not t:
            raise LookupError(tenant_id)
        if t["created_by"] == actor:
            raise PermissionError("the person who registered a tenant cannot also verify it")
        c.execute("update tenants set status = 'verified', verified_by = ?, verified_at = ?, evidence = ? where id = ?",
                  (actor, time.time(), evidence.strip()[:1000], tenant_id))
        self._event(c, actor, "verified", tenant_id, evidence=evidence.strip()[:1000])
        return self._tenant(c, tenant_id)

    def suspend(self, tenant_id: str, actor: str, reason: str) -> dict:
        c = self.db
        if not self._tenant(c, tenant_id):
            raise LookupError(tenant_id)
        c.execute("update tenants set status = 'suspended' where id = ?", (tenant_id,))
        self._event(c, actor, "suspended", tenant_id, reason=(reason or "")[:500])
        return self._tenant(c, tenant_id)

    def assign(self, email: str, tenant_id: str, actor: str) -> dict:
        e = _email(email)
        c = self.db
        t = self._tenant(c, tenant_id)
        if not t:
            raise LookupError(tenant_id)
        if t["status"] != "verified":
            raise MembershipError(f"tenant {tenant_id} is {t['status']}; verify it before adding people")
        old = c.execute("select tenant, active from tenant_members where email = ?", (e,)).fetchone()
        if old and old[1] and old[0] != tenant_id:
            raise MembershipError(f"{e} already belongs to {old[0]}; remove that membership first")
        if old:
            c.execute("update tenant_members set tenant = ?, active = 1, assigned_by = ?, assigned_at = ? where email = ?",
                      (tenant_id, actor, time.time(), e))
        else:
            c.execute("insert into tenant_members (email, tenant, active, assigned_by, assigned_at) values (?, ?, 1, ?, ?)",
                      (e, tenant_id, actor, time.time()))
        self._event(c, actor, "assigned", tenant_id, e)
        return {"email": e, "tenant": tenant_id, "active": True}

    def remove(self, email: str, actor: str) -> dict:
        e = _email(email)
        c = self.db
        r = c.execute("select tenant from tenant_members where email = ? and active = 1", (e,)).fetchone()
        if not r:
            raise LookupError(e)
        c.execute("update tenant_members set active = 0 where email = ?", (e,))
        self._event(c, actor, "removed", r[0], e)
        return {"email": e, "tenant": r[0], "active": False}

    def tenant_of(self, email: str | None) -> str | None:
        """The verified tenant this exact address is actively assigned to, or None."""
        try:
            e = _email(email or "")
        except MembershipError:
            return None
        c = self.db
        r = c.execute("select m.tenant from tenant_members m join tenants t on t.id = m.tenant"
                      " where m.email = ? and m.active = 1 and t.status = 'verified'", (e,)).fetchone()
        return r[0] if r else None

    def list(self) -> list[dict]:
        c = self.db
        ids = [r[0] for r in c.execute("select id from tenants order by id").fetchall()]
        out = []
        for i in ids:
            t = self._tenant(c, i)
            t["members"] = [r[0] for r in c.execute("select email from tenant_members where tenant = ? and active = 1"
                                                    " order by email", (i,)).fetchall()]
            out.append(t)
        return out

    def events(self, limit: int = 200) -> list[dict]:
        c = self.db
        rows = c.execute("select at, actor, kind, tenant, email, body from tenant_events order by id desc limit ?",
                         (int(limit),)).fetchall()
        return [{"at": r[0], "actor": r[1], "kind": r[2], "tenant": r[3], "email": r[4], "body": json.loads(r[5] or "{}")}
                for r in rows]

    @staticmethod
    def plan_from_domains(emails: list[str]) -> dict[str, list[str]]:
        """Migration aid: the email-domain tenants people are in today, so an admin can register, verify and assign
        them deliberately. Shared mail providers are flagged instead of turned into a tenant."""
        from . import tenant as tenancy
        shared = {"gmail-com", "googlemail-com", "outlook-com", "hotmail-com", "yahoo-com", "icloud-com", "live-com",
                  "proton-me", "protonmail-com", "rediffmail-com"}
        plan: dict[str, list[str]] = {}
        for e in emails:
            t = tenancy.from_email(e)
            if t:
                plan.setdefault("needs-a-decision (shared mail provider)" if t in shared else t, []).append(e.lower())
        return plan
