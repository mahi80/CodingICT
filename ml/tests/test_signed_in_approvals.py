"""Second-person approvals over HTTP: the approver is the signed-in caller, never a name in the request body."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from codingict import api, rcm_api

TOKEN = {"x-backend-token": "t"}


def _as(email: str) -> dict:
    return {**TOKEN, "x-user-email": email}


@pytest.fixture
def signed_in(tmp_path, monkeypatch):
    """Sign-in on, with two coders, a supervisor, an auditor and three admins."""
    monkeypatch.setattr(api, "BACKEND_TOKEN", "t")
    monkeypatch.setenv("ADMIN_EMAILS", "a1@x.example,a2@x.example,a3@x.example")
    monkeypatch.setenv("APPROVED_EMAILS", "ar@x.example,ar2@x.example,lead@x.example,aud@x.example")
    monkeypatch.setenv("USER_ROLES", "lead@x.example:supervisor,aud@x.example:auditor")
    monkeypatch.setenv("CODINGICT_RULE_REGISTRY", str(tmp_path / "rules.json"))
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(api, "ws", lambda *a, **k: SimpleNamespace(root=tmp_path, view=lambda e: None))
    rcm_api._store.cache_clear()
    c = TestClient(api.app)
    for email in ("a1@x.example", "a2@x.example", "a3@x.example", "ar@x.example", "ar2@x.example", "lead@x.example",
                  "aud@x.example"):
        r = c.post("/auth/users/login", json={"email": email, "name": email, "provider": "google", "email_verified": True},
                   headers=TOKEN)
        assert r.status_code == 200, r.text
    yield c
    rcm_api._store.cache_clear()


def _denied_claim(c: TestClient) -> str:
    syn = c.get("/rcm/synthetic-details", headers=_as("ar@x.example")).json()
    body = {k: syn[k] for k in ("billing_provider", "subscriber", "payer", "place_of_service", "claim_filing_code")}
    body.update(service_date="2026-12-01", diagnoses=["J06.9"], lines=[{"code": "99213", "charge": 95.0, "pointers": [1]}])
    claim = c.post("/rcm/claims", json=body, headers=_as("ar@x.example")).json()
    r = c.post(f"/rcm/claims/{claim['id']}/submit", json={"sandbox_scenario": "denied_auth"}, headers=_as("ar@x.example"))
    assert r.json()["state"] == "denied", r.text
    return claim["id"]


def test_write_off_is_requested_by_one_signed_in_person_and_approved_by_another(signed_in):
    c = signed_in
    cid = _denied_claim(c)
    # A typed approver no longer writes anything off: the call records a request and the claim stays denied.
    asked = c.post(f"/rcm/claims/{cid}/close", headers=_as("ar@x.example"),
                   json={"outcome": "written_off", "note": "payer will not reconsider", "approver": "lead@x.example"})
    assert asked.status_code == 200, asked.text
    assert asked.json()["state"] == "denied" and asked.json()["write_off_request"]["by"] == "ar@x.example"

    own = c.post(f"/rcm/claims/{cid}/write-off/approve", headers=_as("ar@x.example"))
    assert own.status_code == 409 and "cannot approve" in own.json()["detail"]
    assert c.get(f"/rcm/claims/{cid}", headers=_as("ar@x.example")).json()["state"] == "denied"

    done = c.post(f"/rcm/claims/{cid}/write-off/approve", headers=_as("lead@x.example"))
    assert done.status_code == 200, done.text
    j = done.json()
    assert j["state"] == "written_off" and j["closure"]["by"] == "ar@x.example"
    assert j["closure"]["approver"] == "lead@x.example"


def test_write_off_approval_needs_the_review_permission(signed_in):
    c = signed_in
    cid = _denied_claim(c)
    c.post(f"/rcm/claims/{cid}/close", headers=_as("ar@x.example"), json={"outcome": "written_off", "note": "too small"})
    # An auditor reads only, so cannot approve or reject a write-off.
    assert c.post(f"/rcm/claims/{cid}/write-off/approve", headers=_as("aud@x.example")).status_code == 403
    assert c.post(f"/rcm/claims/{cid}/write-off/reject", headers=_as("aud@x.example"), json={"reason": "no"}).status_code == 403
    assert c.post(f"/rcm/claims/{cid}/write-off/approve").status_code == 401            # no backend token
    back = c.post(f"/rcm/claims/{cid}/write-off/reject", headers=_as("ar2@x.example"), json={"reason": "appeal it first"})
    assert back.status_code == 200 and back.json()["state"] == "denied" and "write_off_request" not in back.json()


def test_policy_rule_needs_three_calls_by_the_people_named(signed_in):
    c = signed_in
    rule = {"id": "http-policy", "market": "US", "kind": "payer_policy", "title": "HTTP policy",
            "source": "synthetic schedule", "licence": "internal-reviewed", "effective_from": "2026-01-01",
            "content": {"note": "synthetic"}}
    # One admin cannot fill the other roles by naming people in the body.
    assert c.post("/policy-registry/drafts", json={"rule": rule, "author": "a2@x.example"},
                  headers=_as("a1@x.example")).status_code == 422
    draft = c.post("/policy-registry/drafts", json={"rule": rule}, headers=_as("a1@x.example"))
    assert draft.status_code == 200, draft.text
    ref = draft.json()["record_id"]
    assert draft.json()["author"] == "a1@x.example"

    named = c.post(f"/policy-registry/{ref}/submit-review", json={"reviewer": "a2@x.example"}, headers=_as("a1@x.example"))
    assert named.status_code == 422 and "only act as yourself" in named.json()["detail"]
    assert c.post(f"/policy-registry/{ref}/submit-review", headers=_as("a1@x.example")).status_code == 409   # own draft
    rev = c.post(f"/policy-registry/{ref}/submit-review", headers=_as("a2@x.example"))
    assert rev.status_code == 200 and rev.json()["reviewer"] == "a2@x.example"

    assert c.post(f"/policy-registry/{ref}/approve", json={"approver": "a3@x.example"},
                  headers=_as("a1@x.example")).status_code == 422
    assert c.post(f"/policy-registry/{ref}/approve", headers=_as("a1@x.example")).status_code == 409         # the author
    ok = c.post(f"/policy-registry/{ref}/approve", headers=_as("a3@x.example"))
    assert ok.status_code == 200 and ok.json()["approver"] == "a3@x.example"
    pub = c.post(f"/policy-registry/{ref}/publish", headers=_as("a1@x.example"))
    assert pub.status_code == 200 and pub.json()["status"] == "published"
    # Naming yourself is fine; it is the same person as the sign-in.
    r2 = c.post(f"/policy-registry/{ref}/retire", json={"actor": "A1@x.example", "reason": "test"}, headers=_as("a1@x.example"))
    assert r2.status_code == 200 and r2.json()["metadata"]["retired_by"] == "a1@x.example"
