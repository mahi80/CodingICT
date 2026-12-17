"""Who may use the tool: sign-in requests and admin approval.

The Next.js app signs people in with Google or Microsoft (Auth.js). On every sign-in it calls
POST /auth/users/login. A new email is stored as `pending`; only an admin can approve it. Emails in
ADMIN_EMAILS are admins and are always approved; emails in APPROVED_EMAILS
(e.g. a trusted reviewer) are approved on first sign-in, and so are Google-verified addresses in
APPROVED_DOMAINS (e.g. xpertdox.com). The web app lets a person past the sign-in page
only when this store says `approved`.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from .db import DB

STATUSES = ("pending", "approved", "denied")


def _emails(var: str) -> set[str]:
    return {e.strip().lower() for e in os.environ.get(var, "").split(",") if e.strip()}


def admin_emails() -> set[str]:
    """Can use the tool and approve or deny other people."""
    return _emails("ADMIN_EMAILS")


def approved_domains() -> set[str]:
    """Email domains approved on first sign-in, e.g. "xpertdox.com" (APPROVED_DOMAINS, comma separated)."""
    return {d.lstrip("@") for d in _emails("APPROVED_DOMAINS")}


def auto_approve(email: str, provider: str | None, verified: bool) -> bool:
    """Approve without an admin? Listed emails always; a listed domain only when the identity provider
    proved the person owns the address (Google's email_verified). Microsoft sign-ins can carry an
    unverified email claim, so for them a domain match still waits for an admin."""
    if email in preapproved_emails():
        return True
    domain = email.rsplit("@", 1)[-1]
    return domain in approved_domains() and verified and provider == "google"


def preapproved_emails() -> set[str]:
    """Can use the tool (code, review, train) from their first sign-in, without waiting for an admin."""
    return _emails("APPROVED_EMAILS") | admin_emails()


class UserStore:
    def __init__(self, path: Path, db_url: str | None = None, db_schema: str | None = None):
        self.db = DB(path, db_url, db_schema)  # SQLite file, or PostgreSQL when DATABASE_URL is set
        self.db.execute("""create table if not exists users (
            email text primary key, name text, provider text, status text not null,
            created double precision, last_login double precision, decided_by text, decided_at double precision)""")
        self.db.commit()

    @staticmethod
    def _row(r) -> dict:
        keys = ("email", "name", "provider", "status", "created", "last_login", "decided_by", "decided_at")
        d = dict(zip(keys, r))
        d["admin"] = d["email"] in admin_emails()
        return d

    def get(self, email: str) -> dict | None:
        r = self.db.execute("select * from users where email = ?", (email.lower(),)).fetchone()
        return self._row(r) if r else None

    def login(self, email: str, name: str | None, provider: str | None, verified: bool = False) -> dict:
        email = email.strip().lower()
        if "@" not in email:
            raise ValueError("invalid email")
        now = time.time()
        if self.get(email) is None:
            status = "approved" if auto_approve(email, provider, verified) else "pending"
            self.db.execute("insert into users values (?,?,?,?,?,?,?,?) on conflict (email) do nothing",
                            (email, name, provider, status, now, now, None, None))
        else:
            self.db.execute("update users set last_login = ?, name = coalesce(?, name), provider = coalesce(?, provider)"
                            " where email = ?", (now, name, provider, email))
        if email in admin_emails():
            self.db.execute("update users set status = 'approved' where email = ?", (email,))
        elif auto_approve(email, provider, verified):  # listed after a first sign-in; an admin's denial still wins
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

    def pending_count(self) -> int:
        return int(self.db.execute("select count(*) from users where status = 'pending'").fetchone()[0])

    def all(self) -> list[dict]:
        rows = self.db.execute("select * from users order by case status when 'pending' then 0 "
                               "when 'approved' then 1 else 2 end, created desc").fetchall()
        return [self._row(r) for r in rows]
