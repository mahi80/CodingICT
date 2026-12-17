"""Organisation identity: verified hospitals, TPAs and insurers, with memberships and service accounts.

An organisation is registered unverified, then verified by someone other than its creator. Actors are only issued
through ``actor_for_organisation`` / ``authenticate_hospital`` after checking that the organisation is verified and
the user or service account has an active membership. Actor strings are therefore ``user:<email>`` or
``service_account:<id>``; a free-text name such as ``hospital:<name>`` is never accepted as an actor.

Records live in the shared DB adapter (SQLite locally, PostgreSQL when DATABASE_URL is set), scoped by tenant.
Service-account tokens are shown once and stored only as SHA-256 hashes.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
import uuid
from pathlib import Path

from .db import DB
from .policies.markets import normalize_market

ORG_KINDS = ("hospital", "tpa", "insurer")
PRINCIPAL_TYPES = ("user", "service_account")
ORG_ROLES = ("admin", "submitter", "reviewer", "approver", "viewer")
STATUSES = ("unverified", "pending", "verified", "suspended")
_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_COUNTRY = re.compile(r"^[A-Z]{2}$")


class OrganisationError(ValueError):
    pass


class UnknownOrganisation(LookupError):
    pass


class UnverifiedOrganisation(OrganisationError):
    pass


def _now() -> float:
    return time.time()


def _text(value, field: str, max_len: int = 200) -> str:
    if not isinstance(value, str) or not value.strip():
        raise OrganisationError(f"{field} is required")
    value = value.strip()
    if len(value) > max_len:
        raise OrganisationError(f"{field} must be at most {max_len} characters")
    return value


def _email(value: str) -> str:
    value = _text(value, "email", 254).lower()
    if not _EMAIL.match(value):
        raise OrganisationError("a valid email is required")
    return value


def _slug(value: str, max_len: int = 60) -> str:
    out = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return out[:max_len].strip("-") or uuid.uuid4().hex[:8]


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class OrganisationStore:
    def __init__(self, path: Path, db_url: str | None = None, db_schema: str | None = None,
                 tenant: str = "default"):
        if not isinstance(tenant, str) or not tenant.strip():
            raise OrganisationError("tenant is required")
        self.tenant = tenant.strip()
        self.db = DB(Path(path), db_url, db_schema, tenant=self.tenant)
        self.db.execute("""CREATE TABLE IF NOT EXISTS organisations (
            tenant_id TEXT NOT NULL, id TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL,
            registration_id TEXT, country TEXT NOT NULL, market TEXT NOT NULL, status TEXT NOT NULL,
            verification_evidence TEXT, created_by TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL,
            verified_by TEXT, verified_at DOUBLE PRECISION, metadata TEXT NOT NULL DEFAULT '{}',
            PRIMARY KEY (tenant_id, id))""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS organisation_memberships (
            tenant_id TEXT NOT NULL, org_id TEXT NOT NULL, principal_type TEXT NOT NULL,
            principal_id TEXT NOT NULL, role TEXT NOT NULL, status TEXT NOT NULL,
            added_by TEXT NOT NULL, added_at DOUBLE PRECISION NOT NULL, revoked_by TEXT,
            revoked_at DOUBLE PRECISION, PRIMARY KEY (tenant_id, org_id, principal_type, principal_id))""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS organisation_service_accounts (
            tenant_id TEXT NOT NULL, id TEXT NOT NULL, org_id TEXT NOT NULL, name TEXT NOT NULL,
            token_hash TEXT NOT NULL, status TEXT NOT NULL, created_by TEXT NOT NULL,
            created_at DOUBLE PRECISION NOT NULL, revoked_by TEXT, revoked_at DOUBLE PRECISION,
            PRIMARY KEY (tenant_id, id))""")
        self.db.commit()

    # ------------------------------------------------------------------ rows
    @staticmethod
    def _org_row(r) -> dict:
        keys = ("id", "kind", "name", "registration_id", "country", "market", "status",
                "verification_evidence", "created_by", "created_at", "verified_by", "verified_at")
        d = dict(zip(keys, r[:12]))
        d["metadata"] = json.loads(r[12] or "{}") if len(r) > 12 else {}
        d["verified"] = d["status"] == "verified"
        return d

    @staticmethod
    def _member_row(r) -> dict:
        keys = ("org_id", "principal_type", "principal_id", "role", "status",
                "added_by", "added_at", "revoked_by", "revoked_at")
        return dict(zip(keys, r))

    def _org(self, org_id: str) -> dict:
        org_id = _text(org_id, "organisation id", 80).lower()
        row = self.db.execute(
            "SELECT id, kind, name, registration_id, country, market, status, verification_evidence, "
            "created_by, created_at, verified_by, verified_at, metadata FROM organisations "
            "WHERE tenant_id=? AND id=?", (self.tenant, org_id)).fetchone()
        if not row:
            raise UnknownOrganisation(f"unknown organisation {org_id!r}")
        return self._org_row(row)

    def _member(self, org_id: str, principal_type: str, principal_id: str) -> dict | None:
        row = self.db.execute(
            "SELECT org_id, principal_type, principal_id, role, status, added_by, added_at, revoked_by, revoked_at "
            "FROM organisation_memberships WHERE tenant_id=? AND org_id=? AND principal_type=? AND principal_id=?",
            (self.tenant, org_id, principal_type, principal_id)).fetchone()
        return self._member_row(row) if row else None

    @staticmethod
    def _actor(principal_type: str, principal_id: str) -> str:
        return f"{principal_type}:{principal_id}"

    # ------------------------------------------------------------------ organisations
    def register_organisation(self, kind: str, name: str, created_by: str, *, org_id: str | None = None,
                              registration_id: str | None = None, country: str = "US",
                              market: str = "US", metadata: dict | None = None,
                              created_at: float | None = None) -> dict:
        if kind not in ORG_KINDS:
            raise OrganisationError(f"kind must be one of {ORG_KINDS}")
        name = _text(name, "name")
        created_by = _text(created_by, "created_by", 254).lower()
        if org_id is None:
            base = f"{kind}-{_slug(name)}"
            org_id = base[:80]
        org_id = _text(org_id, "organisation id", 80).lower()
        if not _ID.match(org_id):
            raise OrganisationError("organisation id must be lower-case letters, digits, '.', '_' or '-' (max 80)")
        country = _text(country, "country", 2).upper()
        if not _COUNTRY.match(country):
            raise OrganisationError("country must be an ISO 3166-1 alpha-2 code")
        market = normalize_market(market)
        if self.db.execute("SELECT 1 FROM organisations WHERE tenant_id=? AND id=?",
                           (self.tenant, org_id)).fetchone():
            raise OrganisationError(f"organisation {org_id!r} already exists")
        meta = {} if metadata is None else metadata
        if not isinstance(meta, dict):
            raise OrganisationError("metadata must be an object")
        now = _now() if created_at is None else float(created_at)
        self.db.execute(
            "INSERT INTO organisations (tenant_id, id, kind, name, registration_id, country, market, status, "
            "verification_evidence, created_by, created_at, verified_by, verified_at, metadata) "
            "VALUES (?,?,?,?,?,?,?,'unverified',NULL,?,?,NULL,NULL,?)",
            (self.tenant, org_id, kind, name, registration_id, country, market, created_by, now,
             json.dumps(meta, sort_keys=True)))
        self.db.commit()
        return self.get_organisation(org_id)

    def get_organisation(self, org_id: str) -> dict:
        return self._org(org_id)

    def list_organisations(self, kind: str | None = None, status: str | None = None) -> list[dict]:
        if kind is not None and kind not in ORG_KINDS:
            raise OrganisationError(f"kind must be one of {ORG_KINDS}")
        if status is not None and status not in STATUSES:
            raise OrganisationError(f"status must be one of {STATUSES}")
        sql = ("SELECT id, kind, name, registration_id, country, market, status, verification_evidence, "
               "created_by, created_at, verified_by, verified_at, metadata FROM organisations WHERE tenant_id=?")
        params: list = [self.tenant]
        if kind is not None:
            sql += " AND kind=?"; params.append(kind)
        if status is not None:
            sql += " AND status=?"; params.append(status)
        sql += " ORDER BY kind, id"
        return [self._org_row(r) for r in self.db.execute(sql, tuple(params)).fetchall()]

    def request_verification(self, org_id: str, actor: str, evidence: str = "") -> dict:
        actor = _text(actor, "actor", 254).lower()
        org = self._org(org_id)
        if org["status"] not in ("unverified", "pending"):
            raise OrganisationError(f"organisation {org['id']!r} is {org['status']}")
        self.db.execute("UPDATE organisations SET status='pending', verification_evidence=? "
                        "WHERE tenant_id=? AND id=?", (evidence[:4000], self.tenant, org["id"]))
        self.db.commit()
        return self.get_organisation(org["id"])

    def verify_organisation(self, org_id: str, verified_by: str, evidence: str = "") -> dict:
        org = self._org(org_id)
        verified_by = _text(verified_by, "verified_by", 254).lower()
        if verified_by == org["created_by"].lower():
            raise OrganisationError("verifier must be a different person from the creator")
        if org["status"] not in ("unverified", "pending"):
            raise OrganisationError(f"organisation {org['id']!r} is {org['status']} and cannot be verified")
        now = _now()
        self.db.execute("UPDATE organisations SET status='verified', verified_by=?, verified_at=?, "
                        "verification_evidence=? WHERE tenant_id=? AND id=?",
                        (verified_by, now, (evidence or org.get("verification_evidence") or "")[:4000],
                         self.tenant, org["id"]))
        self.db.commit()
        return self.get_organisation(org["id"])

    def suspend_organisation(self, org_id: str, actor: str, reason: str = "") -> dict:
        org = self._org(org_id)
        actor = _text(actor, "actor", 254).lower()
        if org["status"] != "verified":
            raise OrganisationError(f"organisation {org['id']!r} is {org['status']}, not verified")
        meta = {**(org.get("metadata") or {}), "suspended_by": actor, "suspension_reason": reason[:1000]}
        self.db.execute("UPDATE organisations SET status='suspended', metadata=? WHERE tenant_id=? AND id=?",
                        (json.dumps(meta, sort_keys=True), self.tenant, org["id"]))
        self.db.commit()
        return self.get_organisation(org["id"])

    # ------------------------------------------------------------------ memberships
    def add_member(self, org_id: str, principal_type: str, principal_id: str, role: str,
                   added_by: str, *, require_verified: bool = True) -> dict:
        org = self._org(org_id)
        if require_verified and org["status"] != "verified":
            raise UnverifiedOrganisation(
                f"organisation {org['id']!r} is {org['status']}; verify it before adding members")
        if principal_type not in PRINCIPAL_TYPES:
            raise OrganisationError(f"principal_type must be one of {PRINCIPAL_TYPES}")
        if role not in ORG_ROLES:
            raise OrganisationError(f"role must be one of {ORG_ROLES}")
        added_by = _text(added_by, "added_by", 254).lower()
        if principal_type == "user":
            principal_id = _email(principal_id)
        else:
            principal_id = _text(principal_id, "service account id", 80).lower()
            row = self.db.execute("SELECT org_id, status FROM organisation_service_accounts "
                                  "WHERE tenant_id=? AND id=?", (self.tenant, principal_id)).fetchone()
            if not row or row[0] != org["id"]:
                raise OrganisationError(f"service account {principal_id!r} does not belong to {org['id']!r}")
            if row[1] != "active":
                raise OrganisationError(f"service account {principal_id!r} is revoked")
        now = _now()
        existing = self._member(org["id"], principal_type, principal_id)
        if existing:
            self.db.execute("UPDATE organisation_memberships SET role=?, status='active', added_by=?, added_at=?, "
                            "revoked_by=NULL, revoked_at=NULL WHERE tenant_id=? AND org_id=? AND principal_type=? "
                            "AND principal_id=?", (role, added_by, now, self.tenant, org["id"], principal_type, principal_id))
        else:
            self.db.execute(
                "INSERT INTO organisation_memberships (tenant_id, org_id, principal_type, principal_id, role, "
                "status, added_by, added_at, revoked_by, revoked_at) VALUES (?,?,?,?,?,'active',?,?,NULL,NULL)",
                (self.tenant, org["id"], principal_type, principal_id, role, added_by, now))
        self.db.commit()
        return self._member(org["id"], principal_type, principal_id) or {}

    def revoke_member(self, org_id: str, principal_type: str, principal_id: str, revoked_by: str) -> dict:
        org = self._org(org_id)
        if principal_type not in PRINCIPAL_TYPES:
            raise OrganisationError(f"principal_type must be one of {PRINCIPAL_TYPES}")
        principal_id = _email(principal_id) if principal_type == "user" else _text(principal_id, "principal id", 80).lower()
        revoked_by = _text(revoked_by, "revoked_by", 254).lower()
        if not self._member(org["id"], principal_type, principal_id):
            raise LookupError(f"{principal_type}:{principal_id} is not a member of {org['id']!r}")
        self.db.execute("UPDATE organisation_memberships SET status='revoked', revoked_by=?, revoked_at=? "
                        "WHERE tenant_id=? AND org_id=? AND principal_type=? AND principal_id=?",
                        (revoked_by, _now(), self.tenant, org["id"], principal_type, principal_id))
        self.db.commit()
        return self._member(org["id"], principal_type, principal_id) or {}

    def memberships(self, org_id: str, active_only: bool = True) -> list[dict]:
        org = self._org(org_id)
        sql = ("SELECT org_id, principal_type, principal_id, role, status, added_by, added_at, revoked_by, revoked_at "
               "FROM organisation_memberships WHERE tenant_id=? AND org_id=?")
        if active_only:
            sql += " AND status='active'"
        sql += " ORDER BY principal_type, principal_id"
        return [self._member_row(r) for r in self.db.execute(sql, (self.tenant, org["id"])).fetchall()]

    # ------------------------------------------------------------------ service accounts
    def create_service_account(self, org_id: str, name: str, created_by: str, *, role: str = "submitter") -> dict:
        org = self._org(org_id)
        if org["status"] != "verified":
            raise UnverifiedOrganisation(f"organisation {org['id']!r} is {org['status']}; verify it first")
        name = _text(name, "name")
        created_by = _text(created_by, "created_by", 254).lower()
        if role not in ORG_ROLES:
            raise OrganisationError(f"role must be one of {ORG_ROLES}")
        account_id = f"sa-{uuid.uuid4().hex[:12]}"
        token = f"csa_{secrets.token_urlsafe(32)}"
        now = _now()
        self.db.execute(
            "INSERT INTO organisation_service_accounts (tenant_id, id, org_id, name, token_hash, status, "
            "created_by, created_at, revoked_by, revoked_at) VALUES (?,?,?,?,?,'active',?,?,NULL,NULL)",
            (self.tenant, account_id, org["id"], name, _hash_token(token), created_by, now))
        self.db.commit()
        self.add_member(org["id"], "service_account", account_id, role, created_by, require_verified=True)
        return {"id": account_id, "org_id": org["id"], "name": name, "role": role, "status": "active",
                "token": token, "created_by": created_by, "created_at": now}

    def revoke_service_account(self, account_id: str, revoked_by: str, org_id: str | None = None) -> dict:
        account_id = _text(account_id, "service account id", 80).lower()
        revoked_by = _text(revoked_by, "revoked_by", 254).lower()
        row = self.db.execute("SELECT id, org_id, name, status FROM organisation_service_accounts "
                              "WHERE tenant_id=? AND id=?", (self.tenant, account_id)).fetchone()
        if not row or (org_id is not None and row[1] != org_id.lower()):
            raise LookupError(f"unknown service account {account_id!r}")
        now = _now()
        self.db.execute("UPDATE organisation_service_accounts SET status='revoked', revoked_by=?, revoked_at=? "
                        "WHERE tenant_id=? AND id=?", (revoked_by, now, self.tenant, account_id))
        self.db.execute("UPDATE organisation_memberships SET status='revoked', revoked_by=?, revoked_at=? "
                        "WHERE tenant_id=? AND org_id=? AND principal_type='service_account' AND principal_id=?",
                        (revoked_by, now, self.tenant, row[1], account_id))
        self.db.commit()
        return {"id": account_id, "org_id": row[1], "name": row[2], "status": "revoked",
                "revoked_by": revoked_by, "revoked_at": now}

    def authenticate_service_account(self, token: str) -> dict:
        if not isinstance(token, str) or not token.startswith("csa_"):
            raise PermissionError("invalid service account token")
        row = self.db.execute("SELECT id, org_id, name, status FROM organisation_service_accounts "
                              "WHERE tenant_id=? AND token_hash=?", (self.tenant, _hash_token(token))).fetchone()
        if not row or row[3] != "active":
            raise PermissionError("invalid or revoked service account token")
        org = self._org(row[1])
        if org["status"] != "verified":
            raise UnverifiedOrganisation(f"organisation {org['id']!r} is {org['status']}")
        member = self._member(org["id"], "service_account", row[0])
        if not member or member["status"] != "active":
            raise PermissionError("service account has no active organisation membership")
        return {"actor": self._actor("service_account", row[0]), "organisation_id": org["id"],
                "organisation_kind": org["kind"], "organisation_name": org["name"], "principal_type": "service_account",
                "principal_id": row[0], "role": member["role"]}

    # ------------------------------------------------------------------ authenticated actors
    def actor_for_organisation(self, org_id: str, principal_type: str, principal_id: str) -> dict:
        org = self._org(org_id)
        if org["status"] != "verified":
            raise UnverifiedOrganisation(f"organisation {org['id']!r} is {org['status']}")
        if principal_type not in PRINCIPAL_TYPES:
            raise OrganisationError(f"principal_type must be one of {PRINCIPAL_TYPES}")
        principal_id = _email(principal_id) if principal_type == "user" else _text(principal_id, "principal id", 80).lower()
        member = self._member(org["id"], principal_type, principal_id)
        if not member or member["status"] != "active":
            raise PermissionError(f"{principal_type}:{principal_id} is not an active member of {org['id']!r}")
        return {"actor": self._actor(principal_type, principal_id), "organisation_id": org["id"],
                "organisation_kind": org["kind"], "organisation_name": org["name"],
                "principal_type": principal_type, "principal_id": principal_id, "role": member["role"]}

    def authenticate_hospital(self, *, email: str | None = None, service_token: str | None = None,
                              org_id: str | None = None) -> dict:
        """Authenticate a hospital user or service account and return its verified hospital actor context."""
        if bool(email) == bool(service_token):
            raise OrganisationError("provide exactly one of email or service_token")
        if service_token:
            ctx = self.authenticate_service_account(service_token)
            if org_id is not None and ctx["organisation_id"] != org_id.strip().lower():
                raise PermissionError("service account does not belong to that hospital")
            if ctx["organisation_kind"] != "hospital":
                raise PermissionError("service account is not attached to a hospital organisation")
            return ctx
        email = _email(email or "")
        if org_id is not None:
            ctx = self.actor_for_organisation(org_id, "user", email)
            if ctx["organisation_kind"] != "hospital":
                raise PermissionError(f"organisation {ctx['organisation_id']!r} is not a hospital")
            return ctx
        rows = self.db.execute(
            "SELECT m.org_id, m.role, o.status FROM organisation_memberships m JOIN organisations o "
            "ON o.tenant_id=m.tenant_id AND o.id=m.org_id WHERE m.tenant_id=? AND m.principal_type='user' "
            "AND m.principal_id=? AND m.status='active' AND o.kind='hospital' "
            "ORDER BY m.org_id", (self.tenant, email)).fetchall()
        if not rows:
            raise PermissionError("no active verified hospital membership for this user")
        verified = [r for r in rows if r[2] == "verified"]
        if not verified:
            raise UnverifiedOrganisation(f"organisation {rows[0][0]!r} is {rows[0][2]}")
        if len(verified) > 1:
            raise OrganisationError("user belongs to multiple hospitals; pass org_id")
        return self.actor_for_organisation(verified[0][0], "user", email)
