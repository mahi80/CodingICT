"""Organisation identity: verification, memberships, service accounts and authenticated hospital actors."""

from __future__ import annotations

import hashlib

import pytest

from codingict.orgs import (
    OrganisationError,
    OrganisationStore,
    UnknownOrganisation,
    UnverifiedOrganisation,
)


def _verified_hospital(store, org_id="hospital-demo", name="Demo Hospital"):
    store.register_organisation("hospital", name, "creator@example.com", org_id=org_id,
                                registration_id="REG-001", country="IN", market="IN")
    return store.verify_organisation(org_id, "verifier@example.com", "checked registry")


def test_organisation_lifecycle_and_verification_separation(tmp_path):
    store = OrganisationStore(tmp_path / "orgs.sqlite")
    org = store.register_organisation("hospital", "Demo Hospital", "Creator@Example.com",
                                      registration_id="REG-1", country="in", market="india")
    assert org["id"] == "hospital-demo-hospital"
    assert org["status"] == "unverified" and org["verified"] is False
    assert org["country"] == "IN" and org["market"] == "IN"
    assert store.list_organisations(kind="hospital", status="unverified") == [org]

    with pytest.raises(OrganisationError):
        store.verify_organisation(org["id"], "creator@example.com")
    pending = store.request_verification(org["id"], "ops@example.com", "documents uploaded")
    assert pending["status"] == "pending"
    verified = store.verify_organisation(org["id"], "verifier@example.com", "registry checked")
    assert verified["status"] == "verified" and verified["verified"] is True
    assert verified["verified_by"] == "verifier@example.com" and verified["verified_at"]
    with pytest.raises(OrganisationError):
        store.register_organisation("clinic", "Bad Kind", "creator@example.com")
    with pytest.raises(OrganisationError):
        store.register_organisation("hospital", "Bad Country", "creator@example.com", country="IND")
    with pytest.raises(OrganisationError):
        store.register_organisation("tpa", "Demo TPA", "creator@example.com", org_id="Bad Id")
    with pytest.raises(UnknownOrganisation):
        store.get_organisation("missing")


def test_memberships_require_verified_org_and_issue_authenticated_actor(tmp_path):
    store = OrganisationStore(tmp_path / "orgs.sqlite")
    store.register_organisation("hospital", "Demo Hospital", "creator@example.com", org_id="hospital-demo")
    with pytest.raises(UnverifiedOrganisation):
        store.add_member("hospital-demo", "user", "doctor@example.com", "submitter", "admin@example.com")
    store.verify_organisation("hospital-demo", "verifier@example.com")
    member = store.add_member("hospital-demo", "user", "Doctor@Example.com", "submitter", "admin@example.com")
    assert member["principal_id"] == "doctor@example.com" and member["role"] == "submitter"
    assert member["status"] == "active"

    ctx = store.authenticate_hospital(email="doctor@example.com")
    assert ctx["actor"] == "user:doctor@example.com"
    assert ctx["organisation_id"] == "hospital-demo" and ctx["organisation_kind"] == "hospital"
    assert ctx["role"] == "submitter"
    # Free-text hospital:<name> is not an accepted identity anywhere in this API.
    with pytest.raises(OrganisationError):
        store.authenticate_hospital(email="doctor@example.com", service_token="csa_x")
    with pytest.raises(OrganisationError):
        store.authenticate_hospital()
    with pytest.raises(PermissionError):
        store.authenticate_hospital(email="stranger@example.com")
    with pytest.raises(OrganisationError):
        store.add_member("hospital-demo", "user", "doctor@example.com", "superuser", "admin@example.com")

    revoked = store.revoke_member("hospital-demo", "user", "doctor@example.com", "admin@example.com")
    assert revoked["status"] == "revoked" and revoked["revoked_by"] == "admin@example.com"
    with pytest.raises(PermissionError):
        store.authenticate_hospital(email="doctor@example.com")
    assert store.memberships("hospital-demo") == []
    assert len(store.memberships("hospital-demo", active_only=False)) == 1


def test_service_account_token_is_hashed_shown_once_and_actor_is_service_account(tmp_path):
    store = OrganisationStore(tmp_path / "orgs.sqlite")
    _verified_hospital(store)
    created = store.create_service_account("hospital-demo", "Admissions bot", "admin@example.com",
                                           role="submitter")
    assert created["token"].startswith("csa_") and created["id"].startswith("sa-")
    stored = store.db.execute("SELECT token_hash FROM organisation_service_accounts WHERE tenant_id=? AND id=?",
                              (store.tenant, created["id"])).fetchone()
    assert stored[0] == hashlib.sha256(created["token"].encode()).hexdigest()
    assert created["token"] not in stored[0]
    if store.db.kind == "sqlite":
        assert created["token"].encode() not in (tmp_path / "orgs.sqlite").read_bytes()
    assert store.memberships("hospital-demo")[0]["principal_type"] == "service_account"

    ctx = store.authenticate_hospital(service_token=created["token"])
    assert ctx["actor"] == f"service_account:{created['id']}"
    assert ctx["organisation_id"] == "hospital-demo" and ctx["role"] == "submitter"
    assert store.authenticate_service_account(created["token"])["actor"] == ctx["actor"]

    with pytest.raises(PermissionError):
        store.authenticate_hospital(service_token="csa_not-a-real-token")
    revoked = store.revoke_service_account(created["id"], "admin@example.com")
    assert revoked["status"] == "revoked"
    with pytest.raises(PermissionError):
        store.authenticate_service_account(created["token"])
    with pytest.raises(PermissionError):
        store.authenticate_hospital(service_token=created["token"])


def test_actor_requires_exact_hospital_kind_and_tenant_isolation(tmp_path):
    store = OrganisationStore(tmp_path / "orgs.sqlite")
    store.register_organisation("tpa", "Demo TPA", "creator@example.com", org_id="tpa-demo", market="IN")
    store.verify_organisation("tpa-demo", "verifier@example.com")
    store.add_member("tpa-demo", "user", "adjuster@example.com", "reviewer", "admin@example.com")
    with pytest.raises(PermissionError):
        store.authenticate_hospital(email="adjuster@example.com", org_id="tpa-demo")
    ctx = store.actor_for_organisation("tpa-demo", "user", "adjuster@example.com")
    assert ctx["actor"] == "user:adjuster@example.com" and ctx["role"] == "reviewer"

    other = OrganisationStore(tmp_path / "orgs.sqlite", tenant="other-tenant")
    with pytest.raises(UnknownOrganisation):
        other.get_organisation("tpa-demo")
    assert other.list_organisations() == []


def test_suspension_stops_existing_members_and_accounts(tmp_path):
    store = OrganisationStore(tmp_path / "orgs.sqlite")
    _verified_hospital(store)
    store.add_member("hospital-demo", "user", "doctor@example.com", "approver", "admin@example.com")
    account = store.create_service_account("hospital-demo", "Bill bot", "admin@example.com")
    assert store.authenticate_hospital(email="doctor@example.com")["role"] == "approver"
    suspended = store.suspend_organisation("hospital-demo", "compliance@example.com", "licence lapsed")
    assert suspended["status"] == "suspended" and suspended["metadata"]["suspension_reason"] == "licence lapsed"
    with pytest.raises(UnverifiedOrganisation):
        store.authenticate_hospital(email="doctor@example.com")
    with pytest.raises(UnverifiedOrganisation):
        store.authenticate_service_account(account["token"])
