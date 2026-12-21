"""Microsoft sign-ins skip approval only for members of a listed tenant, with an address on a listed domain."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from codingict import api, users

TOKEN = {"x-backend-token": "t"}
TENANT = "1c60300d-cfdc-4668-a96b-f52dedf0ed6b"
MS = "microsoft-entra-id"


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("APPROVED_DOMAINS", "xpertdox.com,intuitive.ai")
    monkeypatch.setenv("APPROVED_MS_TENANTS", TENANT.upper())
    monkeypatch.delenv("APPROVED_EMAILS", raising=False)
    monkeypatch.delenv("ADMIN_EMAILS", raising=False)


@pytest.mark.parametrize("email,provider,verified,tenant,expected", [
    ("a@intuitive.ai", MS, False, TENANT, True),                    # member of the listed tenant
    ("a@intuitive.ai", MS, False, f" {TENANT.upper()} ", True),     # case and spaces do not matter
    ("a@intuitive.ai", MS, False, None, False),                     # no tenant (a guest, or an old client)
    ("a@intuitive.ai", MS, False, "00000000-0000-0000-0000-000000000000", False),  # another tenant
    ("a@other.com", MS, False, TENANT, False),                      # listed tenant, unlisted domain
    ("a@intuitive.ai", "google", True, None, True),                 # Google unchanged
    ("a@intuitive.ai", "google", False, TENANT, False),             # a tenant id does not help Google
    ("a@intuitive.ai", "github", True, TENANT, False),              # nor any other provider
])
def test_auto_approve(env, email, provider, verified, tenant, expected):
    assert users.auto_approve(email, provider, verified, tenant) is expected


def test_no_tenants_listed_keeps_microsoft_waiting(env, monkeypatch):
    monkeypatch.delenv("APPROVED_MS_TENANTS")
    assert not users.auto_approve("a@intuitive.ai", MS, False, TENANT)


def test_login_over_http(env, tmp_path, monkeypatch):
    monkeypatch.setattr(api, "BACKEND_TOKEN", "t")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    c = TestClient(api.app)

    def login(email, tenant):
        r = c.post("/auth/users/login", headers=TOKEN,
                   json={"email": email, "name": email, "provider": MS, "ms_tenant": tenant})
        assert r.status_code == 200, r.text
        return r.json()

    assert login("m@intuitive.ai", TENANT)["status"] == "approved"
    assert login("g@intuitive.ai", None)["status"] == "pending"
    # The same person signing in again as a member is approved then; an admin's denial still wins.
    assert login("g@intuitive.ai", TENANT)["status"] == "approved"
    users_store = api.users()
    users_store.decide("m@intuitive.ai", "denied", "admin@x")
    assert login("m@intuitive.ai", TENANT)["status"] == "denied"
    assert c.post("/auth/users/login", headers=TOKEN,
                  json={"email": "x@intuitive.ai", "provider": MS, "ms_tenant": "x" * 65}).status_code == 422
