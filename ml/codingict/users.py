"""Who may use the tool: sign-in requests, admin approval and roles.

The Next.js app signs people in with Google or Microsoft (Auth.js). On every sign-in it calls
POST /auth/users/login. A new email is stored as `pending`; only an admin can approve it. Emails in
ADMIN_EMAILS are platform admins and are always approved; emails in APPROVED_EMAILS
(e.g. a trusted reviewer) are approved on first sign-in, and so are Google-verified addresses in
APPROVED_DOMAINS. USER_ROLES maps emails to roles ("email:role,..."); admins are always
platform_admin and approved people default to coder.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from .db import DB

STATUSES = ("pending", "approved", "denied")
ROLES = ("coder", "auditor", "supervisor", "physician", "tenant_admin", "platform_admin")
ROLE_PERMISSIONS = {
    "coder": {"read", "encounters:write", "review:write", "flows:edit"},
    "auditor": {"read"},
    "supervisor": {"read", "review:write"},               # the team lead: level 2 of the review ladder (ladder.py)
    "physician": {"read", "review:write"},                # level 3: answers what is passed up, changes no code
    "tenant_admin": {"read", "admin:tenant", "users:approve", "flows:edit", "encounters:write"},
    "platform_admin": {"read", "admin:tenant", "admin:platform", "users:approve", "roles:write"},
}


def _emails(var: str) -> set[str]:
    return {e.strip().lower() for e in os.environ.get(var, "").split(",") if e.strip()}


def admin_emails() -> set[str]:
    """Can use the tool and approve or deny other people."""
    return _emails("ADMIN_EMAILS")


def approved_domains() -> set[str]:
    """Email domains approved on first sign-in, e.g. "xpertdox.com" (APPROVED_DOMAINS, comma separated)."""
    return {d.lstrip("@") for d in _emails("APPROVED_DOMAINS")}


def configured_roles() -> dict[str, str]:
    out: dict[str, str] = {}
    for item in os.environ.get("USER_ROLES", "").split(","):
        if ":" not in item:
            continue
        email, role = (part.strip().lower() for part in item.split(":", 1))
        if email and role in ROLES:
            out[email] = role
    return out


def role_for(email: str, stored: str | None = None) -> str:
    email = email.lower()
    if email in admin_emails():
        return "platform_admin"
    if stored in ROLES:
        return stored
    configured = configured_roles().get(email)
    if configured:
        return configured
    return "coder"


CODER_PERMISSIONS = {"encounters:write", "review:write", "flows:edit"}


def admins_can_code() -> bool:
    """Small teams: the platform admin also codes and reviews. Set ADMINS_CAN_CODE=0 for strict separation of duties."""
    return os.environ.get("ADMINS_CAN_CODE", "1") != "0"


def permissions_for(role: str | None) -> set[str]:
    perms = set(ROLE_PERMISSIONS.get(role or "", set()))
    if role == "platform_admin" and admins_can_code():
        perms |= CODER_PERMISSIONS
    return perms


def approved_ms_tenants() -> set[str]:
    """Microsoft Entra tenants (directory ids) whose own members are trusted for a listed domain
    (APPROVED_MS_TENANTS, comma separated)."""
    return {t.strip().lower() for t in os.environ.get("APPROVED_MS_TENANTS", "").split(",") if t.strip()}


MICROSOFT = "microsoft-entra-id"


def auto_approve(email: str, provider: str | None, verified: bool, ms_tenant: str | None = None) -> bool:
    """Approve without an admin? Listed emails always; a listed domain only when the identity provider
    proved the person owns the address: Google's email_verified, or a Microsoft sign-in by a member (not a guest)
    of a tenant listed in APPROVED_MS_TENANTS, whose own administrators issue its addresses. Any other Microsoft
    sign-in can carry an unverified email claim, so a domain match still waits for an admin."""
    if email in preapproved_emails():
        return True
    domain = email.rsplit("@", 1)[-1]
    if domain not in approved_domains():
        return False
    if provider == "google":
        return verified
    if provider == MICROSOFT:
        return bool(ms_tenant) and ms_tenant.strip().lower() in approved_ms_tenants()
    return False


def preapproved_emails() -> set[str]:
    """Can use the tool (code, review, train) from their first sign-in, without waiting for an admin."""
    return _emails("APPROVED_EMAILS") | admin_emails()


class UserStore:
    def __init__(self, path: Path, db_url: str | None = None, db_schema: str | None = None):
        self.db = DB(path, db_url, db_schema)  # SQLite file, or PostgreSQL when DATABASE_URL is set
        self.db.execute("""create table if not exists users (
            email text primary key, name text, provider text, status text not null,
            created double precision, last_login double precision, decided_by text, decided_at double precision,
            role text not null default 'coder')""")
        self._ensure_role_column()
        self.db.commit()

    def _ensure_role_column(self) -> None:
        if self.db.kind == "sqlite":
            cols = {r[1] for r in self.db.execute("PRAGMA table_info(users)").fetchall()}
            if "role" not in cols:
                self.db.execute("ALTER TABLE users ADD COLUMN role text not null default 'coder'")
        else:
            self.db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS role text not null default 'coder'")

    @staticmethod
    def _row(r) -> dict:
        keys = ("email", "name", "provider", "status", "created", "last_login", "decided_by", "decided_at", "role")
        d = dict(zip(keys, r))
        d["role"] = role_for(d["email"], d.get("role"))
        d["admin"] = d["role"] in ("tenant_admin", "platform_admin")
        return d

    def get(self, email: str) -> dict | None:
        r = self.db.execute("select * from users where email = ?", (email.lower(),)).fetchone()
        return self._row(r) if r else None

    def login(self, email: str, name: str | None, provider: str | None, verified: bool = False,
              ms_tenant: str | None = None) -> dict:
        email = email.strip().lower()
        if "@" not in email:
            raise ValueError("invalid email")
        now = time.time()
        initial_role = role_for(email)
        if self.get(email) is None:
            status = "approved" if auto_approve(email, provider, verified, ms_tenant) else "pending"
            self.db.execute("insert into users (email, name, provider, status, created, last_login, decided_by, "
                            "decided_at, role) values (?,?,?,?,?,?,?,?,?) on conflict (email) do nothing",
                            (email, name, provider, status, now, now, None, None, initial_role))
        else:
            self.db.execute("update users set last_login = ?, name = coalesce(?, name), provider = coalesce(?, provider)"
                            " where email = ?", (now, name, provider, email))
            if email in admin_emails():
                self.db.execute("update users set role = 'platform_admin' where email = ?", (email,))
        if email in admin_emails():
            self.db.execute("update users set status = 'approved' where email = ?", (email,))
        elif auto_approve(email, provider, verified, ms_tenant):  # listed after a first sign-in; an admin's denial still wins
            self.db.execute("update users set status = 'approved' where email = ? and status = 'pending'", (email,))
        self.db.commit()
        return self.get(email)

    def decide(self, email: str, status: str, admin: str) -> dict:
        if status not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}")
        email = email.lower()
        if self.get(email) is None:
            raise KeyError(email)
        if email in admin_emails() and status != "approved":
            raise ValueError("an admin listed in ADMIN_EMAILS cannot be denied")
        self.db.execute("update users set status = ?, decided_by = ?, decided_at = ? where email = ?",
                        (status, admin.lower(), time.time(), email))
        self.db.commit()
        return self.get(email)

    def set_role(self, email: str, role: str, actor: str) -> dict:
        if role not in ROLES:
            raise ValueError(f"role must be one of {ROLES}")
        email = email.lower()
        if self.get(email) is None:
            raise KeyError(email)
        if email in admin_emails() and role != "platform_admin":
            raise ValueError("an admin listed in ADMIN_EMAILS must stay platform_admin")
        self.db.execute("update users set role = ? where email = ?", (role, email))
        self.db.commit()
        return self.get(email)

    def pending_count(self) -> int:
        return int(self.db.execute("select count(*) from users where status = 'pending'").fetchone()[0])

    def all(self) -> list[dict]:
        rows = self.db.execute("select * from users order by case status when 'pending' then 0 "
                               "when 'approved' then 1 else 2 end, created desc").fetchall()
        return [self._row(r) for r in rows]
