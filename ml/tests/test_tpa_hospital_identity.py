"""India desk: hospital acts come from verified hospital accounts (orgs.authenticate_hospital), not typed names."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from codingict import api, tpa_api

DESK = {"x-user-email": "desk@tpa.example"}
HOSP = {"x-user-email": "billing@city-hospital.example"}
PRE = {"patient": "Synthetic Patient", "hospital": "City Hospital (fictional)", "policy_id": "demo-policy-1",
       "diagnosis": "synthetic", "estimate": 1000, "planned_days": 1}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.delenv("CODINGICT_HOSPITAL_IDENTITY", raising=False)
    (tmp_path / "models").mkdir()
    api.ws.cache_clear()
    tpa_api.claims.cache_clear() if hasattr(tpa_api.claims, "cache_clear") else None
    orgs = tpa_api._orgs()
    org = orgs.register_organisation("hospital", "City Hospital (fictional)", "ops1@platform.example",
                                     org_id="city-hospital", country="IN", market="IN")
    orgs.verify_organisation(org["id"], "ops2@platform.example", "registration certificate")
    orgs.add_member(org["id"], "user", "billing@city-hospital.example", "submitter", "ops1@platform.example")
    sa = orgs.create_service_account(org["id"], "HIS feed", "ops1@platform.example")
    yield TestClient(api.app), sa
    api.ws.cache_clear()


def test_desk_keyed_request_stays_unverified(client):
    c, _ = client
    r = c.post("/tpa/claims", headers=DESK, json=PRE).json()
    assert r["requested_by"] == "hospital:city hospital (fictional)" and not r.get("hospital_org")
    assert c.get(f"/case/{r['case_id']}", headers=DESK).json()["metadata"]["organisation_verified"] is False


def test_verified_hospital_member_acts_as_itself_and_only_its_members_continue(client):
    c, _ = client
    r = c.post("/tpa/claims", headers=HOSP, json=PRE).json()
    assert r["requested_by"] == "user:billing@city-hospital.example"
    assert r["hospital_org"] == {"id": "city-hospital", "name": "City Hospital (fictional)", "verified": True}
    case = c.get(f"/case/{r['case_id']}", headers=HOSP).json()
    assert case["organisation"]["id"] == "city-hospital" and case["metadata"]["organisation_verified"] is True
    # The hospital's own people never decide its claims; the desk does.
    assert c.post(f"/tpa/claims/{r['id']}/approve", headers=HOSP, json={"amount": 900}).status_code == 403
    assert c.post(f"/tpa/claims/{r['id']}/approve", headers=DESK, json={"amount": 900}).status_code == 200
    # Later hospital acts on this claim must come from the hospital, not a desk user typing for it.
    bill = "Room 1 day 1000"
    assert c.post(f"/tpa/claims/{r['id']}/discharge", headers=DESK, json={"bill_text": bill, "room_days": 1}).status_code == 403


def test_service_account_and_the_verified_only_setting(client, monkeypatch):
    c, sa = client
    r = c.post("/tpa/claims", headers={**DESK, "x-hospital-token": sa["token"]}, json=PRE)
    assert r.status_code == 200 and r.json()["requested_by"].startswith("service_account:")
    assert c.post("/tpa/claims", headers={**DESK, "x-hospital-token": "wrong"}, json=PRE).status_code == 403
    monkeypatch.setenv("CODINGICT_HOSPITAL_IDENTITY", "verified")
    assert c.post("/tpa/claims", headers=DESK, json=PRE).status_code == 403
    assert c.post("/tpa/claims", headers=HOSP, json=PRE).status_code == 200


def test_same_person_under_a_hospital_prefix_cannot_approve_their_own_request(tmp_path):
    from codingict.e2e import load_policy
    from codingict.tpa import Claims
    from codingict.tpa.claims import ClaimError
    k = Claims(tmp_path / "t.sqlite").request("user:a@h.example", "P", "H", load_policy("demo-policy-1"),
                                              "demo-policy-1", "s", 100.0, 1)
    with pytest.raises(ClaimError):
        Claims(tmp_path / "t.sqlite").approve(k["id"], "a@h.example", 50.0)


def test_reimbursement_claim_is_filed_and_joins_a_case(client):
    """Regression: an edit meant for pre-auth also landed in the reimbursement endpoint and broke it (NameError)."""
    c, _ = client
    r = c.post("/tpa/reimbursements", headers=DESK, json={
        "patient": "Synthetic Patient", "hospital": "City Hospital (fictional)", "policy_id": "demo-policy-1",
        "diagnosis": "synthetic", "bill_text": "Room charges 2 days 4000\nPharmacy 1200", "room_days": 2})
    assert r.status_code == 200, r.text
    k = r.json()
    assert k["requested_by"].startswith("patient:") and k["case_id"]
    assert c.get(f"/case/{k['case_id']}", headers=DESK).json()["metadata"]["organisation_verified"] is False
