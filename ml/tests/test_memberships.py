"""Milestone 1: tenants come from verified membership, not from the email domain (TENANT_SOURCE=membership)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from codingict import api, tenants_api
from codingict.memberships import MembershipError, TenantDirectory


def test_maker_checker_and_assignment(tmp_path):
    d = TenantDirectory(tmp_path / "t.sqlite")
    d.register("apollo-demo", "Apollo (demo)", "ops1@platform.example")
    with pytest.raises(MembershipError):            # unverified tenants take no members
        d.assign("a@apollo.example", "apollo-demo", "ops1@platform.example")
    with pytest.raises(PermissionError):            # the registrar cannot verify
        d.verify("apollo-demo", "ops1@platform.example", "signed contract")
    with pytest.raises(MembershipError):            # evidence is required
        d.verify("apollo-demo", "ops2@platform.example", "")
    d.verify("apollo-demo", "ops2@platform.example", "signed contract 2026-12-01")
    d.assign("A@Apollo.example", "apollo-demo", "ops1@platform.example")
    assert d.tenant_of("a@apollo.example") == "apollo-demo"
    assert d.tenant_of("b@apollo.example") is None      # same domain, not assigned: no tenant
    d.register("fortis-demo", "Fortis (demo)", "ops1@platform.example")
    d.verify("fortis-demo", "ops2@platform.example", "call")
    with pytest.raises(MembershipError):            # one active tenant per person
        d.assign("a@apollo.example", "fortis-demo", "ops1@platform.example")
    d.suspend("apollo-demo", "ops2@platform.example", "contract ended")
    assert d.tenant_of("a@apollo.example") is None      # suspended tenant: no access
    d.remove("a@apollo.example", "ops1@platform.example")
    d.assign("a@apollo.example", "fortis-demo", "ops1@platform.example")
    assert d.tenant_of("a@apollo.example") == "fortis-demo"
    kinds = [e["kind"] for e in d.events()]
    assert kinds.count("assigned") == 2 and "verified" in kinds and "removed" in kinds


def test_migration_plan_flags_shared_mail_providers():
    plan = TenantDirectory.plan_from_domains(["x@gmail.com", "y@apollo.example", "z@apollo.example"])
    assert plan["apollo-example"] == ["y@apollo.example", "z@apollo.example"]
    assert plan["needs-a-decision (shared mail provider)"] == ["x@gmail.com"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MULTI_TENANT", "1")
    monkeypatch.setenv("TENANT_SOURCE", "membership")
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    (tmp_path / "models").mkdir()
    api.ws.cache_clear()
    tenants_api.directory.cache_clear()
    yield TestClient(api.app)
    api.ws.cache_clear()
    tenants_api.directory.cache_clear()


def test_api_uses_membership_not_domain(client):
    h1, h2 = {"x-user-email": "ops1@platform.example"}, {"x-user-email": "ops2@platform.example"}
    assert client.post("/platform/tenants", headers=h1, json={"id": "apollo-demo", "name": "Apollo"}).status_code == 200
    assert client.post("/platform/tenants/apollo-demo/verify", headers=h1, json={"evidence": "x"}).status_code == 403
    assert client.post("/platform/tenants/apollo-demo/verify", headers=h2, json={"evidence": "contract"}).status_code == 200
    assert client.post("/platform/tenants/apollo-demo/members", headers=h1, json={"email": "a@apollo.example"}).status_code == 200
    me = {"x-user-email": "a@apollo.example"}
    assert client.get("/tenant", headers=me).json()["tenant"] == "apollo-demo"
    # Same email domain but never assigned: refused, not dropped into the colleague's tenant.
    r = client.get("/tpa/claims", headers={"x-user-email": "b@apollo.example"})
    assert r.status_code == 403 and "not assigned" in r.json()["detail"]
    assert client.get("/tpa/claims").status_code == 401


def test_domain_rule_still_default(tmp_path, monkeypatch):
    monkeypatch.delenv("TENANT_SOURCE", raising=False)
    from codingict import memberships
    assert memberships.source() == "domain"
