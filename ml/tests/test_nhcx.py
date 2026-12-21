"""NHCX claim bundle: built from a cashless claim, before and after discharge, and checked; never sent."""
import json
from pathlib import Path

import pytest

from codingict import nhcx
from codingict.tpa import Claims

ROOT = Path(__file__).resolve().parents[2]
POLICY = json.loads((ROOT / "data/policies/demo-policy-1.json").read_text())
BILL = (ROOT / "data/demo/bills/bill_1.txt").read_text()


@pytest.fixture()
def claim(tmp_path):
    c = Claims(tmp_path / "tpa.sqlite")
    k = c.request("hospital@example.test", "Demo Patient 1", "Demo Hospital (fictional)", POLICY, "demo-policy-1",
                  "J18.9 pneumonia; E11.9 type 2 diabetes", 30000, 3, member_id="M-123")
    return c, k


def test_preauthorization_bundle_meets_the_profile(claim):
    _, k = claim
    b = nhcx.claim_bundle(k)
    assert b["type"] == "collection" and b["meta"]["profile"] == [nhcx.PROFILE["bundle"]]
    cl = b["entry"][0]["resource"]
    assert cl["use"] == "preauthorization" and cl["total"] == {"value": 30000.0, "currency": "INR"}
    assert [c["code"] for c in cl["diagnosis"][0]["diagnosisCodeableConcept"]["coding"]] == ["J18.9", "E11.9"]
    assert cl["diagnosis"][0]["type"][0]["coding"][0]["code"] == "admitting"
    assert nhcx.check(b) == []
    json.dumps(b)                                                   # plain JSON, ready to send


def test_after_discharge_the_bill_lines_become_items(claim):
    c, k = claim
    k = c.approve(k["id"], "desk@tpa.example", 30000)
    k = c.discharge(k["id"], "hospital@example.test", BILL)
    b = nhcx.claim_bundle(k)
    cl = b["entry"][0]["resource"]
    assert cl["use"] == "claim" and len(cl["item"]) == len(k["final_bill"]["items"]) > 1
    assert nhcx.check(b) == []


def test_check_finds_what_is_missing_or_broken(claim):
    _, k = claim
    b = nhcx.claim_bundle(k)
    cl = b["entry"][0]["resource"]
    del cl["priority"]
    cl["insurer"] = {"reference": "urn:uuid:nowhere"}
    b["type"] = "document"
    p = nhcx.check(b)
    assert "Bundle.type must be 'collection'" in p and "Claim.priority is required" in p
    assert any("Claim.insurer does not point" in x for x in p)
    assert nhcx.check({"resourceType": "Patient"}) == ["not a FHIR Bundle"]


def test_text_only_diagnosis_is_a_warning(claim):
    c, _ = claim
    k = c.request("h@x.test", "P", "H", POLICY, "demo-policy-1", "fever", 1000)
    assert nhcx.check(nhcx.claim_bundle(k)) == ["warning: the diagnosis is text only; NHCX payers expect an ICD-10 code"]
    with pytest.raises(ValueError):
        nhcx.claim_bundle(k, "refund")


def test_api_returns_the_bundle_unsent(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from codingict import api, tpa_api
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path); api.ws.cache_clear(); tpa_api._claims.cache_clear()
    cl = TestClient(api.app)
    cid = cl.post("/tpa/claims", json={"patient": "P", "hospital": "H", "policy_id": "demo-policy-1",
                                       "diagnosis": "J18.9 pneumonia", "estimate": 20000},
                  headers={"x-user-email": "hospital@example.test"}).json()["id"]
    j = cl.get(f"/tpa/claims/{cid}/nhcx").json()
    assert j["sent"] is False and j["ready"] and j["bundle"]["entry"][0]["resource"]["identifier"][0]["value"] == cid
    assert cl.get(f"/tpa/claims/{cid}/nhcx?use=refund").status_code == 422
    assert cl.get("/tpa/claims/tpa-0000000000/nhcx").status_code == 404
    api.ws.cache_clear(); tpa_api._claims.cache_clear()
